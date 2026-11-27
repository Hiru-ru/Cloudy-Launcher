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

"""AI 翻译供应商配置存储（CLY/ai_providers.json）。

不预置任何供应商：用户未添加时列表为空、「当前大模型」显示无。添加时可选择
预置模板（DeepSeek 等，只填 API Key）或任意 OpenAI 兼容自定义供应商。API key
仅保存在该本地文件，不写入源码、不打进 exe。提供当前选中供应商的就绪判断与
:class:`CloudTranslator` 构造。
"""
import json
import os
import threading

from . import tconstants as C
from .cloud_translator import (
    CloudTranslator,
    FatalCloudError,
    validate_api_key,
    validate_api_key_code,
)


class ProviderError(ValueError):
    """供应商配置错误：携带稳定错误码，由 UI 层翻译，逻辑层不依赖 i18n。

    ``str(exc)`` 即错误码本身，便于日志记录；界面展示时按错误码映射到
    当前语种的文案。
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class ProviderStore:
    """供应商配置读写器（线程安全，加载一次、按需保存）。"""

    def __init__(self, path: str = ""):
        self._lock = threading.Lock()
        self._path = path or C.providers_file_path()
        self._providers: list[dict] = []
        self._selected_id = ""
        self._selected_model = ""
        self._load()

    # ------------------------------------------------------------------
    # 加载 / 保存
    # ------------------------------------------------------------------
    def _load(self) -> None:
        saved = {}
        if os.path.isfile(self._path):
            try:
                with open(self._path, "r", encoding="utf-8-sig") as f:
                    saved = json.load(f)
            except (OSError, ValueError):
                saved = {}
        if not isinstance(saved, dict):
            saved = {}

        # 仅加载用户主动添加的供应商；预置模板不再自动出现在列表，
        # 用户未添加任何供应商时列表为空、「当前大模型」显示无。
        providers: list[dict] = []
        for p in saved.get("providers", []):
            if isinstance(p, dict) and p.get("id"):
                providers.append(p)
        self._providers = providers

        self._selected_id = str(saved.get("selected_id", ""))
        self._selected_model = str(saved.get("selected_model", ""))
        # 选中项失效时回退到第一个供应商的第一个模型。
        if not self.get_provider(self._selected_id):
            self._selected_id = self._providers[0]["id"] if self._providers else ""
        provider = self.get_provider(self._selected_id)
        # 空模型（用户主动选「无」、关闭云端）保持空；只有非空且失效时才回退首项。
        if (provider and self._selected_model
                and self._selected_model not in self._models_of(provider)):
            self._selected_model = self._models_of(provider)[0] if self._models_of(provider) else ""

    def save(self) -> None:
        with self._lock:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            payload = {
                "providers": self._providers,
                "selected_id": self._selected_id,
                "selected_model": self._selected_model,
            }
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self._path)

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    @staticmethod
    def _models_of(provider: dict) -> list:
        return list(provider.get("models", [])) + list(provider.get("custom_models", []))

    def list_providers(self) -> list[dict]:
        return self._providers

    def get_provider(self, provider_id: str):
        for p in self._providers:
            if p.get("id") == provider_id:
                return p
        return None

    def models_of(self, provider_id: str) -> list[str]:
        p = self.get_provider(provider_id)
        return self._models_of(p) if p else []

    @property
    def selected_id(self) -> str:
        return self._selected_id

    @property
    def selected_model(self) -> str:
        return self._selected_model

    def select(self, provider_id: str, model: str) -> None:
        provider = self.get_provider(provider_id)
        if not provider:
            raise ProviderError("provider_not_found")
        if model not in self._models_of(provider):
            raise ProviderError("model_not_in_provider")
        self._selected_id = provider_id
        self._selected_model = model

    def select_none(self) -> None:
        """选「无」：保留供应商配置但不选模型，关闭云端调用、不产生费用。"""
        self._selected_model = ""

    def is_ready(self) -> bool:
        """选中供应商可用：存在，且需要 key 时已填 key、模型已选。"""
        provider = self.get_provider(self._selected_id)
        if not provider or not self._selected_model:
            return False
        if provider.get("need_key", True) and not provider.get("api_key"):
            return False
        return True

    def missing_reason(self) -> str:
        """未就绪时给出面向用户的提示文案。"""
        provider = self.get_provider(self._selected_id)
        if not provider:
            return "请先在「设置 · AI」中添加大模型或导入小云 AI。"
        if provider.get("need_key", True) and not provider.get("api_key"):
            return f"「{provider.get('name')}」尚未填写 API Key，请先在「设置 · AI」中填写。"
        if not self._selected_model:
            return "尚未选择模型，请先在「设置 · AI」中选择。"
        return ""

    def build_translator(self) -> CloudTranslator:
        provider = self.get_provider(self._selected_id)
        if not provider:
            raise ProviderError("no_provider")
        api_key = provider.get("api_key", "")
        # 启动批量翻译前先校验密钥形态：非法（含空格 / 中文 / 路径）立即以致命
        # 错误中止，否则请求会在本地逐条失败、进度条秒冲却 0 条成功。
        bad = validate_api_key(api_key)
        if bad:
            raise FatalCloudError(bad)
        # 全部云端翻译统一开启思考链，以更准译文为优先；思考模式不发 max_tokens。
        return CloudTranslator(
            provider.get("base_url", ""), api_key,
            self._selected_model, enable_thinking=True)

    # ------------------------------------------------------------------
    # 预置模板 / 供应商增删改
    # ------------------------------------------------------------------
    @staticmethod
    def preset_templates() -> list[dict]:
        """可添加的预置供应商模板（不自动显示，仅供添加弹窗下拉选择）。"""
        return [dict(t) for t in C.PRESET_PROVIDERS]

    def add_preset(self, template_id: str, api_key: str,
                   fetched_models: list[str] | None = None) -> str:
        """按预置模板添加供应商（复制模板 + 填 API Key），返回供应商 id。

        fetched_models 为弹窗里刷新拉取的模型列表：模板已有的保持在 models，
        模板之外的新模型存入 custom_models，保证下拉里看到的模型都能被选中。
        """
        tpl = next((t for t in C.PRESET_PROVIDERS
                    if t.get("id") == template_id), None)
        if not tpl:
            raise ProviderError("unsupported_provider")
        if self.get_provider(template_id):
            raise ProviderError("provider_exists")
        item = dict(tpl)
        self._check_key(api_key)
        item["api_key"] = (api_key or "").strip()
        base_models = list(tpl.get("models", []))
        extra = [m for m in (fetched_models or [])
                 if m and m not in base_models]
        item["custom_models"] = extra
        self._providers.append(item)
        return item["id"]

    def _new_custom_id(self) -> str:
        existing = {p.get("id") for p in self._providers}
        i = 1
        while f"custom_{i}" in existing:
            i += 1
        return f"custom_{i}"

    @staticmethod
    def _check_key(api_key: str) -> None:
        """保存前校验非空密钥，非法则抛 ProviderError 供设置页弹窗提示。"""
        key = (api_key or "").strip()
        if not key:
            return
        code = validate_api_key_code(key)
        if code:
            raise ProviderError(code)

    def add_custom(self, name: str, base_url: str, api_key: str,
                   model: str) -> str:
        name = (name or "").strip()
        base_url = (base_url or "").strip()
        model = (model or "").strip()
        if not base_url or not model:
            raise ProviderError("base_model_required")
        self._check_key(api_key)
        pid = self._new_custom_id()
        self._providers.append({
            "id": pid,
            "name": name or C.DEFAULT_CUSTOM_NAME,
            "base_url": base_url.rstrip("/"),
            "api_key": (api_key or "").strip(),
            "models": [model],
            "custom_models": [],
            "need_key": bool(api_key),
            "builtin": False,
        })
        return pid

    def update_provider(self, provider_id: str, name: str = None,
                        base_url: str = None, api_key: str = None,
                        model: str = None) -> None:
        p = self.get_provider(provider_id)
        if not p:
            raise ProviderError("provider_not_found")
        if name is not None and name.strip():
            p["name"] = name.strip()
        if base_url is not None and base_url.strip():
            p["base_url"] = base_url.strip().rstrip("/")
        if api_key is not None:
            self._check_key(api_key)
            p["api_key"] = api_key.strip()
            if not p.get("builtin"):
                p["need_key"] = bool(api_key.strip())
        if model is not None and model.strip():
            models = self._models_of(p)
            if model.strip() not in models:
                p.setdefault("custom_models", []).append(model.strip())

    def remove_provider(self, provider_id: str) -> None:
        p = self.get_provider(provider_id)
        if not p:
            raise ProviderError("provider_not_found")
        self._providers = [x for x in self._providers
                           if x.get("id") != provider_id]
        if self._selected_id == provider_id:
            self._selected_id = self._providers[0]["id"] if self._providers else ""
            provider = self.get_provider(self._selected_id)
            self._selected_model = self._models_of(provider)[0] if provider else ""
