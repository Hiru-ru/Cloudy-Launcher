# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Cloudy Launcher (CLY) / 云朵启动器
# Copyright (C) 2026 小鱼
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""纯标准库 keep-alive 连接池（基于 :mod:`http.client`）。

v1.4.7.9 新增。背景：云朵原先用 ``urllib`` 每次 ``urlopen`` 都新建一条 TCP/TLS 连接，
而 BMCLAPI 入口对每个文件返回 302、跳转到随机的志愿者节点（各种陌生域名，不同文件跳
不同节点）。在网吧行为管理设备下，这表现为「短时间大量分散到陌生域名的短连接」，被判定
为异常外联而限流 / 重置——速度瞬间冲高又立刻归零，反复循环。

本模块用 :mod:`http.client` 实现按 ``(scheme, host, port)`` 分组复用的 keep-alive 连接池，
让同一节点上的多个请求复用少量稳定长连接，并手动跟随 302，网络行为对齐 SJMCL 的 reqwest
客户端，规避「短连接 + 陌生域名风暴」特征。

红线：仅使用标准库（:mod:`http.client`、:mod:`ssl`、:mod:`urllib.parse`），不引入
``requests`` / ``aiohttp`` 等第三方 HTTP 库。所有请求头保持纯 ASCII（http.client 按
latin-1 编码请求头，非 ASCII 会直接抛 UnicodeEncodeError）。

职责边界：本模块只负责「连接复用、请求发送、重定向跟随、连接失效重建」，不负责下载调度、
进度统计、SHA1 校验或源优先级（由 :mod:`download_engine` 处理）。
"""
from __future__ import annotations

import http.client
import ssl
import threading
from urllib.parse import urljoin, urlsplit

# 视为「需要跟随」的重定向状态码。
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
# 建立连接 / 发送请求头阶段，遇到这些异常可安全地用新连接重试（GET/HEAD 幂等）。
_CONN_BROKEN_ERRORS = (
    http.client.RemoteDisconnected,
    http.client.BadStatusLine,
    ConnectionError,
    OSError,
)


class PooledResponse:
    """连接池响应：包装 :class:`http.client.HTTPResponse`。

    底层连接在响应释放时归还给池（正常读完且服务器未要求 ``Connection: close`` 时可复用），
    否则关闭丢弃。支持上下文管理器，确保任何路径下连接都不会泄漏。
    """

    def __init__(self, pool: "ConnectionPool", conn, resp, key) -> None:
        self._pool = pool
        self._conn = conn
        self._resp = resp
        self._key = key
        self._released = False
        # 直接暴露常用响应属性，调用方无需接触底层 response。
        self.status: int = resp.status
        self.reason: str = resp.reason
        self.headers = resp.headers

    def read1(self, n: int = -1) -> bytes:
        """读取至多一次底层 socket 能提供的字节（流式，配合 stall 检测）。"""
        return self._resp.read1(n)

    def read(self, n: int = -1) -> bytes:
        """读取（默认读满整个响应体）。"""
        return self._resp.read(n)

    def getheader(self, name: str, default=None):
        return self._resp.getheader(name, default)

    def release(self, keep_alive: bool = True) -> None:
        """显式归还 / 丢弃连接；重复调用安全。

        归还可复用连接前先 ``read()`` 排空响应：HEAD 响应没有 body，只有调用 ``read()`` 才会
        把底层连接状态从「Request-sent」复位为「Idle」，否则复用该连接会抛 ResponseNotReady；
        GET 若有未读 body 也必须读完才能安全复用。
        """
        if self._released:
            return
        self._released = True
        reusable = keep_alive and not self._resp.will_close
        if reusable:
            try:
                self._resp.read()
            except OSError:
                reusable = False
        self._pool._return(self._conn, self._key, reusable)  # noqa: SLF001

    def __enter__(self) -> "PooledResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        # 无异常（正常读完）且服务器未要求关闭 → 连接复用；读取过程出错则丢弃。
        self.release(keep_alive=exc_type is None)
        return False


class ConnectionPool:
    """线程安全的 keep-alive 连接池。

    - 空闲连接按 host 分桶保存；借出的连接只属于借出线程，无需额外加锁即可读写。
    - 复用一条已被服务器静默关闭的空闲连接时，:mod:`http.client` 会在 ``getresponse``
      抛 :class:`http.client.RemoteDisconnected`，本池捕获后自动新建连接重试（仅对幂等的
      GET/HEAD），调用方无感知。
    - 响应体读取阶段的失败不在此重试（body 已开始传输，盲目重试会破坏断点语义），交由
      上层按源切换 / Range 续传处理。
    """

    def __init__(self, user_agent: str, max_idle_per_host: int = 8,
                 max_redirects: int = 10, verify_tls: bool = True) -> None:
        self._ua = user_agent
        self._max_idle = max(1, int(max_idle_per_host))
        self._max_redirects = max(0, int(max_redirects))
        self._lock = threading.RLock()
        self._idle: dict[tuple, list] = {}
        if verify_tls:
            self._ssl_context = ssl.create_default_context()
        else:
            self._ssl_context = ssl._create_unverified_context()  # noqa: SLF001
        # 诊断计数：新建 / 复用 / 关闭各多少次，便于实测确认连接是否真的被复用。
        self.stats = {"new": 0, "reused": 0, "closed": 0}

    # ------------------------------------------------------------------ #
    # 内部连接管理
    # ------------------------------------------------------------------ #
    @staticmethod
    def _key_of(scheme: str, host: str, port: int) -> tuple:
        return (scheme.lower(), host.lower(), int(port))

    def _new_connection(self, key, timeout: float):
        scheme, host, port = key
        if scheme == "https":
            conn = http.client.HTTPSConnection(
                host, port, timeout=timeout, context=self._ssl_context)
        elif scheme == "http":
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        else:
            raise ValueError(f"不支持的 URL scheme: {scheme}")
        conn.connect()
        with self._lock:
            self.stats["new"] += 1
        return conn

    def _take(self, key, timeout: float):
        """从空闲桶取一条可用连接，没有则新建。"""
        with self._lock:
            bucket = self._idle.get(key)
            while bucket:
                conn = bucket.pop()
                if conn.sock is not None:
                    # 复用连接：对齐本次超时设置（HTTPConnection.timeout 会作用于 socket）。
                    conn.timeout = timeout
                    try:
                        conn.sock.settimeout(timeout)
                    except (AttributeError, OSError):
                        pass
                    self.stats["reused"] += 1
                    return conn
                # sock 已不存在的死连接，直接关闭。
                try:
                    conn.close()
                except OSError:
                    pass
        return self._new_connection(key, timeout)

    def _return(self, conn, key, reusable: bool) -> None:
        """归还连接：可复用且池未满则放回空闲桶，否则关闭。"""
        with self._lock:
            if reusable and conn.sock is not None:
                bucket = self._idle.setdefault(key, [])
                if len(bucket) < self._max_idle:
                    bucket.append(conn)
                    return
            try:
                conn.close()
            except OSError:
                pass
            self.stats["closed"] += 1

    # ------------------------------------------------------------------ #
    # 对外请求入口
    # ------------------------------------------------------------------ #
    def open(self, url: str, method: str = "GET", headers: dict | None = None,
             timeout: float = 30, allow_redirects: bool = True) -> PooledResponse:
        """发送请求并（默认）跟随重定向，返回最终 :class:`PooledResponse`。

        4xx/5xx 不抛异常，作为带状态码的响应返回，由上层判定是否切换源；连接建立阶段的
        失效对幂等 GET/HEAD 自动重建重试。
        """
        base_headers = {
            "User-Agent": self._ua,
            "Accept-Encoding": "identity",
            "Connection": "keep-alive",
        }
        for name, value in dict(headers or {}).items():
            base_headers[name] = value

        current_url = url
        current_method = method
        redirect_count = 0

        while True:
            parts = urlsplit(current_url)
            scheme = parts.scheme.lower()
            host = parts.hostname
            if not host:
                raise ValueError(f"URL 缺少主机名: {current_url}")
            port = parts.port or (443 if scheme == "https" else 80)
            key = self._key_of(scheme, host, port)
            request_path = parts.path or "/"
            if parts.query:
                request_path += "?" + parts.query

            conn, resp = self._send_with_retry(
                key, current_method, request_path, base_headers, timeout)

            if allow_redirects and resp.status in _REDIRECT_CODES:
                location = resp.getheader("Location")
                # 重定向响应体通常为空；读完以保证连接可被安全复用。
                try:
                    resp.read()
                except OSError:
                    self._return(conn, key, False)
                else:
                    self._return(conn, key, not resp.will_close)

                if not location:
                    raise http.client.HTTPException(
                        f"重定向响应 {resp.status} 缺少 Location 头")
                redirect_count += 1
                if redirect_count > self._max_redirects:
                    raise http.client.HTTPException("重定向次数超过上限")
                current_url = urljoin(current_url, location)
                # 303 一律改 GET；301/302 仅在原方法为 POST 时降级为 GET；307/308 保持方法。
                if resp.status == 303 or (
                        resp.status in (301, 302) and current_method == "POST"):
                    current_method = "GET"
                continue

            return PooledResponse(self, conn, resp, key)

    def _send_with_retry(self, key, method, path, headers, timeout):
        """单次发送；连接建立 / 请求头阶段失效时，对幂等方法重建重试。"""
        attempts = 2 if method in ("GET", "HEAD") else 1
        last_exc: BaseException | None = None
        for _ in range(attempts):
            conn = self._take(key, timeout)
            try:
                conn.request(method, path, headers=headers)
                return conn, conn.getresponse()
            except _CONN_BROKEN_ERRORS as exc:
                # 空闲连接被服务器静默关闭 / 网络抖动：丢弃这条，下一轮新建重取。
                last_exc = exc
                self._return(conn, key, False)
        # 重试用尽仍无法建立：向上抛出，由上层源切换处理。
        raise last_exc if last_exc else OSError("HTTP 请求失败")

    def close_all(self) -> None:
        """关闭并清空全部空闲连接（响应体仍在读取的借出连接不受影响）。"""
        with self._lock:
            for bucket in self._idle.values():
                for conn in bucket:
                    try:
                        conn.close()
                    except OSError:
                        pass
            self._idle.clear()
