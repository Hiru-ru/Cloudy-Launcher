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

"""本地推理进程：拉起并管理 ``llama-server.exe``（OpenAI 兼容 HTTP）。

llama-server 是 llama.cpp 自带的常驻服务，加载一个 GGUF 模型后在 loopback 暴露
``/v1/chat/completions`` 与 ``/health``。本模块只负责进程生命周期：启动、等待
就绪与整树终止；具体翻译请求由网关经 :class:`CloudTranslator` 以 OpenAI 兼容
方式发起。
"""
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

from . import rt_constants as R
from ..pet_controller import kill_process_tree


class LocalServerError(RuntimeError):
    """本地推理引擎缺失、模型缺失或启动超时。"""


class LocalLlamaServer:
    """管理单个 llama-server 进程（绑定 127.0.0.1，不对外暴露）。"""

    def __init__(self, grade: str = R.DEFAULT_LOCAL_GRADE,
                 host: str = R.LOCAL_LLAMA_HOST,
                 port: int = R.LOCAL_LLAMA_PORT,
                 exe_path: str = "",
                 model_path: str = ""):
        self.grade = grade
        self.host = host
        self.port = int(port)
        self.exe_path = exe_path or R.find_llama_server()
        self.model_path = model_path or R.find_gguf(grade)
        self._process: subprocess.Popen | None = None
        # 上下文长度：实时聊天 / 界面短句为主，2048 兼顾显存与多轮缓存。
        self.ctx_size = 2048

    # ------------------------------------------------------------------
    # 启动
    # ------------------------------------------------------------------
    def start(self) -> None:
        """启动 llama-server 并阻塞等待其健康检查通过。"""
        if self._process is not None and self.poll_ready(0.2):
            return
        if not self.exe_path or not os.path.isfile(self.exe_path):
            raise LocalServerError(
                "未找到 llama-server.exe，请确认本地推理引擎已就位。")
        if not self.model_path or not os.path.isfile(self.model_path):
            raise LocalServerError(
                "未找到「%s」对应的 GGUF 模型，请先导入或在设置中指定。"
                % self.grade)

        argv = [
            self.exe_path,
            "-m", self.model_path,
            "--host", self.host,
            "--port", str(self.port),
            "--ctx-size", str(self.ctx_size),
        ]
        self._process = subprocess.Popen(  # noqa: S603（列表参数，无 shell 注入）
            argv,
            executable=argv[0],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            close_fds=True,
            cwd=os.path.dirname(self.exe_path),
        )
        if not self._wait_ready():
            self.stop()
            raise LocalServerError(
                "本地模型服务在限定时间内未就绪，可能是内存不足或模型加载失败。")

    def _health_url(self) -> str:
        return "http://%s:%d/health" % (self.host, self.port)

    def poll_ready(self, timeout: float = 2.0) -> bool:
        """单次健康探测：返回 200 即视为就绪。"""
        req = urllib.request.Request(self._health_url(), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status == 200
        except (urllib.error.URLError, urllib.error.HTTPError, OSError):
            return False

    def _wait_ready(self) -> bool:
        """轮询健康端点直到就绪或超时；进程提前退出则立即失败。"""
        deadline = time.monotonic() + R.LLAMA_READY_TIMEOUT
        while time.monotonic() < deadline:
            if self._process is not None and self._process.poll() is not None:
                return False
            if self.poll_ready(1.5):
                return True
            time.sleep(0.8)
        return False

    # ------------------------------------------------------------------
    # 停止 / 状态
    # ------------------------------------------------------------------
    def stop(self) -> None:
        """整树终止本次启动的 llama-server（含可能的子进程）。"""
        proc = self._process
        self._process = None
        if proc is None:
            return
        if proc.poll() is None and sys.platform == "win32":
            kill_process_tree(proc.pid)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()

    @property
    def base_url(self) -> str:
        """OpenAI 兼容基础路径（带 /v1 前缀，llama-server 标准挂载点）。"""
        return "http://%s:%d/v1" % (self.host, self.port)

    def is_running(self) -> bool:
        return self._process is not None and self._process.poll() is None
