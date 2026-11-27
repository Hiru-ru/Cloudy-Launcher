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

"""实时翻译网关：在 loopback 上接收 Java Mod 的翻译请求并路由到云端 / 本地模型。

仅绑定 127.0.0.1，外部网络无法访问。Java 翻译 Mod 把聊天与界面文字 POST 到
``/translate``，网关做文本规范化与「是否需要翻译」判定，命中缓存直接返回，未命中
按当前模式路由：云端走 :class:`ProviderStore` 提供的 OpenAI 兼容端点，本地走
:class:`LocalLlamaServer`（llama-server，同样 OpenAI 兼容）。任何单条失败都回退
原文，不抛异常、不阻塞游戏。
"""
import json
import os
import re
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import rt_constants as R
from .cloud_translator import CloudTranslator
from .local_server import LocalLlamaServer
from ..resources import data_dir

# Minecraft 颜色 / 格式码：§ 加 0-9a-fk-or。
_COLOR_RE = re.compile(r"§[0-9a-fk-orA-FK-OR]")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LETTER_RE = re.compile(r"[A-Za-z]")


def normalize(text: str) -> str:
    """剥离颜色码并压缩首尾空白，返回用于翻译 / 缓存的纯文本。"""
    return _COLOR_RE.sub("", text or "").strip()


def needs_translation(text: str) -> bool:
    """含英文字母才需要翻译；纯数字标点、已是中文且无英文的直接跳过。"""
    if not text:
        return False
    return bool(_LETTER_RE.search(text))


class _GatewayHandler(BaseHTTPRequestHandler):
    """网关 HTTP 处理器：/health 与 /translate。"""

    def log_message(self, *args) -> None:  # 静默，不向控制台打印每次请求。
        return

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802（标准库命名）
        if self.path.split("?")[0] == "/health":
            self._send_json(200, {"ok": True})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?")[0] != "/translate":
            self._send_json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except (TypeError, ValueError):
            length = 0
        raw = self.rfile.read(length) if length > 0 else b""
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            self._send_json(400, {"ok": False, "error": "bad json"})
            return
        if not isinstance(data, dict):
            data = {}
        text = str(data.get("text", ""))
        kind = str(data.get("kind", "chat"))
        result = self.server.gateway.translate(text, kind)
        self._send_json(200, {"ok": True, "text": result})


class RealtimeGateway:
    """实时翻译网关：HTTP 服务 + 缓存 + 模式路由。"""

    def __init__(self, mode: str = R.DEFAULT_MODE,
                 provider_store=None,
                 local_grade: str = R.DEFAULT_LOCAL_GRADE):
        self._mode = mode if mode in R.TRANSLATE_MODES else R.DEFAULT_MODE
        self._provider_store = provider_store
        self.local_grade = local_grade
        self._cache: dict[str, str] = {}
        self._lock = threading.Lock()
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._llama: LocalLlamaServer | None = None
        self._local_model_id = ""
        self._cache_path = os.path.join(
            data_dir(), R.TRANSLATION_CACHE_FILE)
        self._load_cache()

    # ------------------------------------------------------------------
    # 配置
    # ------------------------------------------------------------------
    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode in R.TRANSLATE_MODES:
            self._mode = mode

    def set_provider_store(self, provider_store) -> None:
        self._provider_store = provider_store

    def is_running(self) -> bool:
        return self._httpd is not None

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    def start(self) -> None:
        """启动网关；本地模式先拉起 llama-server，再开始监听 loopback。"""
        if self._httpd is not None:
            return
        if self._mode == R.MODE_LOCAL:
            self._ensure_local()
        self._httpd = ThreadingHTTPServer(
            (R.GATEWAY_HOST, R.GATEWAY_PORT), _GatewayHandler)
        self._httpd.daemon_threads = True
        self._httpd.gateway = self
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="cly-gateway", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """关闭 HTTP 服务、停止本地模型并落盘缓存。"""
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        self._httpd = None
        self._thread = None
        if self._llama is not None:
            self._llama.stop()
        self._llama = None
        self._local_model_id = ""
        self._save_cache()

    # ------------------------------------------------------------------
    # 翻译主流程
    # ------------------------------------------------------------------
    def translate(self, text: str, kind: str = "chat") -> str:
        """规范化 → 固定词/缓存 → 路由；失败或无需翻译时回退规范化原文。"""
        norm = normalize(text)
        if not needs_translation(norm):
            return norm
        # 原版界面固定词走官方译名，不交给模型，彻底避免小模型对孤立单词发散。
        gui_hit = R.lookup_gui(norm)
        if gui_hit:
            return gui_hit
        with self._lock:
            cached = self._cache.get(norm)
        if cached is not None:
            return cached
        try:
            result = self._route(norm)
        except Exception:  # noqa: BLE001（单条失败不影响游戏，回退原文）
            return norm
        result = (result or "").strip()
        if not result:
            return norm
        with self._lock:
            self._cache[norm] = result
            if len(self._cache) > R.CACHE_MAX_ENTRIES:
                # 简单丢弃最早的一批键，控制内存占用。
                for old_key in list(self._cache.keys())[:500]:
                    self._cache.pop(old_key, None)
        return result

    def _route(self, text: str) -> str:
        if self._mode == R.MODE_CLOUD:
            if self._provider_store is None:
                raise RuntimeError("云端供应商未配置。")
            return self._provider_store.build_translator().translate_one(text)
        self._ensure_local()
        # 本地 R1-Distill 模型按 ChatML 模板会先输出思考链再给正文：若用非思考模式
        # 且按短句估算 max_tokens，预算会被思考链耗尽导致正文为空。这里统一用思考
        # 模式、不发 max_tokens，保证正文一定能输出（短文本思考链不长，延迟可接受）。
        translator = CloudTranslator(
            self._llama.base_url, "", self._local_model_id or "local",
            enable_thinking=True)
        return translator.translate_one(text, timeout=R.GATEWAY_TIMEOUT)

    def _ensure_local(self) -> None:
        if self._llama is None:
            self._llama = LocalLlamaServer(self.local_grade)
        if not self._llama.is_running():
            self._llama.start()
        if not self._local_model_id:
            self._local_model_id = self._fetch_local_model_id()

    def _fetch_local_model_id(self) -> str:
        """读取 llama-server 实际加载的模型 id（GET /v1/models）。"""
        url = self._llama.base_url + "/models"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for item in data.get("data", []):
                mid = item.get("id")
                if mid:
                    return str(mid)
        except (urllib.error.URLError, urllib.error.HTTPError,
                OSError, ValueError):
            pass
        return ""

    # ------------------------------------------------------------------
    # 缓存持久化
    # ------------------------------------------------------------------
    def _load_cache(self) -> None:
        if not os.path.isfile(self._cache_path):
            return
        try:
            with open(self._cache_path, "r", encoding="utf-8") as f:
                saved = json.load(f)
            if isinstance(saved, dict):
                self._cache = {
                    str(k): str(v) for k, v in saved.items()
                    if isinstance(k, str) and isinstance(v, str)
                }
        except (OSError, ValueError):
            self._cache = {}

    def _save_cache(self) -> None:
        try:
            os.makedirs(os.path.dirname(self._cache_path), exist_ok=True)
            tmp = self._cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._cache, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._cache_path)
        except OSError:
            pass
