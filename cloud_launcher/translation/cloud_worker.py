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

"""云端 AI 翻译后台线程：扫描 → 大模型翻译 → 生成资源包。

运行在启动器进程内，不启动本地模型 / 引擎，因此没有“加载本地模型”阶段。
翻译用 :class:`ProviderStore` 提供的云端端点，术语表优先、大模型兜底；多线程
并发请求（HTTP 为 IO 等待）。单条失败保留英文、不中断整体。
"""
import os
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QThread, Signal

from . import book_manual
from . import jar_scanner
from . import loose_scanner
from . import resourcepack
from . import tconstants as C
from .cloud_translator import CloudTranslateError, FatalCloudError
from .glossary import Glossary
from .jar_scanner import BookLangTask, BookTask, LangTask


class CloudAiWorker(QThread):
    phase = Signal(str)
    scan_progress = Signal(int, int, str)
    translate_progress = Signal(int, int, str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, scan_root: str, provider_store, output_dir: str,
                 pack_name: str, parent=None):
        super().__init__(parent)
        self.scan_root = scan_root
        self._providers = provider_store
        self.output_dir = output_dir
        self.pack_name = pack_name
        self._cancel = False
        # 致命错误整体中止标志（区别于用户主动取消）：配置级错误时置位并记录原因。
        self._abort = False
        self._abort_reason = ""

    def request_cancel(self) -> None:
        self._cancel = True

    def _cancelled(self) -> bool:
        return self._cancel

    def _trigger_abort(self, reason: str) -> None:
        """配置 / 系统级致命错误：置位中止，让其余工作线程快速停下。"""
        self._abort = True
        if not self._abort_reason:
            self._abort_reason = reason

    def _stopped(self) -> bool:
        """用户取消或致命中止都应让工作线程立即停止。"""
        return self._cancel or self._abort

    def run(self) -> None:
        try:
            self.phase.emit("正在扫描模组与资源包…")
            own_pack = os.path.abspath(
                os.path.join(self.output_dir, self.pack_name + ".zip"))
            jar_tasks = jar_scanner.scan_dir(
                self.scan_root,
                progress=lambda d, t, p: self.scan_progress.emit(d, t, p),
                should_cancel=self._cancelled,
                exclude={own_pack},
                grade=jar_scanner.PROFILE_DEEP)
            if self._cancelled():
                self.finished_ok.emit({"cancelled": True, "reason": "已取消扫描"})
                return
            # 散文件强制翻译：FancyMenu / FTB / patchouli / kubejs 写死文本。
            loose_tasks = loose_scanner.scan_instance(
                self.scan_root, grade=jar_scanner.PROFILE_DEEP)
            jar_pending = jar_scanner.count_pending(jar_tasks)
            loose_pending = sum(len(t.to_translate) for t in loose_tasks)
            pending = jar_pending + loose_pending
            if pending == 0:
                self.finished_ok.emit(
                    {"cancelled": False, "reason": "未发现需要翻译的英文条目"})
                return
            # 统一任务列表：jar 在前、散文件在后，共享同一翻译池与进度计数。
            tasks = jar_tasks + loose_tasks
            n_jar = len(jar_tasks)

            # 云端端点：无本地模型加载过程。构造时若配置非法（坏 Key 等）立即报错。
            try:
                translator = self._providers.build_translator()
            except FatalCloudError as exc:
                self.failed.emit("云端翻译无法启动：\n" + str(exc))
                return
            glossary = Glossary()

            units = []
            for ti, task in enumerate(tasks):
                for key, en in task.to_translate.items():
                    units.append((ti, key, en))

            results: list[dict] = [dict() for _ in tasks]
            lock = threading.Lock()
            # done=已处理（成功+失败），failed=单条偶发失败计数，用于诚实汇报。
            state = {"done": 0, "failed": 0}

            def work(unit):
                ti, key, en = unit
                if self._stopped():
                    return
                # 术语表优先：命中官方译名直接采用，不请求模型；未命中再走云端。
                zh = glossary.lookup(key, en)
                if not zh:
                    lead, core, trail = book_manual.split_whitespace(en)
                    try:
                        zh = lead + translator.translate_one(core) + trail
                    except FatalCloudError as exc:
                        # 致命错误：后续请求不可能成功，立即整体中止并报错，
                        # 不再逐条静默吞掉造成「秒完成」假象。
                        with lock:
                            self._trigger_abort(str(exc))
                        return
                    except CloudTranslateError:
                        # 单条偶发失败保留英文：不写译文，游戏回退英文原文。
                        zh = None
                        with lock:
                            state["failed"] += 1
                if self._stopped():
                    return
                if zh:
                    results[ti][key] = zh
                with lock:
                    state["done"] += 1
                    done = state["done"]
                    self.translate_progress.emit(done, len(units), key)

            self.phase.emit("正在调用大模型翻译（%d 条翻译线）…"
                            % C.CLOUD_WORKERS)
            with ThreadPoolExecutor(max_workers=C.CLOUD_WORKERS) as pool:
                list(pool.map(work, units))

            # 致命中止：把明确原因送到界面，不生成资源包。
            if self._abort:
                self.failed.emit(
                    "云端翻译已中止（0 条成功）：\n" + self._abort_reason
                    + "\n\n请修正配置后重试，本次未生成资源包。")
                return

            jar_items = [(jar_tasks[ti], results[ti]) for ti in range(n_jar)
                         if results[ti]]
            loose_items = [(loose_tasks[li], results[n_jar + li])
                           for li in range(len(loose_tasks))
                           if results[n_jar + li]]
            if not jar_items and not loose_items:
                if self._cancelled():
                    self.finished_ok.emit(
                        {"cancelled": True, "reason": "已取消翻译"})
                else:
                    # 非取消却 0 条成功：诚实报失败，绝不显示「翻译成功」。
                    self.failed.emit(
                        "没有任何条目翻译成功（成功 0 条、失败 %d 条）。\n"
                        "请检查网络、API Key 与所选模型后重试，本次未生成资源包。"
                        % state["failed"])
                return

            # 散文件就地写回：首次备份到实例 cly_backup/loose，不覆盖首份备份。
            backup_root = os.path.join(self.scan_root,
                                       loose_scanner.BACKUP_DIRNAME)
            loose_segments = 0
            for task, zh in loose_items:
                task.write_back(zh, backup_root)
                loose_segments += len(zh)

            pack_dir = ""
            zip_path = ""
            if jar_items:
                self.phase.emit("正在生成汉化资源包…")
                pack_dir = os.path.join(self.output_dir, self.pack_name)
                resourcepack.build_pack(pack_dir, jar_items,
                                        version_dir=self.scan_root)
                zip_path = resourcepack.zip_pack(
                    pack_dir, os.path.join(self.output_dir,
                                           self.pack_name + ".zip"))
            translated_count = sum(len(z) for _t, z in jar_items)
            self.finished_ok.emit({
                "cancelled": self._cancelled(),
                "pack_dir": pack_dir,
                "zip_path": zip_path,
                "jars": len({t.jar_path for t, _ in jar_items}),
                "namespaces": len({t.namespace for t, _ in jar_items
                                   if isinstance(t, LangTask)}),
                "book_pages": sum(1 for t, _ in jar_items
                                  if isinstance(t, (BookTask, BookLangTask))),
                "translated": translated_count,
                "loose_files": len(loose_items),
                "loose_segments": loose_segments,
                "failed": state["failed"],
                "lines": C.CLOUD_WORKERS,
                "model": self._providers.selected_model,
            })
        except Exception:  # noqa: BLE001（兜底，把异常送界面，避免线程静默崩溃）
            self.failed.emit("发生未预期错误：\n" + traceback.format_exc())
