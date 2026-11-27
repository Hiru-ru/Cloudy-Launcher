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

"""v1.6.8.0 国内镜像降级模块（MCIM）：集中管理 Modrinth / CurseForge 的域名替换与
"官方失败自动切镜像"的 JSON 请求。

背景：Modrinth 官方 ``api.modrinth.com`` / ``cdn.modrinth.com`` 走境外 Cloudflare，
在网吧等网络环境常出现连接超时（WinError 10060），导致整合包还没开始下载就失败。
公益镜像 MCIM（mod.mcimirror.top）同步了 Modrinth 与 CurseForge 的元数据和文件，
接口路径、参数、响应结构与官方完全一致，只需替换域名。

本模块提供两个纯标准库能力：

- :func:`to_mirror_url`：把官方 URL 转成 MCIM 镜像 URL，不支持的域名返回 ``None``；
- :func:`fetch_json`：先请求官方，网络 / 超时 / 5xx 失败时自动改请求镜像；
  4xx 属确定性错误（文件不存在 / 无权限），镜像结果相同，直接抛出不浪费请求。

红线：不引入第三方 HTTP 库；请求头由调用方保证纯 ASCII；MCIM 是非官方公益源，
可能不稳定，故只作官方失败后的兜底，绝不默认取代官方。
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

#: MCIM 公益镜像根地址。
MCIM_BASE_URL = "https://mod.mcimirror.top"

#: 域名替换规则：(官方 host, 镜像 host, 镜像路径前缀)。
#: 注意 mediafilez.forgecdn.net 按 MCIM 文档不替换，故此处只收 edge.forgecdn.net。
_HOST_RULES = (
    ("api.modrinth.com", "mod.mcimirror.top", "/modrinth"),
    ("cdn.modrinth.com", "mod.mcimirror.top", ""),
    ("edge.forgecdn.net", "mod.mcimirror.top", ""),
    ("api.curseforge.com", "mod.mcimirror.top", "/curseforge"),
)


def to_mirror_url(url: str) -> str | None:
    """把 Modrinth / CurseForge 官方 URL 转成 MCIM 镜像 URL；不支持的域名返回 ``None``。

    仅替换 host（API 端点额外加路径前缀），路径、查询串、片段原样保留，
    保证镜像请求与官方指向同一个资源。
    """
    try:
        parts = urllib.parse.urlsplit(str(url or ""))
    except ValueError:
        return None
    host = parts.netloc.lower()
    rule = next((r for r in _HOST_RULES if r[0] == host), None)
    if rule is None:
        return None
    _origin_host, mirror_host, prefix = rule
    new_path = prefix + parts.path
    return urllib.parse.urlunsplit((
        parts.scheme or "https",
        mirror_host,
        new_path,
        parts.query,
        parts.fragment,
    ))


def fetch_json(url: str, headers: dict, timeout: float, should_cancel=None):
    """请求官方 URL 并解析 JSON；官方因网络 / 超时 / 5xx 失败时自动改请求 MCIM 镜像。

    - 4xx 属确定性错误，镜像结果相同，立即抛 :class:`~urllib.error.HTTPError`；
    - 5xx / 网络不可达 / 超时 / 解析失败：若存在镜像候选则自动切换，否则原样抛出；
    - 成功返回解析后的对象（``dict`` / ``list`` 由调用方自行校验）；
    - ``should_cancel`` 返回真时抛 :class:`InterruptedError`。

    若 ``url`` 没有对应镜像，候选只有官方一个，行为与直接 urllib 请求完全一致。
    """
    mirror = to_mirror_url(url)
    candidates = [url] + ([mirror] if mirror else [])
    last_exc: BaseException | None = None
    for index, candidate in enumerate(candidates):
        if callable(should_cancel) and should_cancel():
            raise InterruptedError("已取消")
        is_last = index == len(candidates) - 1
        req = urllib.request.Request(candidate, headers=dict(headers or {}))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
            return json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            # 4xx 确定性错误立即抛；5xx 还有镜像候选则继续切换。
            if (400 <= exc.code < 500) or is_last:
                raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_exc = exc
            # 还有镜像候选则继续，最后一个候选失败则原样抛出。
            if is_last:
                raise
    raise last_exc  # 兜底，理论上不会走到这里。
