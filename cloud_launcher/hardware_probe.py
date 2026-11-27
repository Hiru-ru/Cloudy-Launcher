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

"""本机硬件探测：显卡独立显存与物理内存（纯标准库，无第三方依赖）。

供 AI 翻译自动分流使用：同时配置云端大模型与离线小云 AI 时，按显卡独立显存决定
走哪条后端。探测分两层，结果进程内缓存，任何失败都安全降级、绝不向上抛异常：

1. DXGI（``dxgi.dll``，ctypes）：枚举全部显卡适配器，直接读取
   ``DedicatedVideoMemory`` 独立显存，数值准确，能区分集显 / 独显 / 软件渲染器；
2. 注册表（``winreg``）：读取显卡类下的 ``HardwareInformation.qwMemorySize``
   （QWORD）或 ``MemorySize``（4 字节二进制），作为 DXGI 不可用时的兜底。
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import (POINTER, Structure, byref, c_long, c_size_t, c_ubyte, c_uint,
                    c_ulong, c_ulonglong, c_ushort, c_void_p, c_wchar, cast,
                    windll, wintypes)

_MB = 1048576
_DXGI_NOT_FOUND = 0x887A0002
_BASIC_RENDERER = "basic render"

# 进程内缓存：硬件不会在运行期间变化，只探测一次。
_cache_gpus: list[dict] | None = None
_cache_ram_mb: int | None = None


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
class _GUID(Structure):
    _fields_ = [("Data1", c_ulong), ("Data2", c_ushort), ("Data3", c_ushort),
                ("Data4", c_ubyte * 8)]


class _LUID(Structure):
    _fields_ = [("LowPart", c_ulong), ("HighPart", c_long)]


class _DXGI_ADAPTER_DESC(Structure):
    _fields_ = [
        ("Description", c_wchar * 128),
        ("VendorId", c_uint),
        ("DeviceId", c_uint),
        ("SubSysId", c_uint),
        ("Revision", c_uint),
        ("DedicatedVideoMemory", c_size_t),
        ("DedicatedSystemMemory", c_size_t),
        ("SharedSystemMemory", c_size_t),
        ("AdapterLuid", _LUID),
    ]


class _MEMORYSTATUSEX(Structure):
    _fields_ = [
        ("dwLength", c_ulong),
        ("dwMemoryLoad", c_ulong),
        ("ullTotalPhys", c_ulonglong),
        ("ullAvailPhys", c_ulonglong),
        ("ullTotalPageFile", c_ulonglong),
        ("ullAvailPageFile", c_ulonglong),
        ("ullTotalVirtual", c_ulonglong),
        ("ullAvailVirtual", c_ulonglong),
        ("ullAvailExtendedVirtual", c_ulonglong),
    ]


# ---------------------------------------------------------------------------
# DXGI
# ---------------------------------------------------------------------------
def _com_method(obj, index, restype, *argtypes):
    """按 vtable 序号取 COM 方法，返回绑定函数（首参 this 由调用方传入）。"""
    ptr_size = ctypes.sizeof(c_void_p)
    table = cast(obj, POINTER(c_void_p))[0]
    addr = cast(table + index * ptr_size, POINTER(c_void_p))[0]
    return ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)(addr)


def _gpus_dxgi() -> list[dict]:
    """经 DXGI 枚举显卡；返回名称、独立显存、共享显存、是否软件渲染。"""
    dxgi = windll.dxgi
    # IID_IDXGIFactory = 7b7166ec-21c7-44ae-b21a-c9ae321ae369
    iid = _GUID(0x7B7166EC, 0x21C7, 0x44AE,
                (c_ubyte * 8)(0xB2, 0x1A, 0xC9, 0xAE, 0x32, 0x1A, 0xE3, 0x69))
    factory = c_void_p()
    # CreateDXGIFactory 直接按 stdcall 调用；返回值用 c_long 承接，
    # 避免负 HRESULT 被 ctypes 自动当异常抛出。
    dxgi.CreateDXGIFactory.restype = c_long
    hr = dxgi.CreateDXGIFactory(byref(iid), byref(factory))
    if hr < 0 or not factory:
        return []

    enum_adapters = _com_method(factory, 7, c_long, c_uint, POINTER(c_void_p))
    release_factory = _com_method(factory, 2, c_ulong)
    out: list[dict] = []
    i = 0
    try:
        while True:
            adapter = c_void_p()
            hr = enum_adapters(factory, i, byref(adapter))
            if hr == _DXGI_NOT_FOUND:
                break
            if hr < 0 or not adapter:
                break
            get_desc = _com_method(adapter, 8, c_long,
                                   POINTER(_DXGI_ADAPTER_DESC))
            release_adapter = _com_method(adapter, 2, c_ulong)
            try:
                desc = _DXGI_ADAPTER_DESC()
                if get_desc(adapter, byref(desc)) >= 0:
                    name = str(desc.Description or "").strip()
                    dedicated = int(desc.DedicatedVideoMemory)
                    shared = int(desc.SharedSystemMemory)
                    out.append({
                        "name": name,
                        "dedicated_mb": round(dedicated / _MB),
                        "shared_mb": round(shared / _MB),
                        "is_software": _BASIC_RENDERER in name.lower(),
                    })
            finally:
                release_adapter(adapter)
            i += 1
    finally:
        release_factory(factory)
    return out


# ---------------------------------------------------------------------------
# 注册表兜底
# ---------------------------------------------------------------------------
def _gpus_registry() -> list[dict]:
    """读显卡类注册表项，兼容 qwMemorySize（QWORD）与 MemorySize（二进制）。"""
    import winreg

    class_root = (r"SYSTEM\CurrentControlSet\Control\Class"
                  r"\{4d36e968-e325-11ce-bfc1-08002be10318}")
    out: list[dict] = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, class_root)
    except OSError:
        return out
    try:
        sub_count = winreg.QueryInfoKey(root)[0]
        for i in range(sub_count):
            try:
                sub_name = winreg.EnumKey(root, i)
                if not sub_name.isdigit():
                    continue
                with winreg.OpenKey(root, sub_name) as key:
                    name = _read_reg_value(key, "DriverDesc", "")
                    if not name or "remote display" in str(name).lower():
                        continue
                    dedicated = _read_reg_qword(key)
                    out.append({
                        "name": str(name),
                        "dedicated_mb": round(dedicated / _MB),
                        "shared_mb": 0,
                        "is_software": _BASIC_RENDERER in str(name).lower(),
                    })
            except OSError:
                continue
    finally:
        winreg.CloseKey(root)
    return out


def _read_reg_value(key, name: str, default):
    try:
        value, _kind = winreg.QueryValueEx(key, name)
        return value
    except OSError:
        return default


def _read_reg_qword(key) -> int:
    """优先 qwMemorySize（QWORD）；缺失时退回 4 字节 MemorySize。"""
    try:
        value, kind = winreg.QueryValueEx(
            key, "HardwareInformation.qwMemorySize")
        if kind == winreg.REG_QWORD:
            return int(value)
    except OSError:
        pass
    try:
        raw, kind = winreg.QueryValueEx(key, "HardwareInformation.MemorySize")
        if kind == winreg.REG_BINARY and len(raw) == 4:
            return int.from_bytes(bytes(raw), "little")
        if kind == winreg.REG_DWORD:
            return int(raw)
    except OSError:
        pass
    return 0


# ---------------------------------------------------------------------------
# 物理内存
# ---------------------------------------------------------------------------
def _physical_memory_mb() -> int:
    """GlobalMemoryStatusEx 取物理内存总量；失败返回 0。"""
    try:
        stat = _MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
        if windll.kernel32.GlobalMemoryStatusEx(byref(stat)):
            return round(stat.ullTotalPhys / _MB)
    except (OSError, AttributeError):
        pass
    return 0


# ---------------------------------------------------------------------------
# 对外接口
# ---------------------------------------------------------------------------
def detect_gpus() -> list[dict]:
    """返回显卡列表（每项含名称 / 独立显存 MB / 共享显存 / 软件渲染标记），已缓存。"""
    global _cache_gpus
    if _cache_gpus is not None:
        return _cache_gpus
    gpus: list[dict] = []
    if sys.platform == "win32":
        try:
            gpus = _gpus_dxgi()
        except (OSError, ValueError, AttributeError):
            gpus = []
        if not gpus:
            try:
                gpus = _gpus_registry()
            except OSError:
                gpus = []
    _cache_gpus = gpus
    return gpus


def best_dedicated_mb() -> int:
    """取非软件渲染显卡中的最大独立显存（MB）；无显卡信息返回 0。"""
    values = [g.get("dedicated_mb", 0) for g in detect_gpus()
              if not g.get("is_software")]
    return max(values) if values else 0


def physical_memory_mb() -> int:
    """物理内存总量（MB），已缓存。"""
    global _cache_ram_mb
    if _cache_ram_mb is None:
        _cache_ram_mb = _physical_memory_mb() if sys.platform == "win32" else 0
    return _cache_ram_mb


def format_mb(mb: int) -> str:
    """把 MB 数值格式化为面向用户的「x GB / x MB」文案。"""
    mb = int(mb or 0)
    if mb >= 1024:
        gb = mb / 1024.0
        return f"{gb:.1f} GB" if gb < 10 else f"{round(gb)} GB"
    return f"{mb} MB"
