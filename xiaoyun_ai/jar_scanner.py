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

"""归档语言文件 / 手册扫描（纯标准库 zipfile/json，通用识别，不写死 mod 名）。

枚举 jar / zip，定位英文源语言文件与手册文本，按条目级对比，已有中文直接保留、
只收集缺失中文的英文条目。支持嵌套归档（Jar-in-Jar、zip 套 zip）递归，光影
``shaderpacks`` 一律跳过。

通用识别基于「语言代码目录 + 文件扩展名」，覆盖各种整合包可能出现的形态：

- 标准语言文件 ``assets/<ns>/lang/<code>.<ext>``：
  现代 JSON（``en_us.json``）、旧式 properties（``en_us.lang`` / 历史 ``en_US.lang``）；
- 手册 / 书籍语言目录 ``assets/<ns>/.../<en_code>/...``：
  静态页面 ``.json``，以及动态章节文本 ``.lang``（如匠魂 ``language.lang``）。
"""
from dataclasses import dataclass, field
import io
import json
import os
import re
import zipfile

import ai_constants as C
import book_manual
import lang_properties

# CJK 统一表意文字（常用汉字）：值里出现即视为真正的中文译文。
_CJK_CHAR = re.compile(r"[一-鿿]")


def is_pseudo_translation(zh_value, en_value) -> bool:
    """判断自带中文文件里的某个值是否为「伪中文」（值仍是英文、需重译）。

    返回 True 表示该值未真正翻译、应进入待译；False 表示可作为已有译文保留。
    通用、不写死字段名：值含 CJK 字符即视为已译；无中文但英文原文是自然语言
    （短语/句子）判定为伪中文；纯缩写/格式串/资源 id（如 TNT、II、%s、PVP）
    经自然语言判定排除后保留。
    """
    if isinstance(zh_value, str) and _CJK_CHAR.search(zh_value):
        return False
    return bool(book_manual.looks_like_natural_language(en_value))

# 归档扩展名：mod jar 与资源包 / 材质包 zip 同属 zip 格式，扫描逻辑一致。
ARCHIVE_EXTS = (".jar", ".zip")
# 官方命名空间：Minecraft 本体（minecraft）与 Realms 订阅服务（realms）都自带
# 完整、高质量的官方简体中文，其标准语言文件一律不纳入翻译，避免本地小模型机翻
# 覆盖官方译名（如 创造→创意、作弊→偷货）。
VANILLA_NAMESPACES = ("minecraft", "realms")
# 嵌套归档定位符分隔符，如 D:\outer.jar!META-INF/jarjar/inner.jar
NESTED_SEP = "!"
MAX_NEST_DEPTH = 8

# ---------------------------------------------------------------------------
# 分级扫描档位：按本地模型能力（或云端大模型）决定扫描范围与约束宽严。
# 数字越小、模型越大、抗噪越强：一级放开深扫，二 / 三级用约束词严格过滤并限量。
# ---------------------------------------------------------------------------
PROFILE_DEEP = "deep"          # 一级 / 云端：放开全盘，约束最宽，不限数量
PROFILE_BALANCED = "balanced"  # 二级：约束词过滤 + 数量上限
PROFILE_STRICT = "strict"      # 三级：最严约束词 + 数量上限
PROFILES = (PROFILE_DEEP, PROFILE_BALANCED, PROFILE_STRICT)

# 等级 -> 扫描档位。
_GRADE_PROFILE = {
    "一级": PROFILE_DEEP,
    "二级": PROFILE_BALANCED,
    "三级": PROFILE_STRICT,
}
# 二 / 三级单版本待翻译条目上限（本地 CPU 推理慢，防止低配机长时间高负载）。
MAX_PENDING = {
    PROFILE_BALANCED: 6000,
    PROFILE_STRICT: 3000,
}
# 各档位单条文本长度区间（字符，去首尾空白后）。
_LEN_RANGE = {
    PROFILE_DEEP: (1, 200),
    PROFILE_BALANCED: (2, 60),
    PROFILE_STRICT: (2, 40),
}

# 源（英文）语言代码 -> 目标（中文）语言代码；保持各自大小写风格。
EN_LANG_CODES = ("en_us", "en_US")
ZH_LANG_CODES = ("zh_cn", "zh_CN")
EN_TO_ZH = {"en_us": "zh_cn", "en_US": "zh_CN"}
# 可解析的语言文件扩展名。
LANG_FILE_EXTS = (".json", ".lang")

# 约束词判定用正则（纯标准库 re）。
_URL_RE = re.compile(r"^(https?|ftp)://|^www\.", re.IGNORECASE)
_PATH_RE = re.compile(r"[\\/]")
_DOTTED_NAME_RE = re.compile(r"^[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)+$")
_BRACE_PLACEHOLDER = re.compile(r"\{(\d+|[A-Za-z_]\w*)?\}")
_PRINTF_PLACEHOLDER = re.compile(r"%%|%(\d+\$)?[-+ #0]*\d*(\.\d+)?[A-Za-z]")
_HAS_LETTER = re.compile(r"[A-Za-z]")
_IDENTIFIER = re.compile(r"^[a-z0-9_.\-]+$")
_ALL_CAPS = re.compile(r"^[A-Z][A-Z0-9]*$")
_RESOURCE_LOCATION = re.compile(r"^[a-z0-9_.\-]+:[a-z0-9_./\-]+$")


def resolve_profile(grade) -> str:
    """把等级（一级 / 二级 / 三级）映射为扫描档位；直接传档位则原样返回。

    未知 / None 回退深扫档，保持历史全量行为，保证云端与旧调用方不受影响。
    """
    if grade in PROFILES:
        return grade
    return _GRADE_PROFILE.get(grade, PROFILE_DEEP)


def _strip_placeholders(text: str) -> str:
    """抹掉 printf 与大括号占位符，便于判断剩余部分是否还有实质文本。"""
    out = _PRINTF_PLACEHOLDER.sub(" ", text)
    return _BRACE_PLACEHOLDER.sub(" ", out)


def _is_baseline_noise(t: str) -> bool:
    """基础噪声：所有档位都排除的明显非 UI 文本。"""
    if not _HAS_LETTER.search(t):
        return True
    if _URL_RE.search(t):
        return True
    if _RESOURCE_LOCATION.match(t):
        return True
    # 去掉占位符后无实质字母（纯 %s、{0}、%d%%），不送翻译以免占位符被改写。
    if not _HAS_LETTER.search(_strip_placeholders(t)):
        return True
    # 无空格的路径 / 点分类名（类名、包名）不是显示文本。
    if " " not in t:
        if _PATH_RE.search(t) or _DOTTED_NAME_RE.match(t):
            return True
    return False


def is_translatable(text, profile: str = PROFILE_DEEP) -> bool:
    """约束词判定：一条英文文本在当前档位下是否应送入翻译。

    通用先过基础噪声（URL / 路径 / 类名 / 资源定位符 / 纯占位符 / 无字母），
    再按档位收紧——三级只处理含空格的自然短语且长度受限，避免小模型在孤立单词上
    发散；二级放宽到合格单词；一级 / 云端只要通过基础噪声即可，放开深扫。
    """
    if not isinstance(text, str):
        return False
    t = text.strip()
    if not t or _is_baseline_noise(t):
        return False
    lo, hi = _LEN_RANGE[profile]
    if not (lo <= len(t) <= hi):
        return False
    if profile == PROFILE_STRICT:
        # 三级：只处理含空格的短语 / 句子，孤立单词不碰。
        return " " in t
    if profile == PROFILE_BALANCED:
        if " " in t:
            return True
        # 合格单词：排除全大写缩写（TNT）与无空格标识符（snake_case）。
        if _ALL_CAPS.match(t) or _IDENTIFIER.match(t):
            return False
        return len(t) >= 3
    return True  # 深扫档：通过基础噪声即保留。


def _filter_pending(mapping: dict, profile: str) -> dict:
    """按档位过滤待翻译字典（键 -> 英文原文）。"""
    return {k: en for k, en in mapping.items()
            if is_translatable(en, profile)}


def _natural_score(text: str) -> int:
    """自然语言置信度分：数量超限时据此优先保留更像 UI 文本的条目。"""
    t = text.strip()
    words = t.split()
    score = 0
    if len(words) >= 2:
        score += 10            # 短语 / 句子优先于孤立单词
    if 1 <= len(words) <= 6:
        score += 2             # UI 文本通常较短
    if t[:1].isupper():
        score += 1
    if any(ch.islower() for ch in t):
        score += 1
    return score


def apply_cap(tasks: list, profile: str) -> None:
    """二 / 三级数量约束：超限时按自然语言置信度保留前 N 条，就地修改各任务。"""
    cap = MAX_PENDING.get(profile)
    if not cap:
        return
    total = sum(len(t.to_translate) for t in tasks)
    if total <= cap:
        return
    # 用任务在列表中的下标（int）而非任务对象做集合元素：这些 Task 是 eq=True、
    # frozen=False 的 dataclass，只生成 __eq__ 不生成 __hash__，对象本身不可哈希，
    # 直接把 (任务, key) 放进 set 会抛 TypeError: unhashable type。
    entries = [(idx, k, _natural_score(en)) for idx, t in enumerate(tasks)
               for k, en in t.to_translate.items()]
    entries.sort(key=lambda x: x[2], reverse=True)
    keep = {(idx, k) for idx, k, _s in entries[:cap]}
    for idx, t in enumerate(tasks):
        t.to_translate = {k: en for k, en in t.to_translate.items()
                          if (idx, k) in keep}



@dataclass
class LangTask:
    """单个 jar 内某个 namespace 的标准语言文件翻译任务（lang 目录）。"""
    jar_path: str
    namespace: str
    en_member: str
    zh_member: str
    # 待翻译：本地化 key -> 英文原文（仅中文缺失条目）
    to_translate: dict = field(default_factory=dict)
    # 已有中文：本地化 key -> 中文（保留并并入最终文件）
    existing_zh: dict = field(default_factory=dict)
    # 目标文件扩展名（.json 现代 / .lang 旧式 properties）
    file_ext: str = ".json"

    @property
    def total_count(self) -> int:
        return len(self.to_translate) + len(self.existing_zh)


@dataclass
class BookTask:
    """单个 jar 内某个手册静态页面（book/.../en_us/...json）的翻译任务。"""
    jar_path: str
    en_member: str
    zh_member: str
    # 待翻译：JSON Pointer -> 英文原文
    to_translate: dict = field(default_factory=dict)
    # 已有中文：JSON Pointer -> 中文（zh_cn 已存在时保留）
    existing_zh: dict = field(default_factory=dict)

    @property
    def total_count(self) -> int:
        return len(self.to_translate) + len(self.existing_zh)


@dataclass
class BookLangTask:
    """单个 jar 内手册语言目录下的旧式 ``.lang``（如 language.lang）翻译任务。"""
    jar_path: str
    en_member: str
    zh_member: str
    # 待翻译：properties key -> 英文原文
    to_translate: dict = field(default_factory=dict)
    # 已有中文：properties key -> 中文
    existing_zh: dict = field(default_factory=dict)

    @property
    def total_count(self) -> int:
        return len(self.to_translate) + len(self.existing_zh)


def _norm(name: str) -> str:
    return name.replace("\\", "/")


def _is_shader_path(name: str) -> bool:
    """路径中含 shaderpacks 目录段即视为光影（不翻译）。"""
    return "shaderpacks" in _norm(name).split("/")


def _is_standard_lang_member(name: str):
    """判断是否为 ``lang`` 目录下的标准语言文件；返回 (ns, code, ext) 或 None。"""
    parts = _norm(name).split("/")
    if len(parts) < 4 or parts[0] != "assets" or parts[-2] != "lang":
        return None
    fname = parts[-1]
    if "." not in fname:
        return None
    stem, ext = fname.rsplit(".", 1)
    ext = "." + ext.lower()
    if ext not in LANG_FILE_EXTS or stem not in (EN_LANG_CODES + ZH_LANG_CODES):
        return None
    return parts[1], stem, ext


def _find_en_dir_index(parts: list) -> int:
    """返回路径中第一个英文语言代码目录段的索引，没有则 -1。"""
    for i, p in enumerate(parts):
        if p in EN_LANG_CODES:
            return i
    return -1


def _classify_book_member(name: str):
    """手册语言目录下的文件；返回 (ns, en_code, ext, zh_member) 或 None。"""
    parts = _norm(name).split("/")
    if len(parts) < 4 or parts[0] != "assets":
        return None
    idx = _find_en_dir_index(parts)
    if idx < 0:
        return None
    ext = "." + parts[-1].lower().rsplit(".", 1)[-1] if "." in parts[-1] else ""
    if ext not in LANG_FILE_EXTS:
        return None
    zh_parts = list(parts)
    zh_parts[idx] = EN_TO_ZH[parts[idx]]
    return parts[1], parts[idx], ext, "/".join(zh_parts)


def _read_text_member(zf: zipfile.ZipFile, member: str):
    """读取归档内文本（UTF-8，兼容 BOM）；失败返回 None。

    成员级损坏（本地文件头与中央目录不一致抛 BadZipFile、压缩数据损坏抛
    zlib.error、编码异常等）只让该成员返回 None，由调用方跳过这一个文件，
    不允许单个坏成员冒泡中断整个 scan_dir（真机 #777）。
    """
    try:
        with zf.open(member) as f:
            return f.read().decode("utf-8-sig")
    except Exception:  # noqa: BLE001 - 成员级容错：坏成员跳过而非中断全量扫描
        return None


def _parse_lang_mapping(text: str, ext: str):
    """按扩展名把语言文件解析成 key->value dict；失败返回 None。"""
    if ext == ".json":
        try:
            data = json.loads(text)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None
    return lang_properties.extract_pairs(text)


def _read_lang_mapping(zf: zipfile.ZipFile, member: str, ext: str):
    text = _read_text_member(zf, member)
    if text is None:
        return None
    return _parse_lang_mapping(text, ext)


class _Archive:
    """按定位符打开归档，支持 ``!`` 嵌套；嵌套层用内存 BytesIO 承载。"""

    def __init__(self, locator: str):
        self.locator = locator
        self._stack: list = []
        # 创建即打开：让损坏文件 / 目录 / 缺失路径在 open_archive 调用处就抛
        # BadZipFile / OSError，由 _scan 的 try 统一捕获安全跳过；若拖到
        # __enter__ 才打开，异常会逃出 _scan 的处理、冒泡成“未预期错误”。
        parts = locator.split(NESTED_SEP)
        zf = zipfile.ZipFile(parts[0])
        self._stack.append(zf)
        for nested in parts[1:]:
            bio = io.BytesIO(zf.read(nested))
            self._stack.append(bio)
            zf = zipfile.ZipFile(bio)
            self._stack.append(zf)
        self._zf = zf

    def __enter__(self) -> zipfile.ZipFile:
        return self._zf

    def __exit__(self, *exc) -> bool:
        for handle in reversed(self._stack):
            try:
                handle.close()
            except Exception:  # noqa: BLE001
                pass
        return False


def open_archive(locator: str) -> _Archive:
    """打开定位符指向的归档（文件系统路径或含 ! 的嵌套定位符）。"""
    return _Archive(locator)


def scan_jar(jar_path: str, grade=None) -> list:
    """扫描单个归档（jar/zip），返回其中待翻译的 LangTask / BookTask / BookLangTask。"""
    return _scan(jar_path, 0, set(), resolve_profile(grade))


def _scan(locator: str, depth: int, seen: set,
          profile: str = PROFILE_DEEP) -> list:
    """递归扫描定位符指向的归档；seen 去重防环，depth 限制嵌套深度。"""
    if depth > MAX_NEST_DEPTH or locator in seen:
        return []
    seen.add(locator)
    tasks: list = []
    try:
        arch = open_archive(locator)
    except (zipfile.BadZipFile, OSError):
        return tasks
    # 标准语言文件：(ns, ext) -> 英文/中文成员
    std_en: dict[tuple, str] = {}
    std_zh: dict[tuple, str] = {}
    # 手册语言目录文件：(成员, 分类信息)
    book_en: list[tuple] = []
    nested: list[str] = []
    with arch as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = _norm(info.filename)
            # 光影：shaderpacks 下成员一律跳过，光影 zip 也不递归。
            if _is_shader_path(name):
                continue
            std = _is_standard_lang_member(name)
            if std is not None:
                ns, code, ext = std
                key = (ns, ext)
                if code in EN_LANG_CODES:
                    std_en.setdefault(key, name)
                else:
                    std_zh.setdefault(key, name)
                continue
            book = _classify_book_member(name)
            if book is not None:
                book_en.append((name, book))
                continue
            if name.lower().endswith(ARCHIVE_EXTS):
                nested.append(name)

        # --- 标准语言文件（JSON / 旧式 .lang） ---
        for (ns, ext), en_member in std_en.items():
            # 官方命名空间跳过：像 client.jar 这类只含 en_us、缺 zh_cn 的本体 jar，
            # 旧逻辑会把 minecraft / realms 语言文件判为待译、送小模型机翻，再写回
            # assets/<ns>/lang/zh_cn.json 覆盖官方中文。官方译名本就完整，这里直接
            # 不生成任务，让游戏使用官方中文。
            if ns in VANILLA_NAMESPACES:
                continue
            en = _read_lang_mapping(zf, en_member, ext)
            if not en:
                continue
            zh_member = std_zh.get((ns, ext), "")
            zh = _read_lang_mapping(zf, zh_member, ext) if zh_member else {}
            zh = zh or {}
            existing = {}
            missing = {}
            for k, en_val in en.items():
                if not isinstance(en_val, str) or not en_val.strip():
                    continue
                # 自带中文值且非伪中文才保留；缺 key 或值仍是英文（半成品
                # 中文文件）一律进入待译，通用判定不写死字段名。
                if k in zh and not is_pseudo_translation(zh[k], en_val):
                    existing[k] = zh[k]
                else:
                    missing[k] = en_val
            if not missing:
                # 英文条目全部已有真中文，整文件跳过。
                continue
            # 约束词过滤：按档位剔除占位符 / 标识符 / 路径等不该翻译的条目。
            missing = _filter_pending(missing, profile)
            if not missing:
                continue
            if zh_member:
                zh_target = zh_member
            else:
                en_code = en_member.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                zh_code = EN_TO_ZH[en_code]
                zh_target = en_member.rsplit("/", 1)[0] + "/" + zh_code + ext
            tasks.append(LangTask(
                jar_path=locator, namespace=ns,
                en_member=en_member, zh_member=zh_target,
                to_translate=missing, existing_zh=existing, file_ext=ext,
            ))

        # --- 手册 / 书籍：静态 JSON 页面 + 旧式 .lang ---
        for en_member, (ns, en_code, ext, zh_member) in book_en:
            if ext == ".json":
                en_node = _read_json_member(zf, en_member)
                if not en_node:
                    continue
                segments = book_manual.extract_segments(en_node)
                if not segments:
                    continue
                zh_node = _read_json_member(zf, zh_member)
                zh_segments = dict(book_manual.extract_segments(zh_node)) \
                    if zh_node else {}
                existing = {}
                missing = {}
                for ptr, en_txt in segments:
                    if ptr in zh_segments and not is_pseudo_translation(
                            zh_segments[ptr], en_txt):
                        existing[ptr] = zh_segments[ptr]
                    else:
                        missing[ptr] = en_txt
                if not missing and not existing:
                    continue
                missing = _filter_pending(missing, profile)
                if not missing and not existing:
                    continue
                tasks.append(BookTask(
                    jar_path=locator, en_member=en_member,
                    zh_member=zh_member, to_translate=missing,
                    existing_zh=existing,
                ))
            else:
                en_text = _read_text_member(zf, en_member)
                if en_text is None:
                    continue
                en_pairs = lang_properties.extract_pairs(en_text)
                if not en_pairs:
                    continue
                zh_text = _read_text_member(zf, zh_member)
                zh_pairs = lang_properties.extract_pairs(zh_text) \
                    if zh_text else {}
                existing = {}
                missing = {}
                for k, en_val in en_pairs.items():
                    if not isinstance(en_val, str) or not en_val.strip():
                        continue
                    if k in zh_pairs and not is_pseudo_translation(
                            zh_pairs[k], en_val):
                        existing[k] = zh_pairs[k]
                    else:
                        missing[k] = en_val
                if not missing and not existing:
                    continue
                missing = _filter_pending(missing, profile)
                if not missing and not existing:
                    continue
                tasks.append(BookLangTask(
                    jar_path=locator, en_member=en_member,
                    zh_member=zh_member, to_translate=missing,
                    existing_zh=existing,
                ))

    # 嵌套归档递归；open_archive 每次从最外层重开整条链，可在 with 外执行。
    for member in nested:
        tasks.extend(_scan(_join_locator(locator, member), depth + 1,
                           seen, profile))
    return tasks


def _join_locator(locator: str, member: str) -> str:
    return locator + NESTED_SEP + member


def _read_json_member(zf: zipfile.ZipFile, member: str) -> dict | None:
    """读取并解析归档内 JSON；失败返回 None。"""
    try:
        with zf.open(member) as f:
            data = json.loads(f.read().decode("utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (KeyError, ValueError, OSError):
        return None


def scan_dir(root: str, progress=None, should_cancel=None,
             exclude: set | None = None, grade=None) -> list:
    """递归扫描目录下所有 jar/zip；progress(done, total, path) 回调。

    目录树中的 shaderpacks 子树直接剪枝；exclude 内绝对路径（如工具自身生成
    的汉化包）不扫描。``grade``（一级 / 二级 / 三级，或直接传档位）决定约束词
    宽严与数量上限。返回 LangTask / BookTask / BookLangTask 混合列表。
    """
    profile = resolve_profile(grade)
    exclude = exclude or set()
    archives: list[str] = []
    for dirpath, dirs, files in os.walk(root):
        # 不进入光影目录。
        dirs[:] = [d for d in dirs if d.lower() != "shaderpacks"]
        for fn in files:
            if not fn.lower().endswith(ARCHIVE_EXTS):
                continue
            full = os.path.abspath(os.path.join(dirpath, fn))
            if full in exclude or _is_shader_path(full):
                continue
            # 必须确认是真实文件：特殊/虚拟文件系统（无盘、映射盘）可能把目录或
            # 异常条目混进文件列表，目录交给 ZipFile 会抛 FileNotFoundError 使整个
            # 翻译中断；非文件（含重解析点目录）在此直接跳过。
            if not os.path.isfile(full):
                continue
            archives.append(full)
    total = len(archives)
    result: list = []
    seen: set = set()
    for i, arc in enumerate(archives, 1):
        if should_cancel is not None and should_cancel():
            break
        result.extend(_scan(arc, 0, seen, profile))
        if progress is not None:
            progress(i, total, arc)
    # 二 / 三级数量约束：超限时按自然语言置信度截断。
    apply_cap(result, profile)
    return result


def count_pending(tasks: list) -> int:
    """统计待翻译条目总数（各类任务通用）。"""
    return sum(len(t.to_translate) for t in tasks)
