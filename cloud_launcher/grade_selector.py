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

"""本地模型等级选择与硬件门槛拦截（纯标准库，不写死路径）。

翻译前按本机物理内存判断所选等级能否跑动：达不到该等级推荐内存即返回拦截文案，
调用方据此弹窗并禁止启动，避免在内存不足的机器上强行加载大模型导致严重卡顿、
无响应。多个等级都已导入时，自动选择当前硬件能跑动的最高档，全程无需手动设置。
"""
from __future__ import annotations

from . import hardware_probe as hp
from .translation import tconstants as TC


def can_run_grade(grade: str, ram_mb: int | None = None) -> bool:
    """当前物理内存是否达到该等级的推荐门槛。"""
    if ram_mb is None:
        ram_mb = hp.physical_memory_mb()
    need_mb = int(TC.GRADE_RAM_GB.get(grade, 2)) * 1024
    return int(ram_mb or 0) >= need_mb


def grade_block_reason(grade: str, ram_mb: int | None = None) -> str:
    """硬件不足时返回面向用户的拦截文案；足够时返回空串。"""
    if ram_mb is None:
        ram_mb = hp.physical_memory_mb()
    if can_run_grade(grade, ram_mb):
        return ""
    return (
        "本机物理内存约 %s，未达到「%s · %s」所需的 %dGB 内存。强行翻译会导致"
        "严重卡顿甚至无响应，已阻止启动。请改用更低等级，或使用云端大模型。"
        % (hp.format_mb(ram_mb), grade,
           TC.GRADE_SIZE_LABEL.get(grade, ""),
           int(TC.GRADE_RAM_GB.get(grade, 2))))


def choose_grade(imported_grades, ram_mb: int | None = None) -> tuple:
    """在已导入且硬件可运行的等级中自动选最高档（一级最高）。

    返回 ``(等级, 文案)``：成功时文案为空；没有可运行等级时等级为 None，文案为
    拦截 / 未导入说明。
    """
    if ram_mb is None:
        ram_mb = hp.physical_memory_mb()
    present = [g for g in TC.GRADE_KEYS if g in imported_grades]
    usable = [g for g in present if can_run_grade(g, ram_mb)]
    if usable:
        return usable[0], ""
    if not present:
        return None, "尚未导入任何等级的小云 AI，请先在「设置 · AI」中导入。"
    return None, grade_block_reason(present[0], ram_mb)
