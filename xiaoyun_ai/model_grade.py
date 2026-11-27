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

"""本地模型分级：读取 GGUF 通用元数据自动判定一 / 二 / 三级与推荐配置。

分级不写死文件名，也不依赖某个量化标签：直接解析 GGUF 文件头里的通用元数据
（``general.size_label`` 标着 1.5B / 3B / 8B 等参数规模，``general.architecture``
标着架构，``general.name`` 标着模型名），按参数规模所在区间映射等级。这样同一份
代码配合不同的内置模型即可构建出不同等级的安装包，新增模型也无需改判定逻辑。

等级（数字越小、模型越大、译文越准）：
- 一级：参数 >= 60 亿（如 7B / 8B），纯 CPU 推理建议 16GB 内存；
- 二级：参数 25 亿至 60 亿（如 3B），建议约 3GB 内存；
- 三级：参数 < 25 亿（如 1.5B），建议约 2GB 内存。
"""
from __future__ import annotations

import os
import re
import struct

# GGUF 值类型枚举（与 GGUF 规范一致）。
_UINT8, _INT8, _UINT16, _INT16 = 0, 1, 2, 3
_UINT32, _INT32, _FLOAT32, _BOOL = 4, 5, 6, 7
_STRING, _ARRAY = 8, 9
_UINT64, _INT64, _FLOAT64 = 10, 11, 12

# 各标量类型的字节宽度。
_SCALAR_FMT = {
    _UINT8: "<B", _INT8: "<b", _UINT16: "<H", _INT16: "<h",
    _UINT32: "<I", _INT32: "<i", _FLOAT32: "<f", _BOOL: "<B",
    _UINT64: "<Q", _INT64: "<q", _FLOAT64: "<d",
}

# 等级标识。
GRADE_1 = "一级"
GRADE_2 = "二级"
GRADE_3 = "三级"

# 等级分界（单位：十亿参数）。
_GRADE2_MIN = 2.5   # 二级下限：达到 25 亿即不算三级
_GRADE1_MIN = 6.0   # 一级下限：达到 60 亿（7B/8B）为一级

# 各等级推荐的系统内存（GB，纯 CPU 推理，含运行时与上下文余量）。
_GRADE_RAM_GB = {
    GRADE_1: 16,
    GRADE_2: 3,
    GRADE_3: 2,
}

# 从 size_label / 名称中提取参数规模（十亿），如 "1.5B"、"Q4_K_M 8B"。
_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[Bb]\b")

# 解析到这些大数组键即停止：它们位于 general.* 之后，且体积巨大无需读取。
_STOP_KEYS = ("tokenizer.ggml.tokens", "tokenizer.gguf.tokens")


class GgufError(RuntimeError):
    """GGUF 文件无法识别或元数据损坏。"""


def _read_exact(handle, size: int) -> bytes:
    data = handle.read(size)
    if len(data) != size:
        raise GgufError("文件被截断，元数据不完整。")
    return data


def _read_string(handle) -> str:
    (length,) = struct.unpack("<Q", _read_exact(handle, 8))
    return _read_exact(handle, length).decode("utf-8", "replace")


def _skip_value(handle, value_type: int) -> None:
    """跳过任意类型的值（含数组），不把内容读入内存。"""
    if value_type == _STRING:
        (length,) = struct.unpack("<Q", _read_exact(handle, 8))
        handle.seek(length, os.SEEK_CUR)
    elif value_type == _ARRAY:
        (elem_type,) = struct.unpack("<I", _read_exact(handle, 4))
        (count,) = struct.unpack("<Q", _read_exact(handle, 8))
        for _ in range(count):
            _skip_value(handle, elem_type)
    elif value_type in _SCALAR_FMT:
        handle.seek(struct.calcsize(_SCALAR_FMT[value_type]), os.SEEK_CUR)
    else:
        raise GgufError("未知 GGUF 值类型：%r" % value_type)


def _read_scalar(handle, value_type: int):
    if value_type == _STRING:
        return _read_string(handle)
    if value_type in _SCALAR_FMT:
        fmt = _SCALAR_FMT[value_type]
        return struct.unpack(fmt, _read_exact(handle, struct.calcsize(fmt)))[0]
    # 数组等非标量不在此读取，安全跳过。
    _skip_value(handle, value_type)
    return None


def read_gguf_metadata(path: str) -> dict:
    """解析 GGUF 文件头，返回通用元数据字典（仅保留标量 / 字符串键）。

    只读取文件开头的元数据区，不加载权重；遇到 tokenizer 大数组即停止，内存占用
    恒定。任何损坏都抛 :class:`GgufError`，调用方据此安全降级。
    """
    if not os.path.isfile(path):
        raise GgufError("模型文件不存在。")
    out: dict = {}
    with open(path, "rb") as handle:
        magic = _read_exact(handle, 4)
        if magic != b"GGUF":
            raise GgufError("不是有效的 GGUF 文件（magic 不匹配）。")
        _read_exact(handle, 4)  # 版本号
        _read_exact(handle, 8)  # 张量数
        (kv_count,) = struct.unpack("<Q", _read_exact(handle, 8))
        for _ in range(kv_count):
            key = _read_string(handle)
            (value_type,) = struct.unpack("<I", _read_exact(handle, 4))
            if key in _STOP_KEYS:
                break
            value = _read_scalar(handle, value_type)
            if value is not None:
                out[key] = value
    return out


def parse_billions(meta: dict) -> float:
    """从元数据中解析参数规模（十亿）。

    优先用显式的 ``general.size_label``（如 1.5B）；缺失时回退到模型名里的数字。
    都无法识别则返回 0.0，由调用方按未知规模安全处理。
    """
    for key in ("general.size_label", "general.name", "general.basename"):
        text = str(meta.get(key, ""))
        match = _SIZE_RE.search(text)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                continue
    return 0.0


def grade_for_billions(billions: float) -> str:
    """按参数规模返回等级（通用区间判定，不写死具体模型）。"""
    billions = float(billions or 0.0)
    if billions >= _GRADE1_MIN:
        return GRADE_1
    if billions >= _GRADE2_MIN:
        return GRADE_2
    return GRADE_3


def recommended_ram_gb(grade: str) -> int:
    """返回该等级推荐的系统内存（GB）。"""
    return int(_GRADE_RAM_GB.get(grade, _GRADE_RAM_GB[GRADE_3]))


def model_info(path: str) -> dict:
    """读取模型并汇总界面所需信息：等级 / 规模标签 / 架构 / 模型名 / 推荐内存。

    元数据读取失败时安全降级：等级回退三级、规模显示未知，绝不向上抛异常打断翻译。
    """
    try:
        meta = read_gguf_metadata(path)
        billions = parse_billions(meta)
        grade = grade_for_billions(billions)
        size_label = str(meta.get("general.size_label", "")).strip()
        if not size_label:
            size_label = ("%gB" % billions) if billions else "未知规模"
        return {
            "grade": grade,
            "billions": billions,
            "size_label": size_label,
            "architecture": str(meta.get("general.architecture", "")).strip(),
            "name": str(meta.get("general.name", "")).strip(),
            "ram_gb": recommended_ram_gb(grade),
        }
    except GgufError:
        return {
            "grade": GRADE_3,
            "billions": 0.0,
            "size_label": "未知规模",
            "architecture": "",
            "name": "",
            "ram_gb": recommended_ram_gb(GRADE_3),
        }


def info_from_footer(footer: dict) -> dict:
    """从尾部 payload 的 footer 构造界面 model_info（模型释放前即可用）。

    footer 已带等级与规模，推荐内存按等级映射；架构 / 模型名等释放后才需要的
    字段留空，不影响界面标题与配置门槛显示。
    """
    grade = footer.get("grade") or GRADE_3
    if grade not in (GRADE_1, GRADE_2, GRADE_3):
        grade = GRADE_3
    return {
        "grade": grade,
        "billions": 0.0,
        "size_label": footer.get("size_label") or "未知规模",
        "architecture": "",
        "name": "",
        "ram_gb": recommended_ram_gb(grade),
    }


def grade_title(info: dict) -> str:
    """界面主标题，如「一级模型 · 8B 参数」。"""
    return "%s模型 · %s 参数" % (info.get("grade", GRADE_3),
                                  info.get("size_label", "未知"))


def config_line(info: dict) -> str:
    """配置门槛文案，如「推荐配置：16GB 及以上内存」。"""
    return "推荐配置：%dGB 及以上内存" % int(info.get("ram_gb", 2))


# 本地模型不够准时的云端兜底提示（写入界面与说明）。
CLOUD_FALLBACK_HINT = (
    "本地模型若翻译不准确，可在云朵启动器使用云端 API 模型，译文更精准"
    "（需联网、按调用量计费）。"
)
