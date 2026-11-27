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

"""旧式 ``.lang``（Java properties 风格）语言文件的解析与写回（纯标准库）。

1.12.2 及更早的标准语言文件（``assets/<ns>/lang/en_us.lang``），以及部分 mod 手册
（如匠魂 ``assets/<ns>/book/<book>/<lang>/language.lang``）使用 ``key=value`` 的
properties 文本。本模块逐行解析，注释 / 空行原样保留，翻译时只替换键值行的
value，保持行顺序、key 与分隔符不变，避免破坏注释与排版。
"""

# 注释前缀：Minecraft .lang 用 #，匠魂手册用 //，Java properties 另有 !。
_COMMENT_PREFIXES = ("#", "!", "//")


def _is_comment(stripped: str) -> bool:
    return bool(stripped) and any(stripped.startswith(p)
                                  for p in _COMMENT_PREFIXES)


def _split_entry(line: str):
    """按第一个 ``=`` 拆成 (prefix, key, value)；非键值行返回 None。

    prefix 含 key、key 前后空白与分隔符，写回时原样复用，保证排版不变。
    """
    idx = line.find("=")
    if idx < 0:
        return None
    key = line[:idx].strip()
    if not key:
        return None
    return line[:idx + 1], key, line[idx + 1:]


def extract_pairs(text: str) -> dict:
    """提取 key -> value（仅键值行，重复 key 取后者）。"""
    pairs: dict = {}
    for line in text.splitlines():
        parsed = _split_entry(line)
        if parsed is None:
            continue
        _prefix, key, value = parsed
        pairs[key] = value
    return pairs


def apply_translations(text: str, translations: dict) -> str:
    """以原文为底，按键值行 key 替换 value，返回新文本。

    注释、空行、行顺序与 key 分隔符全部保留；``translations`` 未覆盖的 key
    保持原 value。结尾换行符按原文保留。
    """
    trailing_newline = text.endswith(("\n", "\r"))
    out: list = []
    for line in text.splitlines():
        parsed = _split_entry(line)
        if parsed is None:
            out.append(line)
            continue
        prefix, key, old_value = parsed
        out.append(prefix + translations.get(key, old_value))
    result = "\n".join(out)
    if trailing_newline:
        result += "\n"
    return result
