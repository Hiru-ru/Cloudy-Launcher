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

"""输入控件右键菜单中文化（应用级事件过滤器，不依赖外部 .qm 翻译文件）。

PySide6 自带的 qtbase_zh_CN.qm 默认不随 PyInstaller 收集、frozen 后定位麻烦，故
改为在 :class:`QApplication` 上安装本事件过滤器：拦截 QLineEdit / QTextEdit /
QPlainTextEdit（含可编辑 QComboBox 内嵌的 line edit）的右键菜单请求，调用控件
原生 ``createStandardContextMenu`` 拿到标准菜单，再把其中 action 的英文文本
（Undo/Redo/Cut/Copy/Paste/Delete/Select All）替换为中文后弹出。

只改文字、不重建菜单，各 action 的启用状态与原有功能完全保留；不认识的条目
（如拼写建议子菜单）原样保留，避免误伤。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QLineEdit, QMenu, QPlainTextEdit, QTextEdit

# 规范化（去 & 助记符、空白、转小写）后的英文关键词 -> 中文官方译名。
_ZH_BY_KEYWORD = (
    ("select all", "全选"),
    ("undo", "撤销"),
    ("redo", "重做"),
    ("cut", "剪切"),
    ("copy", "复制"),
    ("paste", "粘贴"),
    ("delete", "删除"),
)


def _translate_text(text: str) -> str | None:
    """按英文关键词匹配中文；无匹配返回 None（调用方保留原文）。"""
    key = str(text or "").replace("&", "").strip().lower()
    if not key:
        return None
    for keyword, zh in _ZH_BY_KEYWORD:
        if keyword in key:
            return zh
    return None


def _localize_actions(menu: QMenu) -> None:
    """递归把菜单（含子菜单）内可识别的 action 文本替换为中文。"""
    for action in menu.actions():
        if action.isSeparator():
            continue
        sub = action.menu()
        if sub is not None:
            _localize_actions(sub)
            continue
        zh = _translate_text(action.text())
        if zh:
            action.setText(zh)


def _menu_stylesheet() -> str:
    """独立弹出的右键菜单本地样式：圆角白玻璃，与整体苹果风统一。"""
    return """
    QMenu {
        background: rgba(255, 255, 255, 246);
        border: 1px solid rgba(255, 255, 255, 190);
        border-radius: 12px;
        padding: 6px;
    }
    QMenu::item {
        padding: 7px 20px 7px 16px;
        border-radius: 8px;
        color: #2b4759;
        font-size: 13px;
    }
    QMenu::item:selected {
        background: rgba(162, 207, 233, 120);
    }
    QMenu::separator {
        height: 1px;
        background: rgba(180, 205, 220, 120);
        margin: 5px 10px;
    }
    """


class InputContextMenuFilter(QObject):
    """应用级事件过滤器：拦截输入控件右键，翻译并弹出中文标准菜单。"""

    def eventFilter(self, obj, event):  # noqa: N802
        if event.type() == QEvent.ContextMenu and isinstance(
                obj, (QLineEdit, QTextEdit, QPlainTextEdit)):
            menu = self._build_standard_menu(obj)
            if menu is not None:
                _localize_actions(menu)
                menu.setStyleSheet(_menu_stylesheet())
                pos = event.globalPos()
                menu.exec(pos)
                menu.deleteLater()
                return True
        return super().eventFilter(obj, event)

    @staticmethod
    def _build_standard_menu(widget):
        """取控件原生标准上下文菜单；不同控件签名兼容处理。"""
        try:
            return widget.createStandardContextMenu()
        except TypeError:
            # QTextEdit 部分绑定要求传入位置参数。
            try:
                return widget.createStandardContextMenu(widget.cursor().pos())
            except Exception:  # noqa: BLE001（拿不到菜单则放行原生行为）
                return None
        except Exception:  # noqa: BLE001
            return None
