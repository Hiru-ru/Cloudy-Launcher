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

"""术语表：加载官方译名并提供「key / 英文文本」两路查找。

主术语表 ``resources/glossary.json`` 收原版核心与通用译名；``resources/glossary/``
目录下各 mod 文件（如 ``tconstruct.json``）收该 mod 官方译名，启动时合并。翻译流程
先查术语表，命中即采用官方译名、不调用模型，未命中再交给 AI，从而避免小模型把
stone/cobblestone 等近义术语混淆。文本匹配大小写不敏感，仅做整条精确匹配，避免在
句子中误替换。
"""
import glob
import json
import os

import ai_constants as C


class Glossary:
    """官方译名术语表（加载一次，常驻复用）。

    先加载主术语表 ``resources/glossary.json``（原版核心 + 通用），再合并
    ``resources/glossary/*.json`` 各 mod 官方译名文件。任何一个文件缺失或损坏都
    退化为跳过该文件，不阻断主流程。
    """

    def __init__(self, path: str = ""):
        self._by_key: dict = {}
        self._by_text: dict = {}
        # 主术语表；显式传入 path 时（测试）只加载该文件，不扫描 mod 目录。
        self._load(path or C.resource_path("glossary.json"))
        if not path:
            self._load_mod_dir()

    def _absorb(self, data) -> None:
        if not isinstance(data, dict):
            return
        by_key = data.get("by_key", {})
        if isinstance(by_key, dict):
            self._by_key.update(by_key)
        by_text = data.get("by_text", {})
        if isinstance(by_text, dict):
            # 预归一英文键，匹配时对输入做同样的 casefold。
            for k, v in by_text.items():
                self._by_text[str(k).strip().casefold()] = v

    def _load(self, path: str) -> None:
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError):
            # 术语表缺失或损坏时跳过该文件，不阻断主流程。
            data = {}
        self._absorb(data)

    def _load_mod_dir(self) -> None:
        mod_dir = C.resource_path("glossary")
        for p in sorted(glob.glob(os.path.join(mod_dir, "*.json"))):
            self._load(p)

    def merge_official(self, key_map: dict) -> None:
        """合并联网拉取的官方语言文件 ``key -> 中文``（不覆盖内置术语表）。

        内置术语表已有的 key 视为高优先、不被覆盖；只补入新 key，让原版词条命中
        官方译名、不再请求本地模型。
        """
        if not isinstance(key_map, dict):
            return
        for key, value in key_map.items():
            if (isinstance(value, str) and value
                    and key not in self._by_key):
                self._by_key[key] = value

    def lookup(self, key: str = "", text: str = "") -> str:
        """按 (1) 完整 key 精确匹配、(2) 英文文本整条匹配返回官方译名；无命中返回空串。"""
        if key:
            hit = self._by_key.get(key)
            if hit:
                return hit
        if text:
            norm = text.strip()
            if norm:
                hit = self._by_text.get(norm.casefold())
                if hit:
                    return hit
        return ""
