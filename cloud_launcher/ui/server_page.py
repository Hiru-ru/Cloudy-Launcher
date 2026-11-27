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

"""服务器翻译页：预置国外大服卡片 + 一键安装统一实例 + 实时翻译启动（v1.5.1.0）。

页面承载完整的「选服务器 → 强制提醒 → 一键部署 → 启动并翻译」链路：

- 顶部切换翻译模式（云端大模型 / 本地大模型），每次发起都先弹对应模式的强制提醒
  （云端强调按用量计费、本地强调占用内存）；
- 点服务器卡片按钮后，固定隔离实例 ``CLY-Server-1.21.1``（Minecraft 1.21.1 + Fabric）
  不存在则用 :class:`VersionDownloadWorker` 自动下载，再经后台线程放 Fabric API、
  预编译翻译 Mod，并把服务器写入版本目录 ``servers.dat``；
- 随后启动 loopback 翻译网关与游戏，游戏退出后自动停止网关。

所有网络与磁盘操作都在后台线程，界面只通过信号刷新；任何一步失败都如实提示、回退原文，
绝不伪造成功。
"""
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from .. import game_dirs
from .. import java_runtime
from ..translation import rt_constants as R
from ..translation import server_deploy
from ..translation.provider_store import ProviderStore
from ..translation.realtime_gateway import RealtimeGateway
from ..version_launch_config import VersionLaunchConfig
from .card_widget import Card
from .download_panel import DownloadPanel
from .download_worker import VersionDownloadWorker
from .launch_worker import LaunchWorker
from .task_progress_dialog import TaskProgressDialog


class _PostInstallThread(QThread):
    """后台执行部署后处理并启动翻译网关，分步发 phase 信号驱动进度对话框。"""

    phase = Signal(int)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, alias, server, gateway, parent=None):
        super().__init__(parent)
        self._alias = alias
        self._server = server
        self._gateway = gateway

    def run(self):
        try:
            self.phase.emit(0)
            api_path = server_deploy.install_fabric_api(
                self._alias, R.TARGET_MC_VERSION)
            self.phase.emit(1)
            mod_path = server_deploy.install_translation_mod(self._alias)
            self.phase.emit(2)
            dat_path = server_deploy.add_server_to_dat(
                self._alias, self._server["name"], self._server["address"])
            self.phase.emit(3)
            # 本地模式这里会拉起 llama-server 并等待就绪，可能耗时数十秒。
            self._gateway.start()
            self.succeeded.emit({
                "fabric_api": api_path,
                "translation_mod": mod_path,
                "servers_dat": dat_path,
            })
        except Exception as exc:  # noqa: BLE001 - 统一回传，线程内不抛
            self.failed.emit(str(exc))


class _GameWatchThread(QThread):
    """等待游戏进程退出，发出信号以便主线程停止翻译网关。"""

    exited = Signal()

    def __init__(self, process, parent=None):
        super().__init__(parent)
        self._process = process

    def run(self):
        try:
            self._process.wait()
        except Exception:
            pass
        self.exited.emit()


class ServerPage(QWidget):
    """服务器翻译页：模式切换 + 预置服务器卡片 + 一键部署启动。"""

    def __init__(self, config, session, parent=None):
        super().__init__(parent)
        self.setObjectName("server-page")

        self._config = config
        self._session = session
        self._mode = R.DEFAULT_MODE
        self._busy = False

        self._mode_buttons: dict[str, QPushButton] = {}
        self._card_widgets: dict[str, dict] = {}

        self._download_worker: VersionDownloadWorker | None = None
        self._panel: DownloadPanel | None = None
        self._post_thread: _PostInstallThread | None = None
        self._gateway: RealtimeGateway | None = None
        self._launch_worker: LaunchWorker | None = None
        self._watch_thread: _GameWatchThread | None = None
        self._progress: TaskProgressDialog | None = None
        self._current_server: dict | None = None

        self._build_ui()
        self.refresh_installed_states()

    # ------------------------------------------------------------------ #
    # 界面构建
    # ------------------------------------------------------------------ #
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setObjectName("page-scroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        container = QWidget()
        container.setObjectName("page-container")
        scroll.setWidget(container)

        root = QVBoxLayout(container)
        root.setContentsMargins(22, 16, 22, 16)
        root.setSpacing(14)

        title_label = QLabel("可以翻译的服务器")
        title_label.setProperty("pageTitle", True)
        root.addWidget(title_label)

        root.addWidget(self._build_mode_row())

        for server in R.FOREIGN_SERVERS:
            root.addWidget(self._build_server_card(server))

        root.addStretch(1)

    def _build_mode_row(self) -> QWidget:
        frame = QWidget()
        row = QHBoxLayout(frame)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)

        caption = QLabel("翻译模式")
        caption.setProperty("hintLabel", True)
        row.addWidget(caption)
        row.addStretch(1)

        for mode, text in (
            (R.MODE_CLOUD, "云端大模型"),
            (R.MODE_LOCAL, "本地大模型"),
        ):
            button = QPushButton(text)
            button.setProperty("modeButton", True)
            button.setCursor(Qt.PointingHandCursor)
            button.clicked.connect(lambda checked=False, m=mode: self._select_mode(m))
            self._mode_buttons[mode] = button
            row.addWidget(button)

        self._apply_mode_buttons()
        return frame

    def _build_server_card(self, server: dict) -> Card:
        card = Card()
        body = card.body

        name_label = QLabel(server["name"])
        name_label.setProperty("cardTitle", True)
        body.addWidget(name_label)

        address_label = QLabel("地址：" + server["address"])
        body.addWidget(address_label)

        meta_label = QLabel(
            "分类：" + server["category"] + "　·　地区：" + server["country"])
        meta_label.setProperty("hintLabel", True)
        body.addWidget(meta_label)

        desc_label = QLabel(server["description"])
        desc_label.setWordWrap(True)
        desc_label.setProperty("hintLabel", True)
        body.addWidget(desc_label)

        status_label = QLabel("")
        status_label.setProperty("hintLabel", True)
        body.addWidget(status_label)

        action_row = QHBoxLayout()
        action_row.addStretch(1)
        button = QPushButton("一键安装并进入")
        button.setProperty("primaryButton", True)
        button.setCursor(Qt.PointingHandCursor)
        button.clicked.connect(
            lambda checked=False, sid=server["id"]: self._on_card_clicked(sid))
        action_row.addWidget(button)
        body.addLayout(action_row)

        self._card_widgets[server["id"]] = {
            "button": button,
            "status": status_label,
        }
        return card

    # ------------------------------------------------------------------ #
    # 模式切换
    # ------------------------------------------------------------------ #
    def _select_mode(self, mode: str):
        if self._busy:
            return
        self._mode = mode
        self._apply_mode_buttons()

    def _apply_mode_buttons(self):
        for mode, button in self._mode_buttons.items():
            button.setProperty("modeActive", mode == self._mode)
            button.style().unpolish(button)
            button.style().polish(button)

    # ------------------------------------------------------------------ #
    # 已安装状态
    # ------------------------------------------------------------------ #
    def refresh_installed_states(self):
        installed = game_dirs.is_version_installed(R.INSTANCE_ID)
        for widgets in self._card_widgets.values():
            button = widgets["button"]
            if installed:
                button.setText("启动并翻译")
                widgets["status"].setText(
                    "统一实例已就绪：Minecraft " + R.TARGET_MC_VERSION + " + Fabric")
            else:
                button.setText("一键安装并进入")
                widgets["status"].setText("")

    # ------------------------------------------------------------------ #
    # 入口：提醒 → 部署 → 启动
    # ------------------------------------------------------------------ #
    def _on_card_clicked(self, server_id: str):
        if self._busy:
            return
        server = R.get_server(server_id)
        if server is None:
            return
        if not self._confirm_warning():
            return

        self._current_server = server
        self._set_busy(True)

        if game_dirs.is_version_installed(R.INSTANCE_ID):
            self._run_post_install()
        else:
            self._start_version_download()

    def _confirm_warning(self) -> bool:
        if self._mode == R.MODE_CLOUD:
            title, text = R.CLOUD_WARNING_TITLE, R.CLOUD_WARNING_TEXT
        else:
            title, text = R.LOCAL_WARNING_TITLE, R.LOCAL_WARNING_TEXT

        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(text)
        box.setIcon(QMessageBox.Icon.Warning)
        confirm = box.addButton("确认继续", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(confirm)
        box.exec()
        return box.clickedButton() is confirm

    def _set_busy(self, busy: bool):
        self._busy = busy
        for mode_button in self._mode_buttons.values():
            mode_button.setEnabled(not busy)
        for widgets in self._card_widgets.values():
            widgets["button"].setEnabled(not busy)

    # ------------------------------------------------------------------ #
    # 阶段 A：版本下载
    # ------------------------------------------------------------------ #
    def _start_version_download(self):
        self._panel = DownloadPanel(self)
        self._panel.cancelRequested.connect(self._cancel_version_download)
        self._panel.start(R.INSTANCE_ID)

        worker = VersionDownloadWorker(
            R.TARGET_MC_VERSION, R.INSTANCE_ID,
            loader=R.LOADER_KIND, parent=self)
        worker.progress.connect(self._panel.update_progress)
        worker.stepChanged.connect(self._panel.set_step)
        worker.succeeded.connect(self._on_version_downloaded)
        worker.failed.connect(self._on_version_failed)
        worker.cancelled.connect(self._on_version_cancelled)
        self._download_worker = worker
        worker.start()

    def _cancel_version_download(self):
        if self._download_worker is not None and self._download_worker.isRunning():
            self._download_worker.requestInterruption()

    def _on_version_downloaded(self, payload):
        self._download_worker = None
        if self._panel is not None:
            self._panel.mark_success(R.INSTANCE_ID)
        self._run_post_install()

    def _on_version_failed(self, reason: str):
        self._download_worker = None
        if self._panel is not None:
            self._panel.mark_failed(reason)
        self._set_busy(False)

    def _on_version_cancelled(self):
        self._download_worker = None
        if self._panel is not None:
            self._panel.mark_cancelled()
        self._set_busy(False)

    # ------------------------------------------------------------------ #
    # 阶段 B：后处理 + 网关
    # ------------------------------------------------------------------ #
    def _run_post_install(self):
        self._gateway = RealtimeGateway(mode=self._mode)
        if self._mode == R.MODE_CLOUD:
            self._gateway.set_provider_store(ProviderStore())

        phases = [
            "下载 Fabric API",
            "安装实时翻译 Mod",
            "写入多人服务器列表",
            "启动翻译引擎",
        ]
        self._progress = TaskProgressDialog("正在准备服务器", phases, self)
        # 后处理为串行同步步骤，不提供中途取消，避免留下半成品状态。
        self._progress.hide_cancel()

        thread = _PostInstallThread(
            R.INSTANCE_ID, self._current_server, self._gateway, self)
        thread.phase.connect(self._progress.mark_phase_running)
        thread.succeeded.connect(self._on_post_done)
        thread.failed.connect(self._on_post_failed)
        self._post_thread = thread
        thread.start()
        self._progress.exec()

    def _on_post_done(self, result):
        self._post_thread = None
        self._progress.finish_success()
        self._progress.accept()
        self._launch_game()

    def _on_post_failed(self, reason: str):
        self._post_thread = None
        self._progress.reject()
        self._stop_gateway()
        QMessageBox.warning(self, "服务器准备失败", reason or "未知错误。")
        self._set_busy(False)

    # ------------------------------------------------------------------ #
    # 阶段 C：启动游戏
    # ------------------------------------------------------------------ #
    def _launch_game(self):
        profile_path = game_dirs.version_json_path(R.INSTANCE_ID)
        try:
            import json
            with open(profile_path, "r", encoding="utf-8") as handle:
                profile = json.load(handle)
        except Exception:
            QMessageBox.warning(self, "启动失败", "该版本文件损坏，请重新下载该版本。")
            self._stop_gateway()
            self._set_busy(False)
            return

        selection = java_runtime.select_java(profile, self._config.java_path)
        if selection.get("status") != "ready":
            QMessageBox.warning(
                self, "缺少 Java 运行环境",
                "Minecraft " + R.TARGET_MC_VERSION + " 需要 Java 21。"
                "请在设置页安装对应 Java 后再启动。")
            self._stop_gateway()
            self._set_busy(False)
            return

        self._progress = TaskProgressDialog("正在启动游戏", ["启动游戏"], self)
        self._progress.hide_cancel()

        launch_cfg = VersionLaunchConfig(self._config, R.INSTANCE_ID)
        worker = LaunchWorker(
            R.INSTANCE_ID, self._session, launch_cfg, self,
            preset_java_path=str(selection["path"]))
        worker.phase.connect(self._on_launch_phase)
        worker.succeeded.connect(self._on_launch_succeeded)
        worker.failed.connect(self._on_launch_failed)
        self._launch_worker = worker
        worker.start()
        self._progress.exec()

    def _on_launch_phase(self, percent: int, text: str):
        if self._progress is not None:
            self._progress.set_progress(float(percent))

    def _on_launch_succeeded(self, process):
        self._launch_worker = None
        if self._progress is not None:
            self._progress.finish_success()
            self._progress.accept()

        self._config.launch_count = self._config.launch_count + 1
        self._config.save()

        self._set_busy(False)
        self.refresh_installed_states()

        # 游戏退出后停止翻译网关，释放本地模型占用的内存。
        self._watch_thread = _GameWatchThread(process, self)
        self._watch_thread.exited.connect(self._on_game_exited)
        self._watch_thread.start()

    def _on_launch_failed(self, reason: str):
        self._launch_worker = None
        if self._progress is not None:
            self._progress.reject()
        self._stop_gateway()
        QMessageBox.warning(self, "启动失败", reason)
        self._set_busy(False)

    # ------------------------------------------------------------------ #
    # 网关与生命周期
    # ------------------------------------------------------------------ #
    def _on_game_exited(self):
        self._stop_gateway()

    def _stop_gateway(self):
        if self._gateway is not None:
            try:
                self._gateway.stop()
            except Exception:
                pass
        self._gateway = None

    def shutdown(self):
        """窗口关闭前停止网关，避免后台线程与本地模型进程残留。"""
        self._stop_gateway()
