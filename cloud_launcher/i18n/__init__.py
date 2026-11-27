# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cloudy Launcher 多语言（i18n）子系统。

导入本包即自动装载简体中文 / 英文 / 繁体中文三语字典，并提供模块级 :func:`t`
翻译函数与 :data:`i18n` 状态单例。设置页与各业务模块统一从这里取文案。
"""
from .core import (
    FALLBACK_LANGUAGE,
    LANG_EN_US,
    LANG_SYSTEM,
    LANG_ZH_CN,
    LANG_ZH_TW,
    SUPPORTED_LANGUAGES,
    VALID_SETTINGS,
    I18nState,
    detect_system_language,
    i18n,
    t,
)
from .messages_en_us import MESSAGES as EN_US_MESSAGES
from .messages_zh_cn import MESSAGES as ZH_CN_MESSAGES
from .messages_zh_tw import MESSAGES as ZH_TW_MESSAGES

# 导入即装载三语字典，保证业务代码 import 后 t() 立即可用。
i18n.load_tables({
    LANG_ZH_CN: ZH_CN_MESSAGES,
    LANG_EN_US: EN_US_MESSAGES,
    LANG_ZH_TW: ZH_TW_MESSAGES,
})

__all__ = [
    "FALLBACK_LANGUAGE",
    "LANG_EN_US",
    "LANG_SYSTEM",
    "LANG_ZH_CN",
    "LANG_ZH_TW",
    "SUPPORTED_LANGUAGES",
    "VALID_SETTINGS",
    "I18nState",
    "detect_system_language",
    "i18n",
    "t",
]
