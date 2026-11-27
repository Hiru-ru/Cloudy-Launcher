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

"""散文件强制翻译：扫描并写回 jar 之外、不走语言系统的写死文本。

覆盖四类（只进入对应配置目录，不碰 mods / saves）：
- FancyMenu：``config/fancymenu/**/*.txt`` 的 label/hoverlabel/description/source；
- FTB Quests：``config/ftbquests/**/*.snbt`` 的 title/subtitle/description；
- Patchouli / openloader：``**/en_us/*.json``（JSON Pointer 定位）；
- KubeJS：``kubejs/**/lang/*.json``。

安全约定：
- 写回前把原始文件首次备份到 ``<backup_root>/loose/<相对路径>``，重复运行不覆盖
  首份备份，保证始终能还原到最初版本；
- 资源引用（``[...]``）、含 ``{"placeholder":...}`` 的动态值整体跳过；
- FTB 颜色码 ``&x`` 只在送 AI 时剥离，写回时原样保留前缀；
- 单条翻译缺失/失败则保留原文，不写空值。
"""
import json
import os
import re
import shutil

from . import book_manual
from . import jar_scanner

# 备份根目录名（相对实例根）。
BACKUP_DIRNAME = "cly_backup"
_FM_FIELDS = ("label", "hoverlabel", "description", "source")
_CJK = re.compile(r"[一-鿿]")
_LET = re.compile(r"[A-Za-z]")
# FTB 字段：单字符串或字符串列表。
_FTB_FIELD = re.compile(
    r'(title|subtitle|description)\s*:\s*(?:"([^"]*)"|\[([^\]]*)\])')
_QUOTED = re.compile(r'"((?:[^"\\]|\\.)*)"')
_COLOR_CODE = re.compile(r"&[0-9a-fk-orA-FK-OR]")
_LEAD_COLORS = re.compile(r"^((?:&[0-9a-fk-orA-FK-OR])*)")


def _is_english(text: str) -> bool:
    return bool(_LET.search(text)) and not _CJK.search(text)


def _split_lead_codes(text: str) -> tuple[str, str]:
    lead = _LEAD_COLORS.match(text).group(1)
    return lead, text[len(lead):]


class LooseTask:
    """单个散文件的翻译任务基类。"""

    kind = "loose"

    def __init__(self, file_path: str, root: str, profile: str):
        self.file_path = file_path
        self.root = root
        self.profile = profile
        # unit_id -> 英文原文。
        self.to_translate: dict[str, str] = {}

    @property
    def rel_path(self) -> str:
        return os.path.relpath(self.file_path, self.root)

    def render(self, translations: dict) -> str:  # pragma: no cover - 抽象
        raise NotImplementedError

    def backup_path(self, backup_root: str) -> str:
        return os.path.join(backup_root, "loose", *self.rel_path.split(os.sep))

    def write_back(self, translations: dict, backup_root: str) -> str:
        """首次备份后写回；返回备份路径。只写有译文的单元，其余原样保留。"""
        bp = self.backup_path(backup_root)
        if not os.path.exists(bp):
            os.makedirs(os.path.dirname(bp), exist_ok=True)
            shutil.copy2(self.file_path, bp)
        new_text = self.render(translations)
        # newline="" 保留原始换行；读取时也以 newline="" 保留了 \r\n。
        with open(self.file_path, "w", encoding="utf-8", newline="") as f:
            f.write(new_text)
        return bp


class FancyMenuTask(LooseTask):
    """FancyMenu 行式 key=value 写死文本。"""

    kind = "fancymenu"

    def __init__(self, file_path, root, profile):
        super().__init__(file_path, root, profile)
        with open(file_path, "r", encoding="utf-8", newline="") as f:
            self.raw = f.read()
        self.lines = self.raw.splitlines(keepends=True)
        # 行号 -> (缩进, key, 等号段, 原英文, 行尾)
        self._edits: dict[int, tuple] = {}
        line_re = re.compile(r"^(\s*)([A-Za-z_]+)(\s*=\s*)(.*?)(\r?\n?)$")
        for i, line in enumerate(self.lines):
            m = line_re.match(line)
            if not m:
                continue
            indent, key, eq, val, eol = m.groups()
            if key.lower() not in _FM_FIELDS:
                continue
            v = val.strip()
            if not v or v.startswith("["):
                continue
            # 动态占位符整体跳过（不做局部替换，避免破坏 {} 结构）。
            if "{" in v and "placeholder" in v:
                continue
            if not _is_english(v) or not jar_scanner.is_translatable(v, profile):
                continue
            uid = "L%d" % i
            self.to_translate[uid] = v
            self._edits[i] = (indent, key, eq, v, eol)

    def render(self, translations) -> str:
        out = list(self.lines)
        for i, (indent, key, eq, _v, eol) in self._edits.items():
            zh = translations.get("L%d" % i)
            if not zh:
                continue
            out[i] = "%s%s%s%s%s" % (indent, key, eq, zh, eol)
        return "".join(out)


class FTBQuestTask(LooseTask):
    """FTB Quests .snbt 字段（单串/列表），保留颜色码。"""

    kind = "ftbquest"

    def __init__(self, file_path, root, profile):
        super().__init__(file_path, root, profile)
        with open(file_path, "r", encoding="utf-8", newline="") as f:
            self.raw = f.read()
        # 按全局顺序为每个可译字符串编号。
        self._order: list[str] = []
        seq = 0
        for fm in _FTB_FIELD.finditer(self.raw):
            if fm.group(2) is not None:
                # 单字符串：外层引号已被消费，body 即无引号内容。
                originals = [fm.group(2)]
            else:
                # 列表：组内仍保留各引号串。
                originals = [qm.group(1)
                             for qm in _QUOTED.finditer(fm.group(3) or "")]
            for original in originals:
                lead, core = _split_lead_codes(original)
                cleaned = _COLOR_CODE.sub("", core).strip()
                if cleaned and _is_english(cleaned) and jar_scanner.is_translatable(
                        cleaned, profile):
                    uid = "Q%d" % seq
                    self.to_translate[uid] = cleaned
                    self._order.append(uid)
                seq += 1

    def render(self, translations) -> str:
        counter = {"n": 0}

        def replace_field(fm):
            key = fm.group(1)
            is_list = fm.group(2) is None
            if not is_list:
                original = fm.group(2)
                uid = "Q%d" % counter["n"]
                counter["n"] += 1
                zh = translations.get(uid)
                if not zh:
                    return '%s: "%s"' % (key, original)
                lead, _core = _split_lead_codes(original)
                return '%s: "%s%s"' % (key, lead, zh)

            def replace_quoted(qm):
                uid = "Q%d" % counter["n"]
                counter["n"] += 1
                original = qm.group(1)
                zh = translations.get(uid)
                if not zh:
                    return '"%s"' % original
                lead, _core = _split_lead_codes(original)
                return '"%s%s"' % (lead, zh)

            inner = _QUOTED.sub(replace_quoted, fm.group(3) or "")
            return "%s: [%s]" % (key, inner)

        return _FTB_FIELD.sub(replace_field, self.raw)


class _JsonLooseTask(LooseTask):
    """JSON 类散文件公共基类：加载节点、按指针/键写回。"""

    kind = "json"

    def _load_node(self):
        with open(self.file_path, "r", encoding="utf-8-sig", newline="") as f:
            return json.load(f)

    def _dump(self, node) -> str:
        return json.dumps(node, ensure_ascii=False, indent=2)


class PatchouliLooseTask(_JsonLooseTask):
    """Patchouli / openloader en_us 页面，JSON Pointer 定位。"""

    kind = "patchouli"

    def __init__(self, file_path, root, profile):
        super().__init__(file_path, root, profile)
        self.node = self._load_node()
        for ptr, txt in book_manual.extract_segments(self.node):
            core = txt.strip()
            if core and _is_english(core) and jar_scanner.is_translatable(
                    core, profile):
                self.to_translate[ptr] = core

    def render(self, translations) -> str:
        applied = {k: v for k, v in translations.items()
                   if k in self.to_translate}
        new_node = book_manual.apply_translations(self.node, applied)
        return self._dump(new_node)


class KubeJSLangTask(_JsonLooseTask):
    """KubeJS 散 lang 扁平 key->value。"""

    kind = "kubejs"

    def __init__(self, file_path, root, profile):
        super().__init__(file_path, root, profile)
        self.node = self._load_node()
        if not isinstance(self.node, dict):
            return
        for k, v in self.node.items():
            if isinstance(v, str) and _is_english(v) and jar_scanner.is_translatable(
                    v.strip(), profile):
                self.to_translate[str(k)] = v

    def render(self, translations) -> str:
        for k in self.to_translate:
            zh = translations.get(k)
            if zh:
                self.node[k] = zh
        return self._dump(self.node)


def _walk_files(directory: str, exts: tuple):
    if not os.path.isdir(directory):
        return
    for dp, _, fs in os.walk(directory):
        for fn in fs:
            if fn.lower().endswith(exts):
                yield os.path.join(dp, fn)


def scan_instance(root: str, grade=None) -> list[LooseTask]:
    """扫描实例根目录下四类散文件，返回含可译英文的任务（空任务已剔除）。"""
    profile = jar_scanner.resolve_profile(grade)
    tasks: list[LooseTask] = []

    def collect(directory, exts, cls):
        for fp in _walk_files(directory, exts):
            try:
                t = cls(fp, root, profile)
            except Exception:  # noqa: BLE001 - 坏文件跳过
                continue
            if t.to_translate:
                tasks.append(t)

    collect(os.path.join(root, "config", "fancymenu"), (".txt",), FancyMenuTask)
    collect(os.path.join(root, "config", "ftbquests"), (".snbt",), FTBQuestTask)

    # Patchouli / openloader：仅 en_us 路径。
    for cand in ("patchouli_books", os.path.join("config", "openloader")):
        d = os.path.join(root, cand)
        if not os.path.isdir(d):
            continue
        for fp in _walk_files(d, (".json",)):
            norm = fp.replace("\\", "/")
            if "/en_us/" not in norm and "\\en_us\\" not in fp:
                continue
            try:
                t = PatchouliLooseTask(fp, root, profile)
            except Exception:  # noqa: BLE001
                continue
            if t.to_translate:
                tasks.append(t)

    # KubeJS：仅 lang 目录下 json。
    kj = os.path.join(root, "kubejs")
    if os.path.isdir(kj):
        for fp in _walk_files(kj, (".json",)):
            if "/lang/" in fp.replace("\\", "/").lower():
                try:
                    t = KubeJSLangTask(fp, root, profile)
                except Exception:  # noqa: BLE001
                    continue
                if t.to_translate:
                    tasks.append(t)

    return tasks
