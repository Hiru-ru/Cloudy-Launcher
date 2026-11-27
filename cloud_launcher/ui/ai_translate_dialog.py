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

"""AI 翻译进度弹窗（启动器内，毛玻璃风格）。

云端翻译没有“加载本地模型”阶段，右侧只列三步：扫描模组与资源包 → 调用大模型
翻译 → 生成汉化资源包。左侧统计总进度 %、翻译速度（条 / 秒）、剩余条目，底部
红色圆形按钮取消。视觉与 :class:`TaskProgressDialog` 一致，复用 Card 与实时
背景磨砂；模态 ``exec`` 运行，worker 线程经局部事件循环正常推进。
"""
import time

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from .. import constants as C
from .card_widget import Card
from .frosted_backdrop import capture_live_backdrop

STATE_DONE = "done"
STATE_RUNNING = "running"
STATE_PENDING = "pending"

_DIALOG_WIDTH = 448

# worker phase 文案关键词 -> 阶段索引。
PHASE_KEYWORDS = (("扫描", 0), ("翻译", 1), ("资源包", 2))
PHASE_LABELS = ("扫描模组与资源包", "调用大模型翻译", "生成汉化资源包")


class _CancelCircleButton(QPushButton):
    """红色圆形取消按钮（自绘，不走 QSS）。"""

    _DIAMETER = 46

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._hover = False
        self.setFixedSize(self._DIAMETER, self._DIAMETER)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_TranslucentBackground, True)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        radius = self._DIAMETER / 2.0 - 1.0
        body = QPainterPath()
        body.addEllipse(cx - radius, cy - radius, radius * 2.0, radius * 2.0)
        alpha = 230 if self._hover else 205
        painter.fillPath(body, QColor(214, 84, 74, alpha))
        ring = QPen(QColor(255, 255, 255, 90))
        ring.setWidthF(1.0)
        painter.setPen(ring)
        painter.strokePath(body, ring)
        symbol = QPen(QColor(255, 255, 255))
        symbol.setWidthF(2.4)
        symbol.setCapStyle(Qt.RoundCap)
        painter.setPen(symbol)
        gap = 9.0
        painter.drawLine(cx - gap, cy - gap, cx + gap, cy + gap)
        painter.drawLine(cx + gap, cy - gap, cx - gap, cy + gap)
        painter.end()


class AiTranslateDialog(QDialog):
    """AI 翻译进度弹窗：接收已构造的 CloudAiWorker，内部接线并启动。"""

    def __init__(self, worker, parent=None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self._worker = worker
        self._ended = False

        # 翻译速度采样。
        self._last_done = 0
        self._last_time = time.monotonic()
        self._speed = 0.0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.card = Card("AI 翻译")
        self._live_ref = parent.window() if parent is not None else None
        if self._live_ref is not None:
            self.card.set_reference_window(self._live_ref)
        self._live_captured = False
        outer.addWidget(self.card)
        self.card.add_layout(self._build_body())
        self.card.add_layout(self._build_cancel_row())
        self.setFixedWidth(_DIALOG_WIDTH)

        self._wire_worker()

    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        if not self._live_captured and self._live_ref is not None:
            clear_pix, blur_pix = capture_live_backdrop(self._live_ref)
            self.card.set_live_backdrop(clear_pix, blur_pix, self._live_ref)
            self._live_captured = True
        self._center_over_reference()
        if not self._worker.isRunning():
            self._worker.start()
        super().showEvent(event)

    def _center_over_reference(self) -> None:
        if self._live_ref is None:
            return
        ref = self._live_ref
        origin = ref.mapToGlobal(QPoint(0, 0))
        geo = self.frameGeometry()
        w, h = geo.width(), geo.height()
        x = origin.x() + (ref.width() - w) // 2
        y = origin.y() + (ref.height() - h) // 2
        self.move(x, y)

    # ------------------------------------------------------------------
    def _build_body(self) -> QHBoxLayout:
        body = QHBoxLayout()
        body.setSpacing(18)
        body.addLayout(self._build_stats(), 0)
        body.addLayout(self._build_phase_list(), 1)
        return body

    def _build_stats(self) -> QVBoxLayout:
        stats = QVBoxLayout()
        stats.setSpacing(6)
        self._percent_value = self._add_stat(stats, "总进度", "0%")
        self._percent_value.setStyleSheet(
            "font-size:24px;font-weight:700;color:%s;" % C.COLOR_TEXT)
        self._speed_value = self._add_stat(stats, "翻译速度", "—")
        self._remain_value = self._add_stat(stats, "剩余条目", "0")
        stats.addStretch(1)
        return stats

    @staticmethod
    def _add_stat(layout, caption: str, value: str) -> QLabel:
        cap = QLabel(caption)
        cap.setProperty("hintLabel", True)
        layout.addWidget(cap)
        val = QLabel(value)
        val.setStyleSheet("font-size:15px;font-weight:600;color:%s;"
                          % C.COLOR_TEXT)
        layout.addWidget(val)
        return val

    def _build_phase_list(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(10)
        self._phase_icons: list[QLabel] = []
        for text in PHASE_LABELS:
            row = QHBoxLayout()
            row.setSpacing(8)
            icon = QLabel("○")
            icon.setFixedSize(18, 18)
            icon.setAlignment(Qt.AlignCenter)
            icon.setStyleSheet("font-size:13px;color:%s;" % C.COLOR_TEXT_LIGHT)
            self._phase_icons.append(icon)
            row.addWidget(icon, 0)
            label = QLabel(text)
            label.setStyleSheet("font-size:13px;color:%s;" % C.COLOR_TEXT)
            label.setWordWrap(True)
            row.addWidget(label, 1)
            column.addLayout(row)
        column.addStretch(1)
        return column

    def _build_cancel_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self._cancel_button = _CancelCircleButton()
        self._cancel_button.clicked.connect(self._handle_cancel)
        row.addStretch(1)
        row.addWidget(self._cancel_button)
        row.addStretch(1)
        return row

    # ------------------------------------------------------------------
    def _set_phase_state(self, index: int, state: str) -> None:
        if index < 0 or index >= len(self._phase_icons):
            return
        icon = self._phase_icons[index]
        if state == STATE_DONE:
            icon.setText("✓")
            icon.setStyleSheet("font-size:13px;font-weight:700;color:%s;"
                               % C.COLOR_PRIMARY)
        elif state == STATE_RUNNING:
            icon.setText("●")
            icon.setStyleSheet("font-size:12px;color:%s;" % C.COLOR_PRIMARY)
        else:
            icon.setText("○")
            icon.setStyleSheet("font-size:13px;color:%s;" % C.COLOR_TEXT_LIGHT)

    def _mark_phase_running(self, index: int) -> None:
        for i in range(len(self._phase_icons)):
            if i < index:
                self._set_phase_state(i, STATE_DONE)
            elif i == index:
                self._set_phase_state(i, STATE_RUNNING)
            else:
                self._set_phase_state(i, STATE_PENDING)

    @staticmethod
    def _phase_index(text: str) -> int | None:
        for keyword, index in PHASE_KEYWORDS:
            if keyword in text:
                return index
        return None

    # ------------------------------------------------------------------
    def _wire_worker(self) -> None:
        self._worker.phase.connect(self._on_phase)
        self._worker.translate_progress.connect(self._on_translate)
        self._worker.finished_ok.connect(self._on_finished)
        self._worker.failed.connect(self._on_failed)

    def _on_phase(self, text: str) -> None:
        index = self._phase_index(text)
        if index is not None:
            self._mark_phase_running(index)

    def _on_translate(self, done: int, total: int, key: str) -> None:
        now = time.monotonic()
        dt = now - self._last_time
        if dt > 0.1:
            instant = max(0, done - self._last_done) / dt
            self._speed = ((0.7 * self._speed + 0.3 * instant)
                           if self._speed else instant)
            self._last_done = done
            self._last_time = now
            self._speed_value.setText("%.1f 条/秒" % self._speed)
        pct = (done * 100.0 / total) if total else 0.0
        self._percent_value.setText("%.2f%%" % pct)
        self._remain_value.setText(str(max(0, total - done)))

    def _on_finished(self, info: dict) -> None:
        self._ended = True
        if info.get("cancelled") or "zip_path" not in info:
            self.reject()
            QMessageBox.information(
                self, "AI 翻译", info.get("reason", "已结束。"))
            return
        for i in range(len(self._phase_icons)):
            self._set_phase_state(i, STATE_DONE)
        self._percent_value.setText("100.00%")
        self._remain_value.setText("0")
        self._cancel_button.setEnabled(False)
        out = ["翻译成功！", "", f"使用模型：{info.get('model')}"]
        if info.get("zip_path"):
            out += [
                f"涉及归档：{info.get('jars')} 个；命名空间：{info.get('namespaces')} 个；"
                f"手册页面：{info.get('book_pages', 0)} 个；"
                f"翻译条目：{info.get('translated')} 条。",
                "",
                f"资源包目录：{info.get('pack_dir')}",
                f"压缩包：{info.get('zip_path')}",
                "",
            ]
        if info.get("loose_files"):
            out += [
                f"散文件就地汉化：{info.get('loose_files')} 个文件、"
                f"{info.get('loose_segments')} 条文本（主菜单/任务书等）。",
                "原文件已备份到 cly_backup\\loose，可随时还原。",
                "",
            ]
        if info.get("zip_path"):
            out.append("请在游戏「资源包」中启用。")
        else:
            out.append("散文件已直接写回，重启游戏即可生效。")
        out += ["", C.TRANSLATION_DISCLAIMER]
        self.accept()
        QMessageBox.information(self, "AI 翻译", "\n".join(out))

    def _on_failed(self, message: str) -> None:
        self._ended = True
        self.reject()
        QMessageBox.warning(self, "AI 翻译", message)

    def _handle_cancel(self) -> None:
        self._cancel_button.setEnabled(False)
        self._worker.request_cancel()

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._ended and self._worker.isRunning():
            self._worker.request_cancel()
            self._worker.wait(5000)
        super().closeEvent(event)
