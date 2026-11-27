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

"""单文件 exe 尾部内置模型（payload）的定位与释放。

PyInstaller 的 CArchive 归档格式（TOC / Cookie）全部使用 32 位无符号字段，
单个条目与整个单文件 exe 都不能超过 4,294,967,295 字节（约 4GB），无法承载
一级 8B 的 Q4_K_M 模型（4.58GB）。为把完整模型仍打进单个 exe，本方案让大模型
**不进入 CArchive**，而是以自定义 payload 形式追加到 exe 末尾，配合 64 位
footer 定位；运行时再把模型流式释放到固定缓存目录，供推理引擎加载。

文件布局（单个 exe）::

    [PyInstaller CArchive：程序 + PySide + llama 引擎，约 85MB]
    [模型 payload：任意大小，64 位偏移]
    [footer：magic + 偏移 + 长度 + 等级 + 规模，固定 56 字节]

PyInstaller bootloader 通过从文件末尾向前搜索 cookie magic 定位自身归档，因此
尾部追加的 payload 不影响其启动（已用最小实验验证）。
"""
from __future__ import annotations

import os
import struct
import sys

# footer 定长字段：magic(8) + 模型偏移Q(8) + 模型长度Q(8) + 等级16 + 规模16。
MAGIC = b"XYAIPLD1"
FOOTER_FORMAT = ">8sQQ16s16s"
FOOTER_SIZE = struct.calcsize(FOOTER_FORMAT)

# 释放时的分块大小（1MB），内存占用恒定。
_CHUNK = 1024 * 1024


def _fixed_text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("utf-8", "replace").strip()


def _padded_text(text: str, width: int) -> bytes:
    raw = text.encode("utf-8")
    if len(raw) > width:
        raise ValueError("文本超过定长字段宽度：%r" % text)
    return raw + b"\0" * (width - len(raw))


def build_footer(model_offset: int, model_length: int,
                 grade: str, size_label: str) -> bytes:
    """打包 footer（供构建期追加工具调用）。"""
    return struct.pack(
        FOOTER_FORMAT, MAGIC, int(model_offset), int(model_length),
        _padded_text(grade, 16), _padded_text(size_label, 16))


def read_footer() -> dict | None:
    """读取自身 exe 尾部 footer；无 payload / 非 frozen / 损坏时返回 None。"""
    if not getattr(sys, "frozen", False):
        return None
    exe = sys.executable
    try:
        with open(exe, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            if file_size < FOOTER_SIZE:
                return None
            f.seek(file_size - FOOTER_SIZE, os.SEEK_SET)
            data = f.read(FOOTER_SIZE)
        magic, offset, length, grade_raw, size_raw = struct.unpack(
            FOOTER_FORMAT, data)
        if magic != MAGIC:
            return None
        # 一致性校验：payload 区间必须落在文件内、footer 之前。
        if offset < 0 or length <= 0 or offset + length > file_size - FOOTER_SIZE:
            return None
        return {
            "offset": offset,
            "length": length,
            "grade": _fixed_text(grade_raw),
            "size_label": _fixed_text(size_raw),
        }
    except OSError:
        return None


def has_payload() -> bool:
    """当前 exe 是否带有尾部内置模型。"""
    return read_footer() is not None


def _cache_root() -> str:
    """选择可写缓存根目录：D 盘优先（用户偏好），回退 LOCALAPPDATA / 临时目录。"""
    candidates: list[str] = []
    if os.path.isdir("D:\\"):
        candidates.append(r"D:\XiaoyunAI\cache")
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(os.path.join(local_app, "XiaoyunAI", "cache"))
    candidates.append(os.path.join(
        os.environ.get("TEMP", os.path.expanduser("~")),
        "XiaoyunAI", "cache"))
    for cand in candidates:
        try:
            os.makedirs(cand, exist_ok=True)
            probe = os.path.join(cand, ".write_probe")
            with open(probe, "wb") as f:
                f.write(b"x")
            os.remove(probe)
            return cand
        except OSError:
            continue
    # 理论上不会到达（最后一个候选为临时目录）。
    return candidates[-1]


def cached_model_path() -> str:
    """尾部模型释放后的缓存目标路径（不要求文件已存在）。"""
    info = read_footer()
    grade = info["grade"] if info else "未知等级"
    return os.path.join(_cache_root(), "models", grade, "model.gguf")


def ensure_model(progress=None, should_cancel=None) -> str:
    """把尾部模型流式释放到缓存，返回模型路径；无 payload 返回空串。

    已存在且长度一致的缓存直接复用，避免重复释放。``progress(done, total)``
    用于反馈释放进度，``should_cancel()`` 返回 True 时安全中止并返回空串。
    """
    info = read_footer()
    if info is None:
        return ""
    offset, length = info["offset"], info["length"]
    dst = cached_model_path()
    if os.path.isfile(dst) and os.path.getsize(dst) == length:
        return dst
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".part"
    done = 0
    with open(sys.executable, "rb") as src, open(tmp, "wb") as out:
        src.seek(offset, os.SEEK_SET)
        remaining = length
        while remaining > 0:
            if should_cancel is not None and should_cancel():
                out.close()
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return ""
            chunk = src.read(min(_CHUNK, remaining))
            if not chunk:
                raise OSError("尾部 payload 读取意外结束，安装包可能已损坏。")
            out.write(chunk)
            remaining -= len(chunk)
            done += len(chunk)
            if progress is not None:
                progress(done, length)
    os.replace(tmp, dst)
    return dst
