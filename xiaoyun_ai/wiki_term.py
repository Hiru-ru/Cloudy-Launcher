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

"""单条英文术语联网查 Minecraft Wiki 中文官方译名（纯标准库，带 TTL 磁盘缓存）。

普通 ``action=query&list=search`` 只返回英文页标题，不能当译文；这里固定用
``prop=langlinks&lllang=zh`` 取该英文页对应的中文 interwiki 链接，即官方中文译名
（如 Cobblestone→圆石、Creeper→苦力怕）。模组专有概念（如 Smeltery）在 Wiki 无
中文页，返回空串、回退本地模型，绝不拿英文页标题冒充译文。

结果（含"无中文"的空结果）按 :data:`~ai_constants.WIKI_CACHE_TTL` 缓存，避免对
同一词条反复请求。
"""
import json
import os
import re
import time
import urllib.parse
import urllib.request

import ai_constants as C
import self_payload

_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _build_url(title: str) -> str:
    query = urllib.parse.urlencode({
        "action": "query",
        "format": "json",
        "prop": "langlinks",
        "lllang": "zh",
        "redirects": "1",
        "titles": title,
    })
    return C.WIKI_API + "?" + query


def _parse_langlinks(data: dict) -> str:
    pages = data.get("query", {}).get("pages", {})
    for page in pages.values():
        if not isinstance(page, dict) or page.get("missing") is not None:
            continue
        langlinks = page.get("langlinks")
        if isinstance(langlinks, list) and langlinks:
            zh = langlinks[0].get("*", "")
            if zh:
                return str(zh)
    return ""


def _fetch_zh(title: str) -> str:
    request = urllib.request.Request(
        _build_url(title),
        headers={"User-Agent": C.AI_APP_NAME + "/" + C.AI_VERSION})
    with urllib.request.urlopen(
            request, timeout=C.META_HTTP_TIMEOUT) as response:
        data = json.loads(response.read().decode("utf-8"))
    return _parse_langlinks(data)


def _cache_path(title: str, cache_root: str) -> str:
    safe = _UNSAFE.sub("_", title).strip("._") or "term"
    return os.path.join(cache_root, C.WIKI_CACHE_DIRNAME, safe + ".json")


def lookup_zh(title: str, cache_root: str = "",
              force: bool = False) -> str:
    """返回英文术语的中文官方译名；无中文 / 联网失败返回空串。

    命中未过期缓存直接复用；过期或 ``force`` 时重新联网，联网失败则回退旧缓存
    （若有），不阻断翻译。
    """
    root = cache_root or self_payload._cache_root()
    path = _cache_path(title, root)
    cached = None
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                cached = json.load(handle)
        except (OSError, ValueError):
            cached = None
    fresh = (
        isinstance(cached, dict)
        and (time.time() - float(cached.get("ts", 0)) < C.WIKI_CACHE_TTL))
    if not force and fresh:
        return str(cached.get("zh", ""))

    try:
        zh = _fetch_zh(title)
    except (OSError, ValueError, KeyError):
        # 联网失败：有旧缓存就用旧缓存，否则返回空。
        if isinstance(cached, dict):
            return str(cached.get("zh", ""))
        return ""

    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump({"zh": zh, "ts": time.time()},
                      handle, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        pass
    return zh
