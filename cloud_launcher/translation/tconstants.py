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
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""AI 翻译常量、预置供应商与默认配置。

供应商配置（含 API key）保存在应用数据目录的 ``ai_providers.json``，不写入源码、
不打进 exe；预置 DeepSeek，并允许用户添加任意 OpenAI 兼容端点（base_url + key +
model），从而接入市面任意大模型。
"""
import os

# 语言文件名（Minecraft 1.11+ 为小写 JSON）。
LANG_EN = "en_us.json"
LANG_ZH = "zh_cn.json"

# 云端采样参数。
DEFAULT_TEMP = 0.2
DEFAULT_RETRY_TEMP = 0.1
# 单条输出 token 上限：正文 + 思考链预算，最终不超过该上限。
MAX_TOKENS_CAP = 1024
# 思考型模型（如 deepseek-v4-pro）会先输出 reasoning_content 再给正文，需为推理链
# 预留固定预算，否则短文本的 max_tokens 被思考耗尽、正文为空而误判失败。
REASONING_BUDGET = 256
# 单条 HTTP 请求超时（秒）。
REQUEST_TIMEOUT = 60.0
# 云端翻译并发线程数（HTTP 为 IO 等待，适度并发；受供应商限速影响）。
CLOUD_WORKERS = 4

# 资源包 pack_format 不写死：按实例真实 MC 版本探测，见 pack_format.py。
# 资源包展示名（写入 pack.mcmeta 描述）。
PACK_TITLE = "云朵启动器 AI 汉化资源包"

# 供应商配置文件名（位于 CLY 数据目录，不入库、不打包）。
PROVIDERS_FILE = "ai_providers.json"

# 自定义供应商未命名时写入的稳定标记；界面展示时按当前语种翻译，不直接显示。
DEFAULT_CUSTOM_NAME = "__default_custom__"

# 翻译系统提示词：只输出译文，不解释；保留必要专有名词。
SYSTEM_PROMPT = (
    "你是专业的 Minecraft 模组汉化翻译助手。把英文界面文本翻译成自然、符合"
    "Minecraft 中文习惯的简体中文。只输出译文本身，不要解释、不要加引号、不要"
    "保留行首 EN/ZH 标记；遇到没有合适中文的专有名词（如部分 API 名）可保留原文。"
)

# 预置供应商：DeepSeek 官方（OpenAI 兼容）。id 固定，内置不可删除，可填 key。
PRESET_PROVIDERS = [
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "models": ["deepseek-flash", "deepseek-v4-pro"],
        "need_key": True,
        "builtin": True,
    },
]


def estimate_max_tokens(text: str, thinking: bool = True) -> int:
    """按英文词数估算 max_tokens。

    正文按词数（手册长段落需要更大上限）；思考模式再统一加
    :data:`REASONING_BUDGET`，保证推理链不会挤占正文；非思考模式只留正文预算。
    """
    words = max(1, len(text.split()))
    body = max(80, words * 3)
    if thinking:
        return min(MAX_TOKENS_CAP, REASONING_BUDGET + body)
    return min(MAX_TOKENS_CAP, body)


def providers_file_path() -> str:
    """供应商配置文件绝对路径（CLY/ai_providers.json）。"""
    from ..resources import data_dir
    return os.path.join(data_dir(), PROVIDERS_FILE)


# ---------------------------------------------------------------------------
# 本地模型分级（与小云 AI 的 model_grade 口径一致：数字越小、模型越大、译文越准）
# ---------------------------------------------------------------------------
GRADE_1 = "一级"
GRADE_2 = "二级"
GRADE_3 = "三级"
GRADE_KEYS = (GRADE_1, GRADE_2, GRADE_3)

# 各等级推荐的物理内存（GB，纯 CPU 推理，含运行时与上下文余量）。
GRADE_RAM_GB = {
    GRADE_1: 16,
    GRADE_2: 3,
    GRADE_3: 2,
}
# 各等级默认的模型规模标签（用于界面标注）。
GRADE_SIZE_LABEL = {
    GRADE_1: "8B",
    GRADE_2: "3B",
    GRADE_3: "1.5B",
}
# 各等级内置模型的完整名称（仅用于界面展示，不写死任何路径）。
GRADE_MODEL_NAME = {
    GRADE_1: "DeepSeek-R1-Distill-Llama-8B",
    GRADE_2: "Qwen2.5-3B-Instruct",
    GRADE_3: "DeepSeek-R1-Distill-Qwen-1.5B",
}
