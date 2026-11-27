# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Xiaoyun AI / 小云 AI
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

"""手册 / 书籍 JSON 的可翻译片段提取与写回（纯标准库 json）。

匠魂等 mod 的手册页面（如 ``assets/<ns>/book/<book>/en_us/<page>.json``）把文本
放在嵌套结构里，语言是路径中的目录段。本模块按「字段白名单」递归提取自然语言
片段并记录 JSON Pointer，翻译后按 Pointer 写回，保证图片、资源 id、内部结构
原样保留。

可翻译字段：
- ``title`` / ``subText``（字符串）；
- ``text``（字符串，或字符串对象数组里的 ``text``）；
- ``description`` 数组内对象的 ``text``；
- ``operations`` 中 ``action == "add_group"`` 对象的 ``data``（分组显示名）；
- 任意位置数组里的纯字符串（如 ``effects`` / ``properties`` 短语）：不按字段名
  写死，统一用 :func:`looks_like_natural_language` 基于字符串形态判定，资源定位符
  （``tconstruct:xxx``）、snake_case 内部名（``structurereq``）自动排除。
其余键（``file``、``id``、``modifier_id``、``recipe``、multiblock 的 nbt 路径等）
一律不翻译。
"""
import copy
import re

# 直接可翻译的字符串键。
_DIRECT_KEYS = ("title", "subText")
# 其内部文本需要递归/直接翻译的容器键。
_TEXT_KEY = "text"
_DESCRIPTION_KEY = "description"
_DATA_KEY = "data"
_ACTION_KEY = "action"
_ADD_GROUP = "add_group"

# 资源定位符：命名空间:路径（如 tconstruct:xxx、minecraft:xxx、含路径/点）。
_RESOURCE_LOCATION = re.compile(r"^[a-z0-9_.\-]+:[a-z0-9_./\-]+$")
# 标识符：全小写字母数字下划线/点/连字符、无空格（snake_case、内部名）。
_IDENTIFIER = re.compile(r"^[a-z0-9_.\-]+$")
# 纯大写 token：全大写字母（可带数字），无空格无小写，视为缩写/代号/罗马数字
# （如 TNT、PVP、EU、II），与含小写的自然语言单词（Durability）区分。
_ALL_CAPS_TOKEN = re.compile(r"^[A-Z][A-Z0-9]*$")
# printf 风格占位符：%s、%d、%1$s、%1$d、%% 等（含参数序号与宽度/精度）。
_PRINTF_PLACEHOLDER = re.compile(r"%%|%(\d+\$)?[-+ #0]*\d*(\.\d+)?[A-Za-z]")
_HAS_LETTER = re.compile(r"[A-Za-z]")


def _is_placeholder_only(text: str) -> bool:
    """整串只由 printf 占位符/数字/标点/空白组成、无自然语言单词（如 %s、%1$s）。

    含占位符的完整句子（如 ``Deals %s damage``）移除占位符后仍有字母，返回 False，
    继续作为可翻译句子处理，避免误伤。
    """
    if "%" not in text:
        return False
    return not _HAS_LETTER.search(_PRINTF_PLACEHOLDER.sub("", text))


def looks_like_natural_language(s) -> bool:
    """通用判定一个字符串是否为应翻译的自然语言（不依赖字段名）。

    视为可翻译：含空白的短语/句子、以及含小写字母的单词（如 ``Durability``）。
    一律排除：资源定位符（``ns:path``）、无空格全小写标识符（snake_case）、
    纯格式串（``%s``、``%1$s``）、无空格纯大写缩写/代号/罗马数字（``TNT``、
    ``EU``、``II``）。含占位符的完整句子（``Deals %s damage``）仍可翻译。
    """
    if not isinstance(s, str):
        return False
    t = s.strip()
    if not t:
        return False
    if _RESOURCE_LOCATION.match(t):
        return False
    # 纯格式串（%s、%1$s）保留，不送入翻译以免占位符被模型改写。
    if _is_placeholder_only(t):
        return False
    if " " in t or "\t" in t:
        return bool(_HAS_LETTER.search(t))
    # 无空格的纯大写缩写/代号/罗马数字（TNT、EU、II）保留。
    if _ALL_CAPS_TOKEN.match(t):
        return False
    if _IDENTIFIER.match(t):
        return False
    return bool(_HAS_LETTER.search(t))


def _escape(seg: str) -> str:
    """构造 JSON Pointer 段（RFC 6901 转义）。"""
    return str(seg).replace("~", "~0").replace("/", "~1")


def _unescape(seg: str) -> str:
    return seg.replace("~1", "/").replace("~0", "~")


def _is_add_group_data(parent: dict) -> bool:
    return isinstance(parent, dict) and parent.get(_ACTION_KEY) == _ADD_GROUP


def extract_segments(node) -> list[tuple[str, str]]:
    """递归提取 (JSON Pointer, 英文原文) 列表；仅含白名单字段的非空字符串。"""
    out: list[tuple[str, str]] = []

    def walk(n, path: str) -> None:
        if isinstance(n, dict):
            for k, v in n.items():
                p = path + "/" + _escape(k)
                if k in _DIRECT_KEYS and isinstance(v, str):
                    if v.strip():
                        out.append((p, v))
                elif k == _TEXT_KEY:
                    if isinstance(v, str):
                        if v.strip():
                            out.append((p, v))
                    else:
                        walk(v, p)
                elif k == _DESCRIPTION_KEY:
                    walk(v, p)
                elif k == _DATA_KEY and isinstance(v, str) and _is_add_group_data(n):
                    if v.strip():
                        out.append((p, v))
                else:
                    walk(v, p)
        elif isinstance(n, list):
            for i, item in enumerate(n):
                ip = path + "/" + str(i)
                if isinstance(item, str):
                    # 数组中的纯字符串（如 effects/properties 短语）：通用自然语言
                    # 判定后收集，资源 id/内部标识符自动排除，不写死字段名。
                    if looks_like_natural_language(item):
                        out.append((ip, item))
                else:
                    walk(item, ip)

    walk(node, "")
    return out


def _descend(root, parts: list[str], create: bool = False):
    obj = root
    for seg in parts:
        if isinstance(obj, list):
            obj = obj[int(seg)]
        else:
            obj = obj[seg]
    return obj


def apply_translations(base_node, translations: dict):
    """以原始英文结构为底，按 Pointer 替换为译文，返回新结构（不修改入参）。"""
    root = copy.deepcopy(base_node)
    for pointer, zh in translations.items():
        parts = [_unescape(s) for s in pointer.split("/")[1:]]
        parent = _descend(root, parts[:-1])
        last = parts[-1]
        if isinstance(parent, list):
            parent[int(last)] = zh
        else:
            parent[last] = zh
    return root


def split_whitespace(text: str) -> tuple[str, str, str]:
    """拆分 (前导空白, 核心文本, 尾随空白)，翻译后可原样拼回。"""
    lead_len = len(text) - len(text.lstrip())
    trail_len = len(text) - len(text.rstrip())
    return text[:lead_len], text.strip(), text[len(text) - trail_len:] if trail_len else ""
