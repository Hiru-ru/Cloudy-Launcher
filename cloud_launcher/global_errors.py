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

"""全局未捕获异常收敛：写崩溃日志 + 跟随语种的提示对话框。

GUI 程序没有控制台，未捕获异常若直接走默认钩子，用户既看不到、也无法处理。这里把
异常写入 ``CLY/crash.log``，再弹跟随语种的对话框（中文模式不直接甩完整英文堆栈），
告知日志位置，由用户自行查看。键盘中断（Ctrl+C）仍按系统默认处理，不拦截。
"""
from __future__ import annotations

import os
import sys
import traceback
from datetime import datetime

from .i18n import t
from .resources import data_dir


def crash_log_path() -> str:
    """崩溃日志文件（CLY/crash.log）。"""
    return os.path.join(data_dir(), "crash.log")


def append_crash_log(exc_type, exc, tb) -> str:
    """把一次未捕获异常追加到崩溃日志，返回日志路径。"""
    path = crash_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        with open(path, "a", encoding="utf-8") as handle:
            handle.write("\n==== %s ====\n%s\n" % (
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"), text))
    except OSError:
        pass
    return path


def install_exception_hook(window_getter=None) -> None:
    """安装 sys.excepthook；window_getter 返回当前主窗口（用于定位父窗）。"""

    def hook(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        append_crash_log(exc_type, exc, tb)
        try:
            _show_dialog(window_getter)
        except Exception:  # noqa: BLE001（对话框本身失败时回退系统钩子，避免静默）
            sys.__excepthook__(exc_type, exc, tb)

    sys.excepthook = hook


def _show_dialog(window_getter) -> None:
    from PySide6.QtWidgets import QMessageBox

    parent = window_getter() if window_getter is not None else None
    box = QMessageBox(parent)
    box.setWindowTitle(t("global_error.title"))
    box.setText(t("global_error.message"))
    box.setInformativeText(
        t("global_error.log_path", path=crash_log_path()))
    box.setIcon(QMessageBox.Icon.Warning)

    close_btn = box.addButton(
        t("common.close"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(close_btn)
    box.exec()
