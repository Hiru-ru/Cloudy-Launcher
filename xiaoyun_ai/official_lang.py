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

"""联网拉取 Minecraft 官方简体中文语言文件（纯标准库 urllib，带磁盘缓存）。

链路（BMCL 镜像优先、Mojang 官方兜底，任一环节失败都安全降级、不阻断翻译）：

1. 版本清单 ``version_manifest_v2.json`` → 找到目标版本的版本 JSON 地址；
2. 版本 JSON 的 ``assetIndex.url`` → 资产索引；
3. 资产索引里 ``minecraft/lang/zh_cn.json``（旧版为 ``.lang``）的对象哈希；
4. 按哈希下载资产（BMCL ``/assets`` 优先、官方 ``objects`` 兜底），解析成
   ``key -> 官方中文`` 字典，供术语表合并。

结果统一以 JSON 字典缓存到缓存根的 :data:`~ai_constants.OFFICIAL_CACHE_DIRNAME`
目录，官方译名稳定，命中缓存直接复用、不重复联网。
"""
import json
import os
import re
import urllib.request

import ai_constants as C
import lang_properties
import self_payload

# 现代 / 旧版语言文件在资产索引里的键。
_JSON_LANG_KEY = "minecraft/lang/zh_cn.json"
_LANG_LANG_KEY = "minecraft/lang/zh_cn.lang"
# 缓存文件名清洗：保留版本号常见字符，其余替换为下划线。
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def _http_get(url: str, timeout: int) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": C.AI_APP_NAME + "/" + C.AI_VERSION})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _http_get_json(url: str, timeout: int):
    return json.loads(_http_get(url, timeout).decode("utf-8"))


def _try_urls(urls, timeout: int, parse):
    """依次尝试多个 URL，返回首个成功解析结果；全部失败抛出最后一个异常。"""
    last_error = None
    for url in urls:
        try:
            return parse(url, timeout)
        except (OSError, ValueError, KeyError) as exc:
            last_error = exc
            continue
    if last_error is not None:
        raise last_error
    raise OSError("无可用地址")


def _find_version_url(manifest: dict, version_id: str) -> str:
    for item in manifest.get("versions", []):
        if item.get("id") == version_id:
            return str(item.get("url") or "")
    return ""


def _download_object(object_hash: str, name: str) -> bytes:
    """按哈希下载资产：BMCL 镜像优先，官方 objects 兜底。"""
    bmcl = C.BMCL_ASSET_URL.format(
        prefix=object_hash[:2], hash=object_hash)
    try:
        return _http_get(bmcl, C.ASSET_HTTP_TIMEOUT)
    except OSError:
        official = C.OFFICIAL_OBJECT_URL.format(
            hash=object_hash, name=name)
        return _http_get(official, C.ASSET_HTTP_TIMEOUT)


def _fetch_official(version_id: str) -> dict:
    """完整联网链路，返回官方中文 key->value 字典。"""
    # 1) 版本清单 → 版本 JSON 地址。
    manifest = _try_urls(
        C.VERSION_MANIFEST_URLS, C.META_HTTP_TIMEOUT, _http_get_json)
    version_url = _find_version_url(manifest, version_id)
    if not version_url:
        raise KeyError("版本清单中找不到版本：%s" % version_id)

    # 2) 版本 JSON → 资产索引地址。
    version_json = _http_get_json(version_url, C.META_HTTP_TIMEOUT)
    asset_index_url = str(
        version_json.get("assetIndex", {}).get("url") or "")
    if not asset_index_url:
        raise KeyError("版本 JSON 缺少 assetIndex：%s" % version_id)

    # 3) 资产索引 → 语言文件对象哈希（现代 .json 优先，旧版 .lang 兜底）。
    asset_index = _http_get_json(asset_index_url, C.META_HTTP_TIMEOUT)
    objects = asset_index.get("objects", {})
    entry = objects.get(_JSON_LANG_KEY)
    is_legacy = False
    if entry is None:
        entry = objects.get(_LANG_LANG_KEY)
        is_legacy = True
    if not entry or not entry.get("hash"):
        raise KeyError("资产索引中找不到官方中文语言文件：%s" % version_id)

    # 4) 下载并解析。
    raw = _download_object(
        entry["hash"], _LANG_LANG_KEY if is_legacy else _JSON_LANG_KEY)
    if is_legacy:
        mapping = lang_properties.extract_pairs(raw.decode("utf-8-sig"))
    else:
        data = json.loads(raw.decode("utf-8-sig"))
        mapping = data if isinstance(data, dict) else {}
    return {k: v for k, v in mapping.items() if isinstance(v, str)}


def _cache_path(version_id: str, cache_root: str) -> str:
    safe = _UNSAFE.sub("_", str(version_id)).strip("._") or "version"
    return os.path.join(
        cache_root, C.OFFICIAL_CACHE_DIRNAME, safe + ".json")


def load_official_zh(version_id: str, cache_root: str = "",
                     force: bool = False) -> dict:
    """返回官方简体中文 ``key -> 中文`` 字典；任何联网 / 解析失败都返回空字典。

    优先读磁盘缓存；``force`` 为真时强制重新联网。缓存根缺省复用
    :func:`self_payload._cache_root`，与模型释放目录同一可写根。
    """
    root = cache_root or self_payload._cache_root()
    path = _cache_path(version_id, root)
    if not force and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
    try:
        mapping = _fetch_official(version_id)
    except (OSError, ValueError, KeyError):
        # 联网失败不阻断：返回空，调用方回退本地模型。
        return {}
    if mapping:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(mapping, handle, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass
    return mapping
