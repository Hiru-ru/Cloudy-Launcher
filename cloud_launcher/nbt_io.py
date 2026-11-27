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

"""最小 NBT 读写器（纯标准库，用于 ``servers.dat`` 等）。

支持 NBT 全部 13 种标签（含 1.21 可能出现的 long array），大端字节序，字符串
按 Java 版「长度前缀 + UTF-8」处理。提供高层 dict 风格的构建与读取，以及 gzip
文件的读写。仅实现本工程需要的子集，不追求与第三方 NBT 库完全等价。
"""
import gzip
import struct

TAG_END = 0
TAG_BYTE = 1
TAG_SHORT = 2
TAG_INT = 3
TAG_LONG = 4
TAG_FLOAT = 5
TAG_DOUBLE = 6
TAG_BYTE_ARRAY = 7
TAG_STRING = 8
TAG_LIST = 9
TAG_COMPOUND = 10
TAG_INT_ARRAY = 11
TAG_LONG_ARRAY = 12


class NbtTag:
    """NBT 标签基类：value 为对应 Python 数据。"""

    ID = -1

    def __init__(self, value):
        self.value = value

    def encode_payload(self, out: bytearray) -> None:
        raise NotImplementedError


class NbtByte(NbtTag):
    ID = TAG_BYTE

    def encode_payload(self, out: bytearray) -> None:
        out += struct.pack(">b", int(self.value))


class NbtShort(NbtTag):
    ID = TAG_SHORT

    def encode_payload(self, out: bytearray) -> None:
        out += struct.pack(">h", int(self.value))


class NbtInt(NbtTag):
    ID = TAG_INT

    def encode_payload(self, out: bytearray) -> None:
        out += struct.pack(">i", int(self.value))


class NbtLong(NbtTag):
    ID = TAG_LONG

    def encode_payload(self, out: bytearray) -> None:
        out += struct.pack(">q", int(self.value))


class NbtFloat(NbtTag):
    ID = TAG_FLOAT

    def encode_payload(self, out: bytearray) -> None:
        out += struct.pack(">f", float(self.value))


class NbtDouble(NbtTag):
    ID = TAG_DOUBLE

    def encode_payload(self, out: bytearray) -> None:
        out += struct.pack(">d", float(self.value))


class NbtByteArray(NbtTag):
    ID = TAG_BYTE_ARRAY

    def encode_payload(self, out: bytearray) -> None:
        data = bytes(self.value)
        out += struct.pack(">i", len(data))
        out += data


class NbtString(NbtTag):
    ID = TAG_STRING

    def encode_payload(self, out: bytearray) -> None:
        data = str(self.value).encode("utf-8")
        out += struct.pack(">H", len(data))
        out += data


class NbtList(NbtTag):
    ID = TAG_LIST

    def __init__(self, tags=None, child_type: int = -1):
        super().__init__(list(tags or []))
        self.child_type = child_type

    def encode_payload(self, out: bytearray) -> None:
        child_type = self.child_type
        if self.value:
            child_type = self.value[0].ID
        out += struct.pack(">b", child_type if self.value else TAG_END)
        out += struct.pack(">i", len(self.value))
        for tag in self.value:
            tag.encode_payload(out)


class NbtCompound(NbtTag):
    ID = TAG_COMPOUND

    def __init__(self, mapping: dict | None = None):
        super().__init__(dict(mapping or {}))

    def put(self, name: str, tag: NbtTag) -> "NbtCompound":
        self.value[name] = tag
        return self

    def encode_payload(self, out: bytearray) -> None:
        for name, tag in self.value.items():
            out += struct.pack(">b", tag.ID)
            out += struct.pack(">H", len(name.encode("utf-8")))
            out += name.encode("utf-8")
            tag.encode_payload(out)
        out += struct.pack(">b", TAG_END)


class NbtIntArray(NbtTag):
    ID = TAG_INT_ARRAY

    def encode_payload(self, out: bytearray) -> None:
        nums = list(self.value)
        out += struct.pack(">i", len(nums))
        out += b"".join(struct.pack(">i", int(n)) for n in nums)


class NbtLongArray(NbtTag):
    ID = TAG_LONG_ARRAY

    def encode_payload(self, out: bytearray) -> None:
        nums = list(self.value)
        out += struct.pack(">i", len(nums))
        out += b"".join(struct.pack(">q", int(n)) for n in nums)


# ---------------------------------------------------------------------------
# 编码入口
# ---------------------------------------------------------------------------
def encode_root(root: NbtCompound) -> bytes:
    """编码一个根 Compound（带 type 头与空名），返回未压缩字节。"""
    out = bytearray()
    out += struct.pack(">b", TAG_COMPOUND)
    out += struct.pack(">H", 0)
    root.encode_payload(out)
    return bytes(out)


def write_gzip(path: str, root: NbtCompound) -> None:
    """把根 Compound 以 gzip 写入文件。"""
    with gzip.open(path, "wb") as handle:
        handle.write(encode_root(root))


# ---------------------------------------------------------------------------
# 解码
# ---------------------------------------------------------------------------
class _Reader:
    def __init__(self, data: bytes):
        self.data = data
        self.index = 0

    def read(self, count: int) -> bytes:
        chunk = self.data[self.index:self.index + count]
        if len(chunk) != count:
            raise ValueError("NBT 数据意外结束。")
        self.index += count
        return chunk

    def u8(self) -> int:
        return struct.unpack(">b", self.read(1))[0]

    def u16(self) -> int:
        return struct.unpack(">H", self.read(2))[0]

    def i16(self) -> int:
        return struct.unpack(">h", self.read(2))[0]

    def i32(self) -> int:
        return struct.unpack(">i", self.read(4))[0]

    def i64(self) -> int:
        return struct.unpack(">q", self.read(8))[0]

    def f32(self) -> float:
        return struct.unpack(">f", self.read(4))[0]

    def f64(self) -> float:
        return struct.unpack(">d", self.read(8))[0]

    def named(self) -> tuple[str, NbtTag]:
        tag_type = self.u8()
        name_len = self.u16()
        name = self.read(name_len).decode("utf-8")
        return name, self.payload(tag_type)

    def payload(self, tag_type: int) -> NbtTag:
        if tag_type == TAG_BYTE:
            return NbtByte(struct.unpack(">b", self.read(1))[0])
        if tag_type == TAG_SHORT:
            return NbtShort(self.i16())
        if tag_type == TAG_INT:
            return NbtInt(self.i32())
        if tag_type == TAG_LONG:
            return NbtLong(self.i64())
        if tag_type == TAG_FLOAT:
            return NbtFloat(self.f32())
        if tag_type == TAG_DOUBLE:
            return NbtDouble(self.f64())
        if tag_type == TAG_BYTE_ARRAY:
            length = self.i32()
            return NbtByteArray(self.read(length))
        if tag_type == TAG_STRING:
            length = self.u16()
            return NbtString(self.read(length).decode("utf-8"))
        if tag_type == TAG_LIST:
            child_type = self.u8()
            length = self.i32()
            items = [self.payload(child_type) for _ in range(max(0, length))]
            return NbtList(items, child_type=child_type)
        if tag_type == TAG_COMPOUND:
            compound = NbtCompound()
            while True:
                child_type = self.u8()
                if child_type == TAG_END:
                    break
                name_len = self.u16()
                name = self.read(name_len).decode("utf-8")
                compound.put(name, self.payload(child_type))
            return compound
        if tag_type == TAG_INT_ARRAY:
            length = self.i32()
            return NbtIntArray([self.i32() for _ in range(length)])
        if tag_type == TAG_LONG_ARRAY:
            length = self.i32()
            return NbtLongArray([self.i64() for _ in range(length)])
        raise ValueError("不支持的 NBT 标签类型：%d" % tag_type)


def read_bytes(data: bytes) -> NbtCompound:
    """从（可能 gzip 的）字节读取根 Compound。"""
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    reader = _Reader(data)
    if reader.u8() != TAG_COMPOUND:
        raise ValueError("NBT 根节点不是 Compound。")
    if reader.u16() != 0:
        raise ValueError("NBT 根节点名称应为空。")
    return reader.payload(TAG_COMPOUND)


def read_gzip(path: str) -> NbtCompound:
    """读取 gzip NBT 文件；文件缺失返回空 Compound。"""
    try:
        with open(path, "rb") as handle:
            return read_bytes(handle.read())
    except (OSError, ValueError):
        return NbtCompound()
