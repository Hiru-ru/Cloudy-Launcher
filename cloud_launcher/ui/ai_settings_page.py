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

"""设置页「AI」标签：大模型管理 + 小云 AI 程序导入 + 功能说明（面向普通用户，极简）。

不预置任何大模型：首次进入「当前大模型」显示「无」，用户点「添加供应商」自行添加。
添加弹窗默认只需选择供应商（内置 DeepSeek 等模板）并粘贴一个 API Key，接口地址与
模型自动处理；需要接入其他 OpenAI 兼容服务时，在同一弹窗选「其他兼容服务」才展开
高级字段。供应商列表每行只保留一个「选择」按钮用于切换当前大模型。API Key 仅保存在
本地配置文件，不写入源码、不打进 exe。
"""
import ctypes
import os
import time

from PySide6.QtCore import (
    QEvent,
    QObject,
    QPoint,
    QRectF,
    Qt,
    QThread,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QPainterPath, QPixmap, QRegion
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from .. import ai_controller as ac
from .. import constants as C
from .. import grade_selector as gsel
from .. import hardware_probe as hp
from ..i18n import t
from ..resources import resource_path
from ..translation import tconstants as TC
from ..translation.cloud_translator import fetch_remote_models
from ..translation.provider_store import ProviderError, ProviderStore
from .card_widget import Card
from .capsule_progress_bar import CapsuleProgressBar
from .frosted_backdrop import capture_live_backdrop
from .input_context_menu import _menu_stylesheet

_CUSTOM_CHOICE = "__custom__"

# ProviderError 错误码到 i18n key 的映射：逻辑层只抛码，界面在此翻译。
_PROVIDER_ERROR_KEYS = {
    "provider_not_found": "settings.ai_err_provider_not_found",
    "model_not_in_provider": "settings.ai_err_model_not_in_provider",
    "no_provider": "settings.ai_err_no_provider",
    "unsupported_provider": "settings.ai_err_unsupported_provider",
    "provider_exists": "settings.ai_err_provider_exists",
    "base_model_required": "settings.ai_err_base_model_required",
    "api_key_whitespace": "settings.ai_err_api_key_whitespace",
    "api_key_looks_like_path": "settings.ai_err_api_key_path",
    "api_key_illegal_char": "settings.ai_err_api_key_illegal",
}


def _provider_error_text(exc: Exception) -> str:
    """把供应商存储异常转成当前语种文案；未知异常回退到原始消息。"""
    if isinstance(exc, ProviderError):
        key = _PROVIDER_ERROR_KEYS.get(exc.code)
        if key:
            return t(key)
    return str(exc)


# ---------------------------------------------------------------------------
# 模型下拉：当前选中项右侧绘制对勾
# ---------------------------------------------------------------------------
class _CheckComboDelegate(QStyledItemDelegate):
    """在下拉列表当前选中项右侧绘制一个对勾，其余项正常绘制。"""

    def __init__(self, combo: QComboBox) -> None:
        super().__init__(combo)
        self._combo = combo

    def paint(self, painter, option, index) -> None:  # noqa: N802
        super().paint(painter, option, index)
        if index.data() == self._combo.currentData():
            painter.save()
            pen = painter.pen()
            pen.setColor(QColor(C.COLOR_PRIMARY))
            painter.setPen(pen)
            rect = option.rect.adjusted(0, 0, -12, 0)
            painter.drawText(rect, Qt.AlignRight | Qt.AlignVCenter, "✓")
            painter.restore()


# ---------------------------------------------------------------------------
# 异步拉取远端模型列表，避免刷新时卡住界面
# ---------------------------------------------------------------------------
class _ModelFetchWorker(QThread):
    succeeded = Signal(list)
    failed = Signal(str)

    def __init__(self, base_url: str, api_key: str, parent=None) -> None:
        super().__init__(parent)
        self._base_url = base_url
        self._api_key = api_key

    def run(self) -> None:  # noqa: N802
        try:
            ids = fetch_remote_models(self._base_url, self._api_key)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
            return
        self.succeeded.emit(ids)


class _GradeImportWorker(QThread):
    """后台分块导入某等级小云程序：进度、成功、失败分别回传主线程。"""

    # 用 object 传递 Python 任意精度 int：Signal(int) 是 32 位有符号整数，
    # 超过 2.14GB（如二级 2.18GB、一级 4.65GB）会被截断成负数，导致总大小显示负值、
    # 百分比恒为 0。object 通道完整保留字节数，不做 32 位截断。
    progress = Signal(object, object)
    succeeded = Signal(str)
    failed = Signal(str)

    def __init__(self, grade: str, src: str, parent=None) -> None:
        super().__init__(parent)
        self._grade = grade
        self._src = src

    def run(self) -> None:  # noqa: N802
        if self.isInterruptionRequested():
            return
        try:
            path = ac.import_grade_app(
                self._grade,
                self._src,
                should_cancel=self.isInterruptionRequested,
                on_progress=lambda done, total: self.progress.emit(done, total),
            )
        except ac.GradeImportCancelled:
            # 用户取消：临时文件已在业务层清理，静默退出，不弹失败提示。
            return
        except (OSError, ValueError) as exc:
            if not self.isInterruptionRequested():
                self.failed.emit(str(exc))
            return
        # 业务层在原子改名前已复查取消：能正常返回就说明未被取消、文件已确定
        # 落盘，这里必须稳定发出成功信号，避免再因中断标志丢弃结果而产生孤儿。
        self.succeeded.emit(path)


def _format_bytes(num: float) -> str:
    """把字节数格式化为 B / KB / MB / GB。"""
    num = float(num or 0.0)
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024.0 or unit == "GB":
            if unit == "B":
                return "%d %s" % (int(num), unit)
            return "%.2f %s" % (num, unit)
        num /= 1024.0
    return "%.2f GB" % num


def _format_speed(bps: float) -> str:
    """把字节/秒格式化为 B/s、KB/s 或 MB/s。"""
    bps = float(bps or 0.0)
    if bps >= 1024.0 * 1024.0:
        return "%.2f MB/s" % (bps / (1024.0 * 1024.0))
    if bps >= 1024.0:
        return "%.1f KB/s" % (bps / 1024.0)
    return "%d B/s" % int(bps)


class _ImportProgressDialog(QDialog):
    """窄小的导入进度框：磨砂卡片 + 胶囊条 + 字节/速度状态 + 取消，跟随三档外观。"""

    cancelRequested = Signal()
    _DIALOG_WIDTH = 320

    def __init__(self, grade: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setFixedWidth(self._DIALOG_WIDTH)

        self._grade = grade
        self._cancelled = False
        self._last_bytes = 0
        self._last_time = time.monotonic()
        self._speed = 0.0

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._ref = parent.window() if parent is not None else None
        self.card = Card(t("settings.ai_importing", grade=grade))
        if self._ref is not None:
            self.card.set_reference_window(self._ref)
        outer.addWidget(self.card)

        self._live_captured = False
        self.card.add_layout(self._build_body())
        self.card.add_layout(self._build_cancel_row())

    def _build_body(self) -> QVBoxLayout:
        box = QVBoxLayout()
        box.setSpacing(8)
        self._bar = CapsuleProgressBar()
        box.addWidget(self._bar)
        self._status = QLabel(t("settings.ai_preparing"))
        self._status.setStyleSheet(
            "font-size:12px;color:%s;background:transparent;"
            % C.COLOR_TEXT_LIGHT)
        box.addWidget(self._status)
        return box

    def _build_cancel_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        self._cancel = QPushButton(t("settings.ai_cancel_import"))
        self._cancel.setProperty("ghostAction", True)
        self._cancel.setCursor(Qt.PointingHandCursor)
        self._cancel.clicked.connect(self._handle_cancel)
        row.addStretch(1)
        row.addWidget(self._cancel)
        row.addStretch(1)
        return row

    def retranslate(self) -> None:
        """切换语种后重建卡片标题与取消按钮（状态文字会被进度更新覆盖）。"""
        self.card.set_title(t("settings.ai_importing", grade=self._grade))
        self._cancel.setText(t("settings.ai_cancel_import"))

    def showEvent(self, event) -> None:  # noqa: N802
        # 抓父窗口真实渲染，磨砂/通透/普通三档由 capture_live_backdrop 统一处理。
        if not self._live_captured and self._ref is not None:
            clear_pix, blur_pix = capture_live_backdrop(self._ref)
            self.card.set_live_backdrop(clear_pix, blur_pix, self._ref)
            self._live_captured = True
        self._center_over_reference()
        super().showEvent(event)

    def _center_over_reference(self) -> None:
        if self._ref is None:
            return
        origin = self._ref.mapToGlobal(QPoint(0, 0))
        geo = self.frameGeometry()
        x = origin.x() + (self._ref.width() - geo.width()) // 2
        y = origin.y() + (self._ref.height() - geo.height()) // 2
        self.move(x, y)

    def update_progress(self, done: int, total: int) -> None:
        """按字节更新胶囊条百分比与状态文字，并平滑估算瞬时速度。"""
        done = int(done or 0)
        total = int(total or 0)
        now = time.monotonic()
        dt = now - self._last_time
        if dt > 0.05:
            instant = max(0, done - self._last_bytes) / dt
            self._speed = (0.7 * self._speed + 0.3 * instant) if self._speed else instant
            self._last_bytes = done
            self._last_time = now
        percent = int(round(done / total * 100.0)) if total > 0 else 0
        self._bar.setValue(percent)
        self._status.setText(
            "%s / %s · %s"
            % (_format_bytes(done), _format_bytes(total),
               _format_speed(self._speed)))

    def is_cancelled(self) -> bool:
        return self._cancelled

    def _handle_cancel(self) -> None:
        if self._cancelled:
            return
        self._cancelled = True
        self.cancelRequested.emit()
        self.reject()


# ---------------------------------------------------------------------------
# 样式小工具
# ---------------------------------------------------------------------------
def _caption(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setStyleSheet("font-size:12px;color:%s;background:transparent;"
                      % C.COLOR_TEXT_LIGHT)
    return lab


def _combo_qss() -> str:
    """QComboBox 本地样式：玻璃输入框 + 白色圆角弹出列表。"""
    return f"""
    QComboBox {{
        background: {C.COLOR_FIELD_GLASS};
        border: 1px solid {C.COLOR_FIELD_BORDER};
        border-radius: 10px;
        padding: 6px 10px;
        min-height: 20px;
        font-size: 13px;
        color: {C.COLOR_TEXT};
    }}
    QComboBox:hover {{ background: {C.COLOR_FIELD_GLASS_HOVER}; }}
    QComboBox:focus {{ border: 1px solid {C.COLOR_PRIMARY}; }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox QAbstractItemView {{
        background: rgba(255, 255, 255, 248);
        border: 1px solid {C.COLOR_CARD_BORDER};
        border-radius: 10px;
        padding: 4px;
        outline: none;
    }}
    QComboBox QAbstractItemView::item {{
        padding: 6px 10px;
        border-radius: 8px;
        min-height: 20px;
        color: {C.COLOR_TEXT};
    }}
    QComboBox QAbstractItemView::item:hover {{
        background: rgba(162, 207, 233, 120);
    }}
    QComboBox QAbstractItemView::item:selected {{
        background: rgba(162, 207, 233, 150);
    }}
    """


class _ComboContainerFilter(QObject):
    """让下拉容器呈现真正的圆角，消除圆角外的黑角与深色边框。

    内部列表用 QSS 设置了 border-radius，但容器是一个矩形原生窗口：列表圆角
    弧线之外的区域不会被列表背景覆盖，露出窗口本身尚未绘制的深色底（实测为
    深灰/黑），于是四个角出现深色直角，选中行右侧还可能聚成深色点。QSS 无法
    让这个 Qt 内部容器整体透明（WA_TranslucentBackground 对其无效），因此这里
    做两件事：① 句柄创建后用 SetWindowLong 去掉系统的静态凹陷边框；② 按当前
    尺寸给窗口设置圆角区域 mask，圆角外的窗口部分直接不显示、露出后面的界面。
    容器高度随项数变化，所以 Show 与 Resize 时都要重新套用 mask。
    """

    _GWL_EXSTYLE = -20
    _WS_EX_STATICEDGE = 0x00000080
    _WS_EX_EDGE_MASK = 0x00000080 | 0x00000200 | 0x00000100 | 0x00000001
    _CORNER_RADIUS = 10.0

    def _strip_native_edge(self, obj):
        hwnd = int(obj.winId())
        if not hwnd:
            return
        user32 = ctypes.windll.user32
        ex_style = user32.GetWindowLongW(hwnd, self._GWL_EXSTYLE)
        if ex_style & self._WS_EX_EDGE_MASK:
            user32.SetWindowLongW(
                hwnd, self._GWL_EXSTYLE,
                ex_style & ~self._WS_EX_EDGE_MASK)

    def _apply_rounded_mask(self, obj):
        w, h = obj.width(), obj.height()
        if w <= 0 or h <= 0:
            return
        path = QPainterPath()
        radius = min(self._CORNER_RADIUS, w / 2.0, h / 2.0)
        path.addRoundedRect(QRectF(0, 0, float(w), float(h)), radius, radius)
        region = QRegion(path.toFillPolygon().toPolygon())
        obj.setMask(region)

    def eventFilter(self, obj, event):  # noqa: N802
        etype = event.type()
        try:
            if etype in (QEvent.WinIdChange, QEvent.Show):
                self._strip_native_edge(obj)
            if etype in (QEvent.Show, QEvent.Resize):
                self._apply_rounded_mask(obj)
            if etype == QEvent.Show:
                from .combo_diag import diagnose_container
                diagnose_container(obj)
        except Exception:
            # 外观修复绝不能影响下拉框的正常使用，出问题就静默跳过。
            pass
        return False


_combo_container_filter = _ComboContainerFilter()


def tune_combo_popup(combo: QComboBox) -> None:
    """对下拉框生效：弹出时自动去掉原生边框并套用圆角 mask，圆角外不再有黑角或黑点。"""
    combo.view().window().installEventFilter(_combo_container_filter)



# ---------------------------------------------------------------------------
# 添加供应商弹窗：无边框磨砂圆角，默认只选供应商 + 填 API Key
# ---------------------------------------------------------------------------
class _ProviderEditDialog(QDialog):
    """添加大模型弹窗。

    默认（预置模板）：选供应商 + 一个 API Key 输入框；选「其他兼容服务」后展开
    名称 / 接口地址 / 模型等高级字段。窗口无边框、透明背景，内部 Card 自绘磨砂圆角，
    自定义标题栏支持拖动。
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._drag_pos: QPoint | None = None
        self._live_captured = False
        self._fetch_worker: _ModelFetchWorker | None = None

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setModal(True)
        self.setFixedWidth(420)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._ref = parent.window() if parent is not None else None
        self.card = Card()
        if self._ref is not None:
            self.card.set_reference_window(self._ref)
        outer.addWidget(self.card)

        self.card.add_widget(self._build_title_bar())
        self._build_choice()
        self._build_preset_fields()
        self._build_custom_fields()
        self.card.add_layout(self._build_button_row())

    # ---------- 标题栏 ----------
    def _build_title_bar(self) -> QWidget:
        bar = QWidget()
        self._title_bar = bar
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        logo = QLabel()
        pix = QPixmap(resource_path("cloud_logo.png"))
        if not pix.isNull():
            logo.setPixmap(pix.scaled(
                20, 20, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        lay.addWidget(logo, 0)

        self._title_label = QLabel(t("settings.ai_add_model_title"))
        self._title_label.setStyleSheet(
            "font-size:14px;font-weight:600;color:%s;background:transparent;"
            % C.COLOR_TEXT)
        lay.addWidget(self._title_label, 0)
        lay.addStretch(1)

        close = QPushButton("✕")
        close.setCursor(Qt.PointingHandCursor)
        close.setStyleSheet(
            "background:transparent;border:none;border-radius:10px;"
            "font-size:14px;color:%s;padding:4px 8px;" % C.COLOR_TEXT_LIGHT)
        close.clicked.connect(self.reject)
        lay.addWidget(close, 0)
        return bar

    # ---------- 供应商选择 ----------
    def _build_choice(self) -> None:
        self._provider_caption = _caption(t("settings.ai_provider"))
        self.card.add_widget(self._provider_caption)
        self._choice = QComboBox()
        self._choice.setStyleSheet(_combo_qss())
        tune_combo_popup(self._choice)
        self._templates = ProviderStore.preset_templates()
        for tpl in self._templates:
            self._choice.addItem(tpl.get("name", ""), tpl.get("id"))
        self._custom_choice_index = self._choice.count()
        self._choice.addItem(t("settings.ai_custom_choice"), _CUSTOM_CHOICE)
        self._choice.currentIndexChanged.connect(self._on_choice_changed)
        self.card.add_widget(self._choice)

    def _build_preset_fields(self) -> None:
        self._preset_host = QWidget()
        layout = QVBoxLayout(self._preset_host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        layout.addWidget(_caption("API Key"))
        self._preset_key = QLineEdit()
        self._preset_key.setEchoMode(QLineEdit.Password)
        self._preset_key.setFixedHeight(36)
        layout.addWidget(self._preset_key)

        self._preset_model_caption = _caption(t("settings.ai_model"))
        layout.addWidget(self._preset_model_caption)
        model_row = QWidget()
        mlay = QHBoxLayout(model_row)
        mlay.setContentsMargins(0, 0, 0, 0)
        mlay.setSpacing(8)
        self._preset_model = QComboBox()
        self._preset_model.setStyleSheet(_combo_qss())
        tune_combo_popup(self._preset_model)
        self._preset_model.setItemDelegate(
            _CheckComboDelegate(self._preset_model))
        mlay.addWidget(self._preset_model, 1)
        self._refresh_btn = QPushButton(t("settings.ai_refresh"))
        self._refresh_btn.setProperty("ghostAction", True)
        self._refresh_btn.setCursor(Qt.PointingHandCursor)
        self._refresh_btn.clicked.connect(self._on_refresh_models)
        mlay.addWidget(self._refresh_btn, 0)
        layout.addWidget(model_row)

        self.card.add_widget(self._preset_host)
        self._populate_preset_models()

    def _current_template(self) -> dict | None:
        tid = self._choice.currentData()
        return next((t for t in self._templates if t.get("id") == tid), None)

    def _populate_preset_models(self, models: list[str] | None = None,
                                keep: str | None = None) -> None:
        """重建模型下拉；models 缺省用当前模板，keep 为希望保留的选中项。"""
        if models is None:
            tpl = self._current_template()
            models = list(tpl.get("models", [])) if tpl else []
        if keep is None:
            keep = self._preset_model.currentData()
        self._preset_model.blockSignals(True)
        self._preset_model.clear()
        seen: set[str] = set()
        for mid in models:
            if mid and mid not in seen:
                seen.add(mid)
                self._preset_model.addItem(mid, mid)
        idx = self._preset_model.findData(keep) if keep else -1
        if idx >= 0:
            self._preset_model.setCurrentIndex(idx)
        self._preset_model.blockSignals(False)

    def _on_refresh_models(self) -> None:
        tpl = self._current_template()
        if tpl is None:
            return
        if self._fetch_worker is not None and self._fetch_worker.isRunning():
            return
        self._refresh_btn.setEnabled(False)
        self._refresh_btn.setText("…")
        self._fetch_worker = _ModelFetchWorker(
            tpl.get("base_url", ""), self._preset_key.text().strip(), self)
        self._fetch_worker.succeeded.connect(self._on_models_fetched)
        self._fetch_worker.failed.connect(self._on_models_fetch_failed)
        self._fetch_worker.start()

    def _on_models_fetched(self, ids: list[str]) -> None:
        self._populate_preset_models(ids)
        self._reset_refresh_btn()

    def _on_models_fetch_failed(self, message: str) -> None:
        self._reset_refresh_btn()
        QMessageBox.information(
            self, t("settings.ai_fetch_model_title"),
            t("settings.ai_fetch_failed", message=message))

    def _reset_refresh_btn(self) -> None:
        self._refresh_btn.setEnabled(True)
        self._refresh_btn.setText(t("settings.ai_refresh"))

    def _build_custom_fields(self) -> None:
        self._custom_host = QWidget()
        layout = QVBoxLayout(self._custom_host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self._custom_name_caption = _caption(t("settings.ai_name"))
        layout.addWidget(self._custom_name_caption)
        self._custom_name = QLineEdit()
        self._custom_name.setFixedHeight(36)
        layout.addWidget(self._custom_name)

        self._custom_base_caption = _caption(t("settings.ai_base_url"))
        layout.addWidget(self._custom_base_caption)
        self._custom_base = QLineEdit()
        self._custom_base.setFixedHeight(36)
        layout.addWidget(self._custom_base)

        self._custom_key_caption = _caption(t("settings.ai_api_key_optional"))
        layout.addWidget(self._custom_key_caption)
        self._custom_key = QLineEdit()
        self._custom_key.setEchoMode(QLineEdit.Password)
        self._custom_key.setFixedHeight(36)
        layout.addWidget(self._custom_key)

        self._custom_model_caption = _caption(t("settings.ai_model_name"))
        layout.addWidget(self._custom_model_caption)
        self._custom_model = QLineEdit()
        self._custom_model.setFixedHeight(36)
        layout.addWidget(self._custom_model)

        self.card.add_widget(self._custom_host)
        self._custom_host.setVisible(False)

    def _on_choice_changed(self, _index: int) -> None:
        is_custom = self._choice.currentData() == _CUSTOM_CHOICE
        self._custom_host.setVisible(is_custom)
        self._preset_host.setVisible(not is_custom)
        if not is_custom:
            self._populate_preset_models()
        if self.isVisible():
            self._fit_height()
            self._center()

    # ---------- 底部按钮 ----------
    def _build_button_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.addStretch(1)
        self._cancel_btn = QPushButton(t("common.cancel"))
        self._cancel_btn.setProperty("ghostAction", True)
        self._cancel_btn.setCursor(Qt.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.reject)
        self._ok_btn = QPushButton(t("common.save"))
        self._ok_btn.setProperty("ghostAction", True)
        self._ok_btn.setCursor(Qt.PointingHandCursor)
        self._ok_btn.clicked.connect(self._on_ok)
        row.addWidget(self._cancel_btn)
        row.addWidget(self._ok_btn)
        return row

    def _on_ok(self) -> None:
        if self._choice.currentData() == _CUSTOM_CHOICE:
            if not self._custom_base.text().strip():
                QMessageBox.warning(
                    self, t("settings.ai_add_model_title"),
                    t("settings.ai_base_required"))
                return
            if not self._custom_model.text().strip():
                QMessageBox.warning(
                    self, t("settings.ai_add_model_title"),
                    t("settings.ai_model_name_required"))
                return
        elif not self._preset_key.text().strip():
            QMessageBox.warning(
                self, t("settings.ai_add_model_title"),
                t("settings.ai_key_required"))
            return
        self.accept()

    def is_custom(self) -> bool:
        return self._choice.currentData() == _CUSTOM_CHOICE

    def retranslate(self) -> None:
        """切换语种后重建标题、各字段标签、按钮与自定义下拉项。"""
        self._title_label.setText(t("settings.ai_add_model_title"))
        self._provider_caption.setText(t("settings.ai_provider"))
        self._choice.setItemText(
            self._custom_choice_index, t("settings.ai_custom_choice"))
        self._preset_model_caption.setText(t("settings.ai_model"))
        # 刷新拉取进行中按钮保持「…」，其余情况恢复为刷新文案。
        if not (self._fetch_worker is not None
                and self._fetch_worker.isRunning()):
            self._refresh_btn.setText(t("settings.ai_refresh"))
        self._custom_name_caption.setText(t("settings.ai_name"))
        self._custom_base_caption.setText(t("settings.ai_base_url"))
        self._custom_key_caption.setText(t("settings.ai_api_key_optional"))
        self._custom_model_caption.setText(t("settings.ai_model_name"))
        self._cancel_btn.setText(t("common.cancel"))
        self._ok_btn.setText(t("common.save"))

    def preset_values(self) -> tuple:
        """预置模式：返回 (模板 id, API Key, 选中模型, 当前模型列表)。"""
        models = [self._preset_model.itemData(i)
                  for i in range(self._preset_model.count())]
        return (self._choice.currentData(), self._preset_key.text().strip(),
                self._preset_model.currentData(), models)

    def custom_values(self) -> dict:
        return {
            "name": self._custom_name.text().strip(),
            "base_url": self._custom_base.text().strip(),
            "api_key": self._custom_key.text().strip(),
            "model": self._custom_model.text().strip(),
        }

    # ---------- 背景磨砂 / 居中 / 拖动 ----------
    def _fit_height(self) -> None:
        """按布局 sizeHint 固定高度，避免真机被系统撑开出现大片空白。"""
        self.setFixedHeight(max(1, self.layout().sizeHint().height()))

    def showEvent(self, event) -> None:  # noqa: N802
        if not self._live_captured and self._ref is not None:
            clear, blur = capture_live_backdrop(self._ref)
            self.card.set_live_backdrop(clear, blur, self._ref)
            self._live_captured = True
        self._fit_height()
        self._center()
        super().showEvent(event)

    def _center(self) -> None:
        if self._ref is None:
            return
        origin = self._ref.mapToGlobal(QPoint(0, 0))
        geo = self.frameGeometry()
        self.move(origin.x() + (self._ref.width() - geo.width()) // 2,
                  origin.y() + (self._ref.height() - geo.height()) // 2)

    def _title_bar_rect(self):
        top_left = self._title_bar.mapTo(
            self, self._title_bar.geometry().topLeft())
        return self._title_bar.geometry().translated(top_left)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if (event.button() == Qt.LeftButton
                and self._title_bar_rect().contains(event.position().toPoint())):
            self._drag_pos = (event.globalPosition().toPoint()
                              - self.frameGeometry().topLeft())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_pos is not None and event.buttons() & Qt.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_pos = None
        super().mouseReleaseEvent(event)


# ---------------------------------------------------------------------------
# AI 设置页
# ---------------------------------------------------------------------------
class AiSettingsPage(QWidget):
    """AI 设置页：大模型管理 + 小云 AI 程序导入 + 说明。"""

    def __init__(self, config, host, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ai-settings-page")
        self._config = config
        self._host = host
        self._providers = ProviderStore()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        list_widget = QWidget()
        list_widget.setObjectName("settingsList")
        self._list_layout = QVBoxLayout(list_widget)
        self._list_layout.setContentsMargins(4, 4, 4, 4)
        self._list_layout.setSpacing(12)

        self._build_provider_section()
        self._build_app_section()
        self._build_about_section()
        self._list_layout.addStretch(1)

        scroll.setWidget(list_widget)
        outer.addWidget(scroll)

    # ------------------------------------------------------------------
    # 大模型卡片
    # ------------------------------------------------------------------
    def _build_provider_section(self) -> None:
        self._provider_card = Card(t("settings.ai_provider_section"))
        self._current_label = QLabel()
        self._current_label.setWordWrap(True)
        self._current_label.setStyleSheet(
            "font-size:13px;color:%s;background:transparent;" % C.COLOR_TEXT)
        self._provider_card.add_widget(self._current_label)

        self._rows_host = QWidget()
        self._rows_layout = QVBoxLayout(self._rows_host)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(6)
        self._provider_card.add_widget(self._rows_host)

        self._add_btn = QPushButton(t("settings.ai_add_provider"))
        self._add_btn.setProperty("ghostAction", True)
        self._add_btn.setCursor(Qt.PointingHandCursor)
        self._add_btn.clicked.connect(self._on_add_provider)
        self._provider_card.add_widget(self._add_btn)
        self._list_layout.addWidget(self._provider_card)

    def _display_provider_name(self, provider: dict) -> str:
        """供应商显示名：未命名的自定义供应商按当前语种翻译。"""
        name = provider.get("name", "")
        if name == TC.DEFAULT_CUSTOM_NAME:
            return t("settings.ai_default_custom_name")
        return name

    def _clear_rows(self) -> None:
        while self._rows_layout.count():
            item = self._rows_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _rebuild_rows(self) -> None:
        self._clear_rows()
        for provider in self._providers.list_providers():
            self._rows_layout.addWidget(self._build_provider_row(provider))

    def _build_provider_row(self, provider: dict) -> QWidget:
        row = QWidget()
        # 右键可删除（不增加可见按钮，普通视图只有名称 + 选择）。
        row.setContextMenuPolicy(Qt.CustomContextMenu)
        row.customContextMenuRequested.connect(
            lambda pos, p=provider: self._show_row_menu(p, pos))
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        is_selected = provider.get("id") == self._providers.selected_id
        tag = t("settings.ai_current_suffix") if is_selected else ""
        name = QLabel(self._display_provider_name(provider) + tag)
        name.setStyleSheet("font-size:13px;color:%s;background:transparent;"
                           % C.COLOR_TEXT)
        layout.addWidget(name, 1)

        select_btn = QPushButton(t("settings.ai_select"))
        select_btn.setProperty("ghostAction", True)
        select_btn.setCursor(Qt.PointingHandCursor)
        select_btn.clicked.connect(
            lambda _e=False, p=provider: self._on_select(p))
        layout.addWidget(select_btn, 0)
        return row

    def _show_row_menu(self, provider: dict, pos) -> None:
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        delete = menu.addAction(t("settings.ai_delete_provider"))
        action = menu.exec(self._rows_host.mapToGlobal(pos))
        if action == delete:
            self._on_delete(provider)

    def _on_add_provider(self) -> None:
        dialog = _ProviderEditDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            if dialog.is_custom():
                v = dialog.custom_values()
                pid = self._providers.add_custom(
                    v["name"], v["base_url"], v["api_key"], v["model"])
                model = v["model"]
            else:
                template_id, key, model, model_list = dialog.preset_values()
                pid = self._providers.add_preset(template_id, key, model_list)
                if not model:
                    model = self._providers.models_of(pid)[0]
            self._providers.select(pid, model)
            self._providers.save()
        except ValueError as exc:
            QMessageBox.warning(
                self, t("settings.ai_provider_section"),
                _provider_error_text(exc))
        self.refresh()

    def _on_select(self, provider: dict) -> None:
        models = self._providers.models_of(provider["id"])
        if not models:
            QMessageBox.warning(
                self, t("settings.ai_provider_section"),
                t("settings.ai_no_models"))
            return
        model = self._pick_model(models)
        if model is None:
            return  # 菜单外 / Esc：取消，不做改动
        try:
            if model == "":
                self._providers.select_none()
            else:
                self._providers.select(provider["id"], model)
            self._providers.save()
        except ValueError as exc:
            QMessageBox.warning(
                self, t("settings.ai_provider_section"),
                _provider_error_text(exc))
        self.refresh()

    def _pick_model(self, models: list[str]) -> str | None:
        """弹出圆角磨砂菜单：顶部「无」+ 全部模型，当前项打勾。

        返回 None 表示取消；空字符串表示选「无」；其余为具体模型 id。
        """
        from PySide6.QtWidgets import QMenu

        menu = QMenu(self)
        menu.setStyleSheet(_menu_stylesheet())
        actions: dict = {}

        none_act = menu.addAction(t("settings.ai_none_choice"))
        none_act.setCheckable(True)
        none_act.setChecked(not self._providers.selected_model)
        actions[none_act] = ""
        menu.addSeparator()

        current = self._providers.selected_model
        for mid in models:
            act = menu.addAction(mid)
            act.setCheckable(True)
            act.setChecked(mid == current)
            actions[act] = mid
        chosen = menu.exec(QCursor.pos())
        if chosen is None:
            return None
        return actions.get(chosen)

    def _on_delete(self, provider: dict) -> None:
        try:
            self._providers.remove_provider(provider["id"])
            self._providers.save()
        except ValueError as exc:
            QMessageBox.warning(
                self, t("settings.ai_provider_section"),
                _provider_error_text(exc))
        self.refresh()

    # ------------------------------------------------------------------
    # 小云 AI 程序卡片
    # ------------------------------------------------------------------
    def _build_app_section(self) -> None:
        self._app_card = Card(t("settings.ai_app_section"))
        # 顶部离线模型选择：已导入≥2 个时显示下拉框，1 个时隐藏、自动用该个。
        self._grade_picker_host = self._build_grade_picker()
        self._app_card.add_widget(self._grade_picker_host)
        # 统一联网开关：控制本地翻译是否联网，与离线模型同一列。
        self._web_search = QCheckBox(t("settings.ai_chk_web_search"))
        self._web_search.setCursor(Qt.PointingHandCursor)
        self._web_search.toggled.connect(self._on_web_search_toggled)
        self._app_card.add_widget(self._web_search)
        # 统一操作：左「导入」、右「移除」，移除作用于下拉框当前选中的模型。
        self._app_card.add_widget(self._build_grade_actions())
        self._list_layout.addWidget(self._app_card)

    def _on_web_search_toggled(self, value: bool) -> None:
        """联网开关落盘：影响本地翻译是否联网。"""
        self._config.web_search_enabled = bool(value)
        self._config.save()

    def _build_grade_actions(self) -> QWidget:
        row = QWidget()
        row.setStyleSheet("background:transparent;")
        lay = QHBoxLayout(row)
        lay.setContentsMargins(0, 4, 0, 4)
        lay.setSpacing(8)
        self._btn_import = QPushButton(t("settings.ai_import"))
        self._btn_import.setProperty("ghostAction", True)
        self._btn_import.setCursor(Qt.PointingHandCursor)
        self._btn_import.clicked.connect(self._on_import_clicked)
        self._btn_remove = QPushButton(t("settings.ai_remove"))
        self._btn_remove.setProperty("ghostAction", True)
        self._btn_remove.setCursor(Qt.PointingHandCursor)
        self._btn_remove.clicked.connect(self._on_remove_clicked)
        # 两个按钮等宽，左右各占一半。
        lay.addWidget(self._btn_import, 1)
        lay.addWidget(self._btn_remove, 1)
        return row

    def _build_grade_picker(self) -> QWidget:
        host = QWidget()
        host.setStyleSheet("background:transparent;")
        col = QVBoxLayout(host)
        col.setContentsMargins(0, 4, 0, 4)
        col.setSpacing(6)
        self._grade_picker_caption = _caption(t("settings.ai_translation_model"))
        col.addWidget(self._grade_picker_caption)
        self._grade_picker = QComboBox()
        self._grade_picker.setStyleSheet(_combo_qss())
        tune_combo_popup(self._grade_picker)
        self._grade_picker.currentIndexChanged.connect(
            self._on_picker_changed)
        col.addWidget(self._grade_picker)
        # 仅一个已导入等级时改用只读信息行，避免下拉框整块被隐藏后看不出已导入。
        self._grade_info = QLabel()
        self._grade_info.setStyleSheet(
            "QLabel{background:%s;border:1px solid %s;border-radius:10px;"
            "padding:6px 10px;min-height:20px;font-size:13px;color:%s;}"
            % (C.COLOR_FIELD_GLASS, C.COLOR_FIELD_BORDER, C.COLOR_TEXT))
        self._grade_info.setVisible(False)
        col.addWidget(self._grade_info)
        return host

    def _on_picker_changed(self, _index: int) -> None:
        # 选中「无」（data 为空串）时清空选择，其余同步为选中的等级。
        grade = self._grade_picker.currentData()
        self._config.selected_grade = grade or ""
        self._config.save()

    def _on_import_clicked(self) -> None:
        src, _ = QFileDialog.getOpenFileName(
            self, t("settings.ai_choose_app"), "",
            t("settings.ai_app_filter"))
        if not src:
            return
        grade = self._detect_grade_from_name(src)
        if grade is None:
            grade = self._ask_grade_for_file(src)
            if grade is None:
                return
        # 该等级已导入时，先确认是否替换。
        if self._config.grade_path(grade) and os.path.isfile(
                self._config.grade_path(grade)):
            answer = QMessageBox.question(
                self, C.APP_FULL_NAME,
                t("settings.ai_replace_confirm", grade=grade),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self._run_grade_import(grade, src)

    def _detect_grade_from_name(self, src: str):
        """从文件名识别等级（标准名含「一级 / 二级 / 三级」）；识别不出返回 None。"""
        name = os.path.basename(src)
        for grade in TC.GRADE_KEYS:
            if grade in name:
                return grade
        return None

    def _ask_grade_for_file(self, src: str):
        """文件名无法判断等级时，让用户手动指定该文件属于哪个等级。"""
        choice, ok = QInputDialog.getItem(
            self, t("settings.ai_choose_grade"),
            t("settings.ai_grade_unknown", file=os.path.basename(src)),
            list(TC.GRADE_KEYS), 0, False)
        if not ok:
            return None
        return choice

    def _run_grade_import(self, grade: str, src: str) -> None:
        worker = _GradeImportWorker(grade, src, self)
        dialog = _ImportProgressDialog(grade, self)
        outcome = {"path": None, "error": None}

        def _on_succeeded(path: str) -> None:
            # 成功前业务层已发 total/total 进度，胶囊条已是 100%，直接关闭。
            outcome["path"] = path
            dialog.accept()

        def _on_failed(reason: str) -> None:
            outcome["error"] = reason
            dialog.reject()

        worker.progress.connect(dialog.update_progress)
        worker.succeeded.connect(_on_succeeded)
        worker.failed.connect(_on_failed)
        dialog.cancelRequested.connect(worker.requestInterruption)

        worker.start()
        dialog.exec()

        # 弹窗关闭后确保线程结束、释放引用。
        if worker.isRunning():
            worker.requestInterruption()
            worker.wait(5000)

        if outcome["error"]:
            QMessageBox.warning(
                self, t("settings.ai_import_title"),
                t("settings.ai_import_failed", error=outcome["error"]))
            self.refresh()
            return
        if not outcome["path"]:
            # 用户取消：临时文件已清理，不写配置、不弹硬件提醒。
            self.refresh()
            return
        self._config.set_grade_path(grade, outcome["path"])
        self._config.save()
        self.refresh()
        QMessageBox.information(
            self, t("settings.ai_import_title"),
            self._grade_import_message(grade))

    def _grade_import_message(self, grade: str) -> str:
        """导入成功后的硬件提醒：已装模型、本机内存/显存、门槛与是否会被拦截。"""
        ram = hp.format_mb(hp.physical_memory_mb())
        dedicated = hp.best_dedicated_mb()
        vram = (hp.format_mb(dedicated)
                if dedicated > 0 else t("settings.ai_no_vram"))
        need = int(TC.GRADE_RAM_GB[grade])
        head = t(
            "settings.ai_import_msg_head",
            grade=grade,
            model_name=TC.GRADE_MODEL_NAME[grade],
            size_label=TC.GRADE_SIZE_LABEL[grade],
            ram=ram, need=need, vram=vram)
        if gsel.can_run_grade(grade):
            return head + t("settings.ai_import_ok")
        idx = TC.GRADE_KEYS.index(grade)
        lower = TC.GRADE_KEYS[idx + 1:]
        tail = t("settings.ai_import_blocked")
        if lower:
            lower_text = t("settings.ai_list_separator").join(
                t("settings.ai_grade_size", grade=g,
                  size=TC.GRADE_SIZE_LABEL[g]) for g in lower)
            tail += t("settings.ai_use_lower", lower=lower_text)
        else:
            tail += t("settings.ai_no_lower")
        return head + tail

    def _current_grade(self):
        """当前要操作的等级：优先下拉框选中且实际存在的等级，其次配置里
        固定的等级，最后兜底为唯一存在的等级；没有已导入等级时返回 None。"""
        present = self._present_grades()
        if self._grade_picker.count():
            grade = self._grade_picker.currentData()
            if grade and grade in present:
                return grade
        if self._config.selected_grade in present:
            return self._config.selected_grade
        return present[0] if present else None

    def _on_remove_clicked(self) -> None:
        grade = self._current_grade()
        if not grade:
            return
        answer = QMessageBox.question(
            self, C.APP_FULL_NAME,
            t("settings.ai_remove_confirm", grade=grade),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            ac.remove_grade_app(grade)
        except OSError as exc:
            QMessageBox.warning(
                self, t("settings.ai_remove_title"),
                t("settings.ai_remove_busy", error=exc))
            return
        self._config.set_grade_path(grade, "")
        # 移除的正是当前选中项时清空选择，交给下拉框/翻译流程兜底。
        if self._config.selected_grade == grade:
            self._config.selected_grade = ""
        self._config.save()
        self.refresh()

    # ------------------------------------------------------------------
    # 功能说明
    # ------------------------------------------------------------------
    def _build_about_section(self) -> None:
        self._about_card = Card(t("settings.ai_about_title"))
        self._about_text = QLabel(
            t("settings.ai_about_text",
              disclaimer=t("settings.ai_disclaimer")))
        self._about_text.setWordWrap(True)
        self._about_card.add_widget(self._about_text)
        self._list_layout.addWidget(self._about_card)

    # ------------------------------------------------------------------
    def showEvent(self, event) -> None:  # noqa: N802
        self.refresh()
        super().showEvent(event)

    def refresh(self) -> None:
        # 当前大模型：未添加 / 未选择显示「无」。
        if self._providers.is_ready():
            provider = self._providers.get_provider(
                self._providers.selected_id)
            self._current_label.setText(
                t("settings.ai_current_model",
                  name=self._display_provider_name(provider),
                  model=self._providers.selected_model))
        else:
            self._current_label.setText(t("settings.ai_current_none"))
        self._rebuild_rows()

        self._refresh_grade_picker()
        # 有已导入模型时才允许移除；导入按钮始终可用。
        self._btn_remove.setEnabled(bool(self._present_grades()))
        # 联网开关回填（阻塞信号，避免触发落盘）。
        self._web_search.blockSignals(True)
        self._web_search.setChecked(self._config.web_search_enabled)
        self._web_search.blockSignals(False)

    def _present_grades(self) -> list:
        """按 GRADE_KEYS 顺序返回实际已导入（文件存在）的等级。"""
        return [g for g in TC.GRADE_KEYS
                if self._config.grade_path(g)
                and os.path.isfile(self._config.grade_path(g))]

    def _usable_text(self, grade: str) -> str:
        """等级可用性：按当前语种显示可运行 / 内存不足。"""
        return (t("settings.ai_runnable") if gsel.can_run_grade(grade)
                else t("settings.ai_low_memory"))

    def _refresh_grade_picker(self) -> None:
        """按已导入数量展示：0 个隐藏整块（等同「无」）；1 个用只读信息行
        固定该个；≥2 个显示下拉框，下拉框常驻一个「无」项表示不选择。"""
        present = self._present_grades()
        self._grade_picker_host.setVisible(bool(present))
        if not present:
            # 没有已导入等级：清空并隐藏下拉框，整块隐藏，外部按「无」兜底。
            self._grade_info.setVisible(False)
            self._grade_picker.blockSignals(True)
            self._grade_picker.clear()
            self._grade_picker.blockSignals(False)
            self._grade_picker.setVisible(False)
            return
        if len(present) == 1:
            # 仅一个等级：固定使用该个，用只读信息行展示，不显示下拉框。
            grade = present[0]
            # 仅内存更新，不写盘；翻译流程读取时再做兜底。
            self._config.selected_grade = grade
            self._grade_info.setText(
                t("settings.ai_grade_row", grade=grade,
                  size=TC.GRADE_SIZE_LABEL[grade],
                  usable=self._usable_text(grade)))
            self._grade_info.setVisible(True)
            # 清空隐藏的下拉框，避免残留过期等级污染 _current_grade。
            self._grade_picker.blockSignals(True)
            self._grade_picker.clear()
            self._grade_picker.blockSignals(False)
            self._grade_picker.setVisible(False)
            return
        # 多个等级：显示下拉框（含「无」项）、隐藏只读信息行。
        self._grade_info.setVisible(False)
        self._grade_picker.setVisible(True)
        keep = self._config.selected_grade
        self._grade_picker.blockSignals(True)
        self._grade_picker.clear()
        # 常驻「无」项：data 为空串，表示不使用任何本地等级。
        self._grade_picker.addItem(t("settings.ai_grade_none"), "")
        for grade in present:
            self._grade_picker.addItem(
                t("settings.ai_grade_row", grade=grade,
                  size=TC.GRADE_SIZE_LABEL[grade],
                  usable=self._usable_text(grade)), grade)
        idx = self._grade_picker.findData(keep)
        if idx < 0:
            idx = 0
        self._grade_picker.setCurrentIndex(idx)
        self._grade_picker.blockSignals(False)
        # 选「无」（current 为空）时清空选择，否则同步为选中等级。
        self._config.selected_grade = self._grade_picker.currentData() or ""

    def retranslate(self) -> None:
        """切换语种后重建静态标签，并通过 refresh 重建全部动态文案。"""
        self._provider_card.set_title(t("settings.ai_provider_section"))
        self._add_btn.setText(t("settings.ai_add_provider"))
        self._app_card.set_title(t("settings.ai_app_section"))
        self._btn_import.setText(t("settings.ai_import"))
        self._btn_remove.setText(t("settings.ai_remove"))
        self._grade_picker_caption.setText(t("settings.ai_translation_model"))
        self._web_search.setText(t("settings.ai_chk_web_search"))
        self._about_card.set_title(t("settings.ai_about_title"))
        self._about_text.setText(
            t("settings.ai_about_text",
              disclaimer=t("settings.ai_disclaimer")))
        self.refresh()

    def shutdown(self) -> None:
        """AI 按需拉起 / 本地配置，无常驻进程。"""
        return
