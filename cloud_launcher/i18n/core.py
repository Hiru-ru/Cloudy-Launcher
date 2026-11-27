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

"""多语言（i18n）核心：语言状态、系统语言探测与翻译函数。

设计口径（v1.6.2.0）：

- 支持三种实际语言：简体中文 ``zh_CN``、英文 ``en_US``、繁体中文 ``zh_TW``；
  用户设置里另有一个 ``system``（跟随系统），启动 / 切换时解析成上面三者之一。
- 核心只用 Python 标准库、不依赖 Qt，便于在后台线程与单元测试中使用；UI 层通过
  监听回调（:meth:`I18nState.add_listener`）感知语言切换并重建文本。
- 翻译查找带安全回退链：当前语言 → 简体中文 → 原样返回 key。因此尚未迁移的旧中文
  字符串在任何语言下都不会让程序崩溃或显示成空白。
"""
from __future__ import annotations

import ctypes
import locale
import os

# 用户可选设置（含“跟随系统”）。
LANG_SYSTEM = "system"
# 实际生效的三种语言。
LANG_ZH_CN = "zh_CN"
LANG_EN_US = "en_US"
LANG_ZH_TW = "zh_TW"

# 可作为具体语言的选项。
SUPPORTED_LANGUAGES = (LANG_ZH_CN, LANG_EN_US, LANG_ZH_TW)
# 设置页允许保存的全部取值（含跟随系统）。
VALID_SETTINGS = (LANG_SYSTEM,) + SUPPORTED_LANGUAGES

# 本软件基线是中文，探测到不支持的系统语言时统一回退简体中文。
FALLBACK_LANGUAGE = LANG_ZH_CN


# --------------------------------------------------------------------------- #
# 系统语言探测
# --------------------------------------------------------------------------- #
def _windows_locale_name() -> str:
    """通过 Windows API 取当前用户区域名（如 ``zh-Hans-CN`` / ``zh-TW`` / ``en-US``）。

    非 Windows 或调用失败时返回空串，由调用方回退到标准库 ``locale``。
    """
    try:
        kernel32 = ctypes.windll.kernel32
        buffer = ctypes.create_unicode_buffer(85)
        result = kernel32.GetUserDefaultLocaleName(buffer, 85)
        if result:
            return str(buffer.value or "")
    except (AttributeError, OSError, ValueError):
        return ""
    return ""


def _normalize(name: str) -> str:
    """把各种形态的区域名归一化成小写、下划线分隔的片段，如 ``zh_hant_tw``。"""
    return str(name or "").strip().lower().replace("-", "_")


def _classify(name: str) -> str:
    """按区域名片段判断属于哪种受支持语言；无法判断返回空串。"""
    normalized = _normalize(name)
    if not normalized:
        return ""
    if normalized.startswith("zh"):
        # 繁体口径：繁体脚本标记 hant，或台 / 港 / 澳地区。
        if ("hant" in normalized
                or "tw" in normalized
                or "hk" in normalized
                or "mo" in normalized):
            return LANG_ZH_TW
        # 简体脚本标记 hans 或其余中文地区（含大陆、新加坡等）。
        return LANG_ZH_CN
    if normalized.startswith("en"):
        return LANG_EN_US
    return ""


def detect_system_language() -> str:
    """探测当前系统应使用的语言，返回三者之一；任何异常都安全回退。"""
    candidates: list[str] = []

    # ① Windows 原生区域名（最可靠，能区分简繁脚本）。
    win_name = _windows_locale_name()
    if win_name:
        candidates.append(win_name)

    # ② 标准库 locale（跨平台兜底）。
    try:
        default_locale = locale.getdefaultlocale()
        if default_locale and default_locale[0]:
            candidates.append(str(default_locale[0]))
    except (ValueError, TypeError):
        pass
    try:
        current_locale = locale.getlocale()
        if current_locale and current_locale[0]:
            candidates.append(str(current_locale[0]))
    except (ValueError, TypeError):
        pass

    # ③ 相关环境变量（部分平台由它们决定语言）。
    for env_key in ("LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES"):
        value = os.environ.get(env_key)
        if value:
            candidates.append(value)

    for candidate in candidates:
        decision = _classify(candidate)
        if decision:
            return decision
    return FALLBACK_LANGUAGE


# --------------------------------------------------------------------------- #
# 语言状态单例
# --------------------------------------------------------------------------- #
class I18nState:
    """持有当前语言设置与语言字典，并在切换时通知监听者。"""

    def __init__(self) -> None:
        self._setting: str = LANG_SYSTEM
        self._resolved: str = FALLBACK_LANGUAGE
        self._tables: dict[str, dict[str, str]] = {}
        self._listeners: list = []
        self._loaded = False

    # ---- 语言字典装载 ----
    def load_tables(self, tables: dict[str, dict[str, str]]) -> None:
        """注入各语言字典（key=语言代码，value=翻译映射），合并已有内容。"""
        for lang, table in tables.items():
            if lang not in SUPPORTED_LANGUAGES or not isinstance(table, dict):
                continue
            existing = self._tables.setdefault(lang, {})
            for message_key, value in table.items():
                existing[str(message_key)] = str(value)
        self._loaded = True

    @property
    def is_loaded(self) -> bool:
        return self._loaded

    # ---- 设置解析 ----
    def resolve(self, setting: str) -> str:
        """把用户设置（可能是 system）解析成实际语言代码。"""
        if setting == LANG_SYSTEM:
            return detect_system_language()
        if setting in SUPPORTED_LANGUAGES:
            return setting
        return FALLBACK_LANGUAGE

    def initialize(self, setting: str) -> None:
        """启动时按配置初始化语言（不触发监听回调，因为此刻界面尚未构建）。"""
        setting = setting if setting in VALID_SETTINGS else LANG_SYSTEM
        self._setting = setting
        self._resolved = self.resolve(setting)

    def set_language(self, setting: str) -> None:
        """用户在设置页切换语言；实际语言变化时通知全部监听者。"""
        if setting not in VALID_SETTINGS:
            setting = LANG_SYSTEM
        new_resolved = self.resolve(setting)
        setting_changed = setting != self._setting
        resolved_changed = new_resolved != self._resolved
        self._setting = setting
        self._resolved = new_resolved
        if setting_changed or resolved_changed:
            self._notify()

    # ---- 状态读取 ----
    @property
    def setting(self) -> str:
        """用户保存的设置（可能是 system）。"""
        return self._setting

    @property
    def current(self) -> str:
        """实际生效的具体语言代码。"""
        return self._resolved

    # ---- 翻译 ----
    def t(self, key: str, **kwargs) -> str:
        """按当前语言查找文案；缺失时回退简体中文，再缺失返回 key 本身。

        传入关键字参数时用 ``str.format`` 填充 ``{占位符}``；格式化失败则原样返回，
        避免单个占位符问题导致整个界面报错。
        """
        message_key = str(key)
        value = self._tables.get(self._resolved, {}).get(message_key)
        if value is None:
            value = self._tables.get(LANG_ZH_CN, {}).get(message_key)
        if value is None:
            value = message_key
        if kwargs:
            try:
                value = value.format(**kwargs)
            except (KeyError, IndexError, ValueError):
                pass
        return value

    # ---- 监听（观察者）----
    def add_listener(self, callback) -> None:
        """注册语言切换回调，回调签名为 ``callback(new_language)``。"""
        if callback not in self._listeners:
            self._listeners.append(callback)

    def remove_listener(self, callback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify(self) -> None:
        for callback in list(self._listeners):
            try:
                callback(self._resolved)
            except (RuntimeError, Exception):  # noqa: BLE001
                # 监听者可能是已被 Qt 回收的控件：单个失败不影响其余回调。
                continue


# 模块级单例：全程序共享一份语言状态。
i18n = I18nState()


def t(key: str, **kwargs) -> str:
    """模块级便捷翻译函数，等价于 ``i18n.t(key, **kwargs)``。"""
    return i18n.t(key, **kwargs)
