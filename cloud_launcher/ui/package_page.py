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

"""v1.3.22.0 整合包打包（导出）页。

按手绘线框三段式自上而下：

1. 选择要导出的已安装版本（下拉复用实例扫描结果）；
2. 选择打包格式（离线完整包 / Modrinth / MultiMC-Prism / CurseForge / MCBBS）；
3. 开始打包：弹保存对话框，后台 :class:`~cloud_launcher.ui.export_worker.ExportPackWorker`
   跑 :func:`~cloud_launcher.modpack_export.export_instance`，统一进度卡片回传阶段与进度。

纯 PySide6 + 标准库；导出只读本地实例，不修改任何本地文件。
"""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import constants as C
from .. import game_dirs
from .. import modpack_export as mpe
from .. import modpack_format as mpf
from ..i18n import t
from .card_widget import Card
from .export_worker import ExportPackWorker
from .launch_settings_page import _GlassComboBox
from .spring_button import SpringPushButton
from .task_progress_dialog import TaskProgressDialog

# 各格式 → 下拉标签 / 选中后说明的 i18n key（逻辑层不依赖 i18n，文案在界面层翻译）。
_FORMAT_LABEL_KEYS = {
    mpf.FORMAT_OFFLINE: "package.fmt_offline",
    mpf.FORMAT_MODRINTH: "package.fmt_modrinth",
    mpf.FORMAT_MULTIMC: "package.fmt_multimc",
    mpf.FORMAT_CURSEFORGE: "package.fmt_curseforge",
    mpf.FORMAT_MCBBS: "package.fmt_mcbbs",
}
_FORMAT_HINT_KEYS = {
    mpf.FORMAT_OFFLINE: "package.hint_offline",
    mpf.FORMAT_MODRINTH: "package.hint_modrinth",
    mpf.FORMAT_MULTIMC: "package.hint_multimc",
    mpf.FORMAT_CURSEFORGE: "package.hint_curseforge",
    mpf.FORMAT_MCBBS: "package.hint_mcbbs",
}

# 导出阶段码 → 进度对话框阶段标签的 i18n key。
_PHASE_LABEL_KEYS = {
    mpe.PHASE_SCAN: "package.phase_scan",
    mpe.PHASE_RESOLVE: "package.phase_resolve",
    mpe.PHASE_PACK: "package.phase_pack",
}

# 原版加载器需要翻译；其余加载器为固定品牌名，直接用逻辑层标签。
_LOADER_TRANSLATE_KEYS = {C.LOADER_VANILLA: "package.loader_vanilla"}

# 导出失败错误码 → 弹窗文案的 i18n key。
_EXPORT_ERROR_KEYS = {
    "instance_dir_missing": "package.err_instance_dir_missing",
    "unsupported_format": "package.err_unsupported_format",
    "empty_instance": "package.err_empty_instance",
    "output_dir_create_failed": "package.err_output_dir_create_failed",
    "zip_write_failed": "package.err_zip_write_failed",
    "unexpected": "package.err_unexpected",
}

# 成功备注码 → 文案 i18n key（fallback 备注需文件名，单独处理）。
_NOTE_KEYS = {
    "note_curseforge_overrides": "package.note_curseforge_overrides",
    "note_mcbbs_overrides": "package.note_mcbbs_overrides",
}


def _default_dir() -> str:
    """默认保存目录：桌面，不存在时退回用户主目录。"""
    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    return desktop if os.path.isdir(desktop) else os.path.expanduser("~")


def _format_size(num_bytes: int) -> str:
    if num_bytes >= 1024.0 * 1024.0:
        return "%.2f MB" % (num_bytes / (1024.0 * 1024.0))
    if num_bytes >= 1024.0:
        return "%.1f KB" % (num_bytes / 1024.0)
    return "%d B" % int(num_bytes)


class PackagePage(QWidget):
    """整合包打包页：选版本 → 选格式 → 开始打包。"""

    def __init__(self, host, parent=None) -> None:
        super().__init__(parent)
        self._host = host
        self._worker: ExportPackWorker | None = None
        self._progress_dialog: TaskProgressDialog | None = None
        self._entries: list[dict] = []

        self.setObjectName("package-page")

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

        self._build_version_card()
        self._build_format_card()
        self._build_action_card()
        self._list_layout.addStretch(1)

        scroll.setWidget(list_widget)
        outer.addWidget(scroll)

        self.refresh_versions()

    # ------------------------------------------------------------------ #
    # 卡片构建
    # ------------------------------------------------------------------ #
    def _build_version_card(self) -> None:
        card = Card(t("package.title_version"))
        self._version_card = card
        caption = QLabel(t("package.version_caption"))
        self._version_caption = caption
        caption.setProperty("fieldLabel", True)
        card.add_widget(caption)

        self._version_combo = _GlassComboBox()
        self._version_combo.setProperty("versionPicker", True)
        card.add_widget(self._version_combo)

        self._version_hint = QLabel("")
        self._version_hint.setProperty("sectionHint", True)
        self._version_hint.setWordWrap(True)
        card.add_widget(self._version_hint)
        self._list_layout.addWidget(card)

    def _build_format_card(self) -> None:
        card = Card(t("package.title_format"))
        self._format_card = card
        caption = QLabel(t("package.format_caption"))
        self._format_caption = caption
        caption.setProperty("fieldLabel", True)
        card.add_widget(caption)

        self._format_combo = _GlassComboBox()
        self._format_combo.setProperty("versionPicker", True)
        for fmt in mpe.EXPORT_FORMAT_LABELS:
            self._format_combo.addItem(t(_FORMAT_LABEL_KEYS[fmt]), fmt)
        self._format_combo.currentIndexChanged.connect(self._on_format_changed)
        card.add_widget(self._format_combo)

        self._format_hint = QLabel("")
        self._format_hint.setProperty("sectionHint", True)
        self._format_hint.setWordWrap(True)
        card.add_widget(self._format_hint)
        self._list_layout.addWidget(card)

    def _build_action_card(self) -> None:
        card = Card(t("package.title_action"))
        self._action_card = card
        row = QHBoxLayout()
        row.setSpacing(12)
        self._export_btn = SpringPushButton(t("package.export_btn"))
        self._export_btn.setProperty("primaryButton", True)
        self._export_btn.setFixedHeight(44)
        self._export_btn.setMinimumWidth(160)
        self._export_btn.setCursor(Qt.PointingHandCursor)
        self._export_btn.clicked.connect(self._on_export_clicked)
        row.addWidget(self._export_btn)
        row.addStretch(1)
        card.add_layout(row)

        self._general_hint = QLabel(t("package.general_hint"))
        self._general_hint.setProperty("sectionHint", True)
        self._general_hint.setWordWrap(True)
        card.add_widget(self._general_hint)
        self._list_layout.addWidget(card)

    # ------------------------------------------------------------------ #
    # 数据回填
    # ------------------------------------------------------------------ #
    def refresh_versions(self) -> None:
        """重扫已安装实例并回填版本下拉；无实例时禁用打包按钮。"""
        self._entries = game_dirs.scan_installed_entries()
        self._version_combo.blockSignals(True)
        self._version_combo.clear()
        for entry in self._entries:
            alias = entry["alias"]
            mc = entry.get("mc_version") or ""
            loader_code = entry.get("loader") or ""
            loader_key = _LOADER_TRANSLATE_KEYS.get(loader_code)
            loader_text = (
                t(loader_key) if loader_key
                else C.LOADER_LABELS.get(loader_code, ""))
            if mc:
                text = t("package.version_entry",
                         alias=alias, mc=mc, loader=loader_text)
            else:
                text = alias
            self._version_combo.addItem(text, alias)
        self._version_combo.blockSignals(False)

        if self._entries:
            self._version_hint.setText(
                t("package.version_count", n=len(self._entries)))
            self._export_btn.setEnabled(True)
        else:
            self._version_hint.setText(t("package.version_empty"))
            self._export_btn.setEnabled(False)

        self._on_format_changed()

    def _current_alias(self) -> str:
        alias = self._version_combo.currentData()
        return str(alias or "").strip()

    def _current_format(self) -> str:
        fmt = self._format_combo.currentData()
        return str(fmt or "").strip()

    def _on_format_changed(self) -> None:
        fmt = self._current_format()
        hint_key = _FORMAT_HINT_KEYS.get(fmt)
        self._format_hint.setText(t(hint_key) if hint_key else "")

    # ------------------------------------------------------------------ #
    # 打包流程
    # ------------------------------------------------------------------ #
    def _on_export_clicked(self) -> None:
        alias = self._current_alias()
        fmt = self._current_format()
        if not alias:
            QMessageBox.information(
                self._host, C.APP_FULL_NAME, t("package.err_no_version"))
            return
        if fmt not in mpe.EXPORT_FORMAT_LABELS:
            QMessageBox.information(
                self._host, C.APP_FULL_NAME, t("package.err_no_format"))
            return

        ext = mpe.EXPORT_EXTENSIONS[fmt]
        default_name = game_dirs.sanitize_version_id(alias) + ext
        filter_key = {
            mpf.FORMAT_MODRINTH: "package.filter_modrinth",
            mpf.FORMAT_OFFLINE: "package.filter_offline",
            mpf.FORMAT_MULTIMC: "package.filter_multimc",
            mpf.FORMAT_CURSEFORGE: "package.filter_curseforge",
            mpf.FORMAT_MCBBS: "package.filter_mcbbs",
        }.get(fmt, "package.filter_any")
        output_path, _ = QFileDialog.getSaveFileName(
            self._host, t("package.save_title"),
            os.path.join(_default_dir(), default_name), t(filter_key))
        if not output_path:
            return
        if not output_path.lower().endswith(ext):
            output_path += ext

        worker = ExportPackWorker(alias, fmt, output_path, self._host)
        worker.phaseChanged.connect(self._on_phase)
        worker.progress.connect(self._on_progress)
        worker.succeeded.connect(self._on_succeeded)
        worker.failed.connect(self._on_failed)
        self._worker = worker

        phase_labels = [
            t(_PHASE_LABEL_KEYS[phase]) for phase in mpe.PHASE_LABELS]
        dialog = TaskProgressDialog(
            t("package.packing", alias=alias), phase_labels, self._host)
        self._progress_dialog = dialog
        dialog.cancelRequested.connect(worker.requestInterruption)
        worker.start()
        dialog.exec()

        self._progress_dialog = None
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait(3000)
        self._worker = None

    def _on_phase(self, index: int, label: str) -> None:
        if self._progress_dialog is not None:
            self._progress_dialog.mark_phase_running(index)

    def _on_progress(self, percent: float, done: int,
                     total: int, speed: float, remaining: int) -> None:
        if self._progress_dialog is not None:
            self._progress_dialog.set_progress(
                float(percent), float(speed), int(remaining))

    def _on_succeeded(self, result) -> None:
        self._worker = None
        dialog = self._progress_dialog
        if dialog is not None:
            dialog.finish_success()
            dialog.hide_cancel()
            dialog.accept()

        lines = [
            t("package.done_title_line",
              name=os.path.basename(result.output_path)),
            t("package.done_summary", n=result.file_count,
              size=_format_size(result.size_bytes)),
        ]
        if result.mapped_mods:
            lines.append(t("package.done_mapped", n=result.mapped_mods))
        for note in result.notes:
            if note == "note_fallback_mods":
                sep = t("package.list_separator")
                names = sep.join(result.fallback_mods[:5])
                if len(result.fallback_mods) > 5:
                    names = names + sep + t("package.etc")
                lines.append(t("package.note_fallback_mods",
                               n=len(result.fallback_mods), names=names))
            else:
                note_key = _NOTE_KEYS.get(note)
                if note_key:
                    lines.append(t(note_key))
        QMessageBox.information(self._host, C.APP_FULL_NAME, "\n".join(lines))

    def _on_failed(self, reason: str) -> None:
        self._worker = None
        dialog = self._progress_dialog
        if dialog is not None:
            dialog.reject()
        error_key = _EXPORT_ERROR_KEYS.get(reason, "package.err_unexpected")
        QMessageBox.warning(self._host, C.APP_FULL_NAME, t(error_key))

    def retranslate(self) -> None:
        """切换语种后重建本页全部文案与下拉标签。"""
        # 卡片标题与字段标签。
        self._version_card.set_title(t("package.title_version"))
        self._version_caption.setText(t("package.version_caption"))
        self._format_card.set_title(t("package.title_format"))
        self._format_caption.setText(t("package.format_caption"))
        self._action_card.set_title(t("package.title_action"))
        self._export_btn.setText(t("package.export_btn"))
        self._general_hint.setText(t("package.general_hint"))

        # 格式下拉：保持当前选中，重建标签。
        current_fmt = self._current_format()
        self._format_combo.blockSignals(True)
        self._format_combo.clear()
        for fmt in mpe.EXPORT_FORMAT_LABELS:
            self._format_combo.addItem(t(_FORMAT_LABEL_KEYS[fmt]), fmt)
        fmt_index = self._format_combo.findData(current_fmt)
        if fmt_index >= 0:
            self._format_combo.setCurrentIndex(fmt_index)
        self._format_combo.blockSignals(False)

        # 版本下拉与提示整体重扫回填，末尾会刷新格式说明。
        self.refresh_versions()
