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

"""云端大模型翻译器（OpenAI 兼容 /chat/completions，纯标准库 urllib）。

适配任意 OpenAI 兼容端点（DeepSeek、OpenAI、通义、智谱、本地 Ollama 等）：
只需 base_url + api_key + model。默认开启思考链以获得更准译文：思考模式下不发
``max_tokens``，由服务端按思考模式默认 64K 预算，保证思考链再长也不会把正文挤空；
只取 ``content`` 译文、忽略 ``reasoning_content`` 思考过程。云端模型质量可靠，
只要返回非空即采用，不强制 CJK 校验，避免把“整条保留原文”的合理结果误判为失败。
"""
import json
import urllib.error
import urllib.request

from . import tconstants as C


class CloudTranslateError(RuntimeError):
    """云端翻译请求失败或返回空结果。"""


class FatalCloudError(CloudTranslateError):
    """配置 / 系统级致命错误：后续每一条请求都不可能成功，应立即整体中止。

    与单条文本偶发失败（超时、限流、单条空译文）相区别：后者保留英文、继续
    翻译其余条目；前者（非法 API Key、鉴权失败、模型 / 端点不存在、请求被拒）
    若逐条静默吞掉，会让进度条几秒冲到 100% 却 0 条成功，表现为「秒完成」。
    """


# 触发即致命的 HTTP 状态码：鉴权 / 权限、模型或端点不存在、请求参数被拒。
FATAL_STATUS = frozenset({400, 401, 403, 404})
# 明显不是密钥、而是路径 / 网址的前缀。
_URI_PREFIXES = ("file://", "http://", "https://")


def validate_api_key_code(api_key: str) -> str:
    """校验 API Key 形态，返回稳定错误码；合法或留空返回空串。

    不写死任何供应商的密钥格式（不要求 ``sk-`` 前缀），只拦截确定非法的形态：
    含空白、含非 latin-1 字符（HTTP 头无法编码，如误填的中文文件路径）、
    形如文件 / 网址路径。空 Key 不在此拦截，由供应商 ``need_key`` 逻辑处理。
    返回的错误码由 UI 层翻译，逻辑层本身不依赖 i18n。
    """
    key = api_key or ""
    if not key:
        return ""
    if any(ch.isspace() for ch in key):
        return "api_key_whitespace"
    if key.lower().startswith(_URI_PREFIXES):
        return "api_key_looks_like_path"
    try:
        # HTTP 请求头按 latin-1 编码；含中文等非 latin-1 字符会在发送前直接崩溃。
        key.encode("latin-1")
    except UnicodeEncodeError:
        return "api_key_illegal_char"
    return ""


# 错误码到中文文案的映射：保留给仍走 FatalCloudError 的翻译流程使用。
_API_KEY_HINTS = {
    "api_key_whitespace": (
        "API Key 不能包含空格或换行，当前内容疑似被污染，请重新粘贴完整密钥。"),
    "api_key_looks_like_path": (
        "API Key 看起来是文件或网址路径而不是密钥（以 file:// / http 开头），"
        "请重新填写该供应商的 API Key。"),
    "api_key_illegal_char": (
        "API Key 含非法字符（如中文），无法作为请求头发送，"
        "可能误填了文件路径，请重新粘贴纯 ASCII 的密钥。"),
}


def validate_api_key(api_key: str) -> str:
    """通用校验 API Key 形态，返回面向用户的中文文案；合法或留空返回空串。"""
    return _API_KEY_HINTS.get(validate_api_key_code(api_key), "")


def _fatal_hint(status: int, detail: str) -> str:
    """把致命 HTTP 状态码翻译成可操作的中文提示。"""
    if status in (401, 403):
        head = "鉴权失败（HTTP %d）：API Key 无效、欠费或无权限。" % status
    elif status == 404:
        head = "模型或接口地址不存在（HTTP 404）。"
    else:
        head = "请求被服务端拒绝（HTTP %d）。" % status
    return head + "请检查 API Key、模型名与接口地址后重试。服务端信息：" + (detail or "")


def fetch_remote_models(base_url: str, api_key: str,
                        timeout: float = 20.0) -> list[str]:
    """拉取 OpenAI 兼容端点的可用模型列表（GET /models），返回模型 id。

    供设置页「获取模型」下拉使用；任何网络 / 结构异常都抛 CloudTranslateError，
    调用方据此提示，用户仍可手动输入模型名。
    """
    url = (base_url or "").rstrip("/") + "/models"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8")[:200]
        except OSError:
            pass
        raise CloudTranslateError(f"HTTP {e.code}：{detail}") from e
    except (urllib.error.URLError, ValueError, OSError) as e:
        raise CloudTranslateError(f"获取模型失败：{e}") from e
    ids: list[str] = []
    for item in data.get("data", []) if isinstance(data, dict) else []:
        if isinstance(item, dict):
            mid = item.get("id")
            if mid and mid not in ids:
                ids.append(str(mid))
    if not ids:
        raise CloudTranslateError("该端点返回的模型列表为空。")
    return ids


class CloudTranslator:
    """对 OpenAI 兼容端点发起单条翻译。"""

    def __init__(self, base_url: str, api_key: str, model: str,
                 enable_thinking: bool = True):
        self.base_url = (base_url or "").rstrip("/")
        self.api_key = api_key or ""
        self.model = model or ""
        # 默认开启思考链以获得更准译文；需要非思考提速时可显式传 False。
        self.enable_thinking = enable_thinking

    def _request(self, text: str, temp: float, timeout: float) -> str:
        # 发送前先校验密钥：非法 Key（如含中文的文件路径）在本地构造请求头时就会
        # 崩溃，这里提前以致命错误中止，避免逐条静默失败、进度条秒冲。
        bad = validate_api_key(self.api_key)
        if bad:
            raise FatalCloudError(bad)
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": C.SYSTEM_PROMPT},
                {"role": "user", "content": text},
            ],
            "temperature": temp,
            "stream": False,
        }
        if self.enable_thinking:
            # 思考模式：不发 max_tokens，由服务端按思考模式默认 64K 预算，
            # 保证思考链再长也不会把正文挤空（finish_reason=length 空译文）。
            pass
        else:
            # 非思考模式：显式关闭思考并按文本估算 max_tokens 以提速省成本；
            # 不支持该字段的端点会忽略未知字段，不影响调用。
            payload["max_tokens"] = C.estimate_max_tokens(
                text, thinking=False)
            payload["thinking"] = {"type": "disabled"}
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        req = urllib.request.Request(
            self.base_url + "/chat/completions", data=body,
            headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8")[:200]
            except OSError:
                pass
            # 鉴权 / 模型不存在 / 请求被拒属致命错误，立即中止整体；其余状态码
            # （限流、网关错误等）按单条可容忍失败处理，保留英文继续其余条目。
            if e.code in FATAL_STATUS:
                raise FatalCloudError(_fatal_hint(e.code, detail)) from e
            raise CloudTranslateError(f"HTTP {e.code}：{detail}") from e
        except (urllib.error.URLError, ValueError, OSError) as e:
            # 网络层错误（断连、超时、DNS）多为偶发，单条保留英文；本地构造阶段的
            # 非法字符已在方法开头的预检拦截，这里兜底按可容忍错误处理。
            raise CloudTranslateError(f"请求失败：{e}") from e
        try:
            return (data["choices"][0]["message"].get("content", "")
                    or "").strip()
        except (KeyError, IndexError, AttributeError) as e:
            raise CloudTranslateError(f"返回结构异常：{data}") from e

    def translate_one(self, text: str,
                      timeout: float = C.REQUEST_TIMEOUT) -> str:
        """翻译单条；正常温度 + 低温各试一次，均空则抛错（上层保留英文）。

        致命错误（非法 Key、鉴权失败、模型不存在等）立即向上抛出、不做第二次
        重试——配置问题不会因换温度而恢复，重试只会拖慢中止。
        """
        last = ""
        for temp in (C.DEFAULT_TEMP, C.DEFAULT_RETRY_TEMP):
            try:
                last = self._request(text, temp, timeout)
            except FatalCloudError:
                raise
            if last:
                return last
        raise CloudTranslateError(
            f"模型返回空译文，保留英文原文。原文：{text}；候选：{last}")
