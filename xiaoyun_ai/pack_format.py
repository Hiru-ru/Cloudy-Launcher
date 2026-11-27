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

"""资源包 pack_format 版本探测（纯标准库 json/os/re）。

不同 Minecraft 版本要求资源包 ``pack.mcmeta`` 写不同的 ``pack_format``，写高了
会被游戏判为「不兼容」而拒绝加载。本模块从实例目录的版本 JSON（Forge / 原生
启动器 profile）读出真实 MC 版本，再映射到对应 pack_format；``supported_formats``
区间字段仅 1.20.2（format 18）起才支持，老版本不写。
"""
import json
import os
import re

# 探测失败时的兜底 pack_format（与历史行为一致，覆盖 1.20 一线）。
FALLBACK_PACK_FORMAT = 15
# supported_formats 区间字段从该 pack_format（1.20.2）起才被游戏识别。
RANGE_SUPPORT_MIN_FORMAT = 18
# 新版本区间上界（取较大值，尽量向后续版本兼容）。
RANGE_MAX = 99

# 形如 1.16.5 / 1.20 / 1.21.1 的版本号。
_VERSION_RE = re.compile(r"^1\.(\d{1,2})(?:\.(\d{1,2}))?$")
# 从 mods jar 文件名提取 MC 版本（要求主版本为 1，避免误抓 mod 自身版本）。
_JAR_VERSION_RE = re.compile(r"(?<![\d.])(1\.\d{1,2}(?:\.\d{1,2})?)(?:[-.Xx]|$)")
# 版本 JSON 中需要跳过的非 profile 文件。
_SKIP_JSON = {"usercache.json", "usernamecache.json"}

# (该 format 适用的最低版本, pack_format)，按版本升序；匹配时取 version >= 边界
# 的最后一项。
_FORMAT_BOUNDARIES = (
    ((1, 6, 1), 1),
    ((1, 9, 0), 2),
    ((1, 11, 0), 3),
    ((1, 13, 0), 4),
    ((1, 15, 0), 5),
    ((1, 16, 2), 6),
    ((1, 17, 0), 7),
    ((1, 18, 0), 8),
    ((1, 19, 0), 9),
    ((1, 19, 3), 12),
    ((1, 19, 4), 13),
    ((1, 20, 0), 15),
    ((1, 20, 2), 18),
    ((1, 20, 5), 32),
    ((1, 21, 0), 34),
    ((1, 21, 2), 42),
    ((1, 21, 4), 46),
    ((1, 21, 5), 55),
    ((1, 21, 6), 64),
    ((1, 21, 8), 67),
)


def parse_version(text: str) -> tuple[int, int, int] | None:
    """把 '1.16.5' 解析为 (1, 16, 5)；缺省补丁号按 0；无法识别返回 None。"""
    if not isinstance(text, str):
        return None
    m = _VERSION_RE.match(text.strip())
    if not m:
        return None
    minor = int(m.group(1))
    patch = int(m.group(2)) if m.group(2) else 0
    return (1, minor, patch)


def pack_format_for(version: str) -> int:
    """按 MC 版本字符串返回对应 pack_format；无法识别时回退默认值。"""
    parsed = parse_version(version)
    if parsed is None:
        return FALLBACK_PACK_FORMAT
    fmt = FALLBACK_PACK_FORMAT
    for boundary, value in _FORMAT_BOUNDARIES:
        if parsed >= boundary:
            fmt = value
        else:
            break
    return fmt


def _read_json(path: str):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _profile_candidates(version_dir: str) -> list[dict]:
    """枚举实例目录顶层的版本 profile JSON（跳过缓存文件）。"""
    profiles = []
    try:
        names = os.listdir(version_dir)
    except OSError:
        return profiles
    for name in names:
        if not name.lower().endswith(".json") or name in _SKIP_JSON:
            continue
        data = _read_json(os.path.join(version_dir, name))
        if isinstance(data, dict):
            profiles.append(data)
    return profiles


def _resolve_inherits(version_dir: str, parent_id: str) -> str:
    """跟随 inheritsFrom 到 .minecraft/versions/<parent>/<parent>.json 取版本。"""
    # version_dir 通常为 .minecraft/versions/<alias>，向上两级即 .minecraft。
    mc_root = os.path.dirname(os.path.dirname(os.path.abspath(version_dir)))
    parent_json = os.path.join(mc_root, "versions", parent_id,
                               parent_id + ".json")
    parent = _read_json(parent_json)
    if isinstance(parent, dict):
        for field in ("minecraftVersion", "clientVersion"):
            value = parent.get(field)
            if isinstance(value, str) and parse_version(value):
                return value.strip()
    return ""


def _version_from_mods(version_dir: str) -> str:
    """从 mods 下 jar 文件名提取 MC 版本，取出现次数最多者。"""
    mods_dir = os.path.join(version_dir, "mods")
    counts: dict[str, int] = {}
    if not os.path.isdir(mods_dir):
        return ""
    try:
        names = os.listdir(mods_dir)
    except OSError:
        return ""
    for name in names:
        if not name.lower().endswith(".jar"):
            continue
        for m in _JAR_VERSION_RE.finditer(name):
            counts[m.group(1)] = counts.get(m.group(1), 0) + 1
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


def detect_mc_version(version_dir: str) -> str:
    """探测实例目录对应的 MC 版本字符串；无法确定返回空串。

    优先级：版本 profile 的 minecraftVersion / clientVersion → inheritsFrom
    父 profile → assets / assetIndex.id → mods jar 文件名。
    """
    for profile in _profile_candidates(version_dir):
        # 精确版本字段优先。
        for field in ("minecraftVersion", "clientVersion"):
            value = profile.get(field)
            if isinstance(value, str) and parse_version(value):
                return value.strip()
        # 跟随继承的父版本：inheritsFrom 本身通常就是精确 MC 版本号（如 1.16.5），
        # 先直接识别；父 profile 存在时再用其中的 minecraftVersion 兜底。旧逻辑只
        # 依赖父 profile 文件，文件缺失时会退回到不精确的 assetIndex（如 1.16），
        # 把 pack_format 低估为 5，而 1.16.5 实际需要 6，游戏据此提示不兼容。
        parent_id = profile.get("inheritsFrom")
        if isinstance(parent_id, str) and parent_id.strip():
            pid = parent_id.strip()
            if parse_version(pid):
                return pid
            inherited = _resolve_inherits(version_dir, pid)
            if inherited:
                return inherited
    # 再扫一遍，退而求其次用 assets / assetIndex 主版本。
    for profile in _profile_candidates(version_dir):
        assets = profile.get("assets")
        if not isinstance(assets, str):
            asset_index = profile.get("assetIndex")
            assets = asset_index.get("id") if isinstance(asset_index, dict) else ""
        if isinstance(assets, str) and parse_version(assets):
            return assets.strip()
    # 最后从 mod jar 文件名推断。
    return _version_from_mods(version_dir)


def build_pack_mcmeta(version_dir: str, title: str, disclaimer: str) -> dict:
    """生成与实例 MC 版本匹配的 pack.mcmeta 内容。"""
    version = detect_mc_version(version_dir)
    fmt = pack_format_for(version) if version else FALLBACK_PACK_FORMAT
    pack: dict = {"pack_format": fmt}
    if fmt >= RANGE_SUPPORT_MIN_FORMAT:
        pack["supported_formats"] = {
            "min_inclusive": fmt,
            "max_inclusive": RANGE_MAX,
        }
    pack["description"] = f"{title}（{disclaimer}）"
    return {"pack": pack}
