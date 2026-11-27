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

"""汉化资源包生成：写 pack.mcmeta、各 namespace 语言文件与手册文件，并可打包 zip。

资源包目录结构遵循 Minecraft 约定，游戏内「资源包」启用后即可让对应 mod 的
物品 / 菜单 / 手册显示简体中文。通用支持多种文件形态：

- 标准语言文件：现代 ``zh_cn.json`` 与旧式 ``zh_cn.lang``（properties，保留注释）；
- 手册静态页面：写到对应 zh_cn 路径，深拷贝原结构只替换文本；
- 手册旧式 ``.lang``（如 ``language.lang``）：以原文为底替换 value，注释 / 排版保留。
"""
import json
import os
import zipfile

from . import book_manual
from . import jar_scanner
from . import lang_properties
from . import pack_format
from . import tconstants as C
from .jar_scanner import BookLangTask, BookTask
from ..constants import TRANSLATION_DISCLAIMER


def build_pack(output_dir: str, items: list[tuple],
               version_dir: str | None = None) -> str:
    """根据(任务, 新译文)生成资源包目录。

    BookTask 写手册静态 JSON 页面，BookLangTask 写手册旧式 .lang，标准 LangTask
    按 (namespace, 扩展名) 合并写 lang 目录（.json / .lang）。``version_dir``
    指向实例根目录，用于按真实 MC 版本探测 pack_format；缺省取 output_dir 上一级。
    """
    os.makedirs(output_dir, exist_ok=True)
    # (namespace, ext) -> 完整中文映射（已有中文 + 本次 AI 译文）
    lang_merged: dict[tuple, dict] = {}
    for task, new_zh in items:
        if isinstance(task, BookTask):
            _write_book_page(output_dir, task, new_zh)
            continue
        if isinstance(task, BookLangTask):
            _write_book_lang(output_dir, task, new_zh)
            continue
        key = (task.namespace, task.file_ext)
        bucket = lang_merged.setdefault(key, {})
        bucket.update(task.existing_zh)
        bucket.update(new_zh)

    for (ns, ext), mapping in lang_merged.items():
        lang_dir = os.path.join(output_dir, "assets", ns, "lang")
        os.makedirs(lang_dir, exist_ok=True)
        if ext == ".json":
            with open(os.path.join(lang_dir, C.LANG_ZH), "w",
                      encoding="utf-8") as f:
                json.dump(mapping, f, ensure_ascii=False, indent=2,
                          sort_keys=True)
        else:
            # 旧式 .lang：以英文原文为底写回，保留注释与排版。
            target = os.path.join(lang_dir, "zh_cn.lang")
            source = _find_source_member(items, ns, ext)
            _write_legacy_lang(target, source, mapping)

    mcmeta_dir = version_dir or os.path.dirname(os.path.abspath(output_dir))
    mcmeta = pack_format.build_pack_mcmeta(
        mcmeta_dir, C.PACK_TITLE, TRANSLATION_DISCLAIMER)
    with open(os.path.join(output_dir, "pack.mcmeta"), "w",
              encoding="utf-8") as f:
        json.dump(mcmeta, f, ensure_ascii=False, indent=2)
    return output_dir


def _find_source_member(items: list, ns: str, ext: str) -> tuple:
    """找到产生该 (ns, ext) 标准语言文件的 (jar_path, en_member)。"""
    for task, _new in items:
        if (isinstance(task, jar_scanner.LangTask)
                and task.namespace == ns and task.file_ext == ext):
            return task.jar_path, task.en_member
    return "", ""


def _write_legacy_lang(target: str, source: tuple, mapping: dict) -> None:
    """以源 .lang 文本为底，应用合并译文写到目标；无源文本则按键值逐行输出。"""
    en_text = _read_archive_text(source[0], source[1]) if source[0] else ""
    if en_text:
        out_text = lang_properties.apply_translations(en_text, mapping)
    else:
        out_text = "\n".join("%s=%s" % (k, v) for k, v in mapping.items())
    with open(target, "w", encoding="utf-8") as f:
        f.write(out_text)


def _read_archive_text(archive_path: str, member: str):
    """读取归档内文本成员（支持嵌套定位符）；失败返回 None。"""
    if not archive_path or not member:
        return None
    try:
        with jar_scanner.open_archive(archive_path) as zf:
            with zf.open(member) as f:
                return f.read().decode("utf-8-sig")
    except (KeyError, OSError, zipfile.BadZipFile):
        return None


def _read_archive_json(archive_path: str, member: str):
    """读取归档内 JSON 成员（支持嵌套定位符）；失败返回 None。"""
    try:
        with jar_scanner.open_archive(archive_path) as zf:
            with zf.open(member) as f:
                data = json.loads(f.read().decode("utf-8-sig"))
        return data
    except (KeyError, ValueError, OSError, zipfile.BadZipFile):
        return None


def _write_book_page(output_dir: str, task: BookTask, new_zh: dict) -> None:
    """以英文手册结构为底，应用已有 / 新译文，写到对应 zh_cn 路径。"""
    base = _read_archive_json(task.jar_path, task.en_member)
    if base is None:
        return
    translations = dict(task.existing_zh)
    translations.update(new_zh)
    zh_node = book_manual.apply_translations(base, translations)
    target = os.path.join(output_dir, *task.zh_member.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        json.dump(zh_node, f, ensure_ascii=False, indent=2)


def _write_book_lang(output_dir: str, task: BookLangTask, new_zh: dict) -> None:
    """以手册英文 .lang 为底，应用已有 / 新译文，写到对应 zh_cn 路径。"""
    en_text = _read_archive_text(task.jar_path, task.en_member)
    if en_text is None:
        return
    translations = dict(task.existing_zh)
    translations.update(new_zh)
    out_text = lang_properties.apply_translations(en_text, translations)
    target = os.path.join(output_dir, *task.zh_member.split("/"))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "w", encoding="utf-8") as f:
        f.write(out_text)


def zip_pack(pack_dir: str, zip_path: str) -> str:
    """把资源包目录打包为 zip（游戏可直接作为资源包导入），返回 zip 路径。"""
    if os.path.exists(zip_path):
        os.remove(zip_path)
    base = os.path.dirname(os.path.abspath(pack_dir))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for dirpath, _dirs, files in os.walk(pack_dir):
            for fn in files:
                full = os.path.join(dirpath, fn)
                arc = os.path.relpath(full, base)
                zf.write(full, arc)
    return zip_path
