# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Xiaoyun AI / 小云 AI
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

"""后台工作线程：扫描 → 启动模型 → 多线并行翻译 → 生成资源包。

所有耗时操作放在 QThread 中，通过信号向界面反馈阶段与进度。翻译阶段把待翻译条目
展开后用线程池按 ``worker_lines`` 决定的并行线数并发请求 llama-server（其 slot 数
在启动时对应设置），进度经锁汇总后发出。用户点「取消」时置位标志，工作线程在检查
点安全退出并停止 server，已翻译内容仍写入资源包，未处理 / 失败条目保留英文原文，
不丢数据。
"""
import os
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QThread, Signal

import ai_constants as C
import self_payload
from ai_server import LlamaServer, ServerError
from ai_translator import Translator, TranslateError
from glossary import Glossary
import book_manual
import jar_scanner
from jar_scanner import BookLangTask, BookTask, LangTask
import loose_scanner
import official_lang
import resourcepack
import wiki_term


def _is_wiki_term(text: str) -> bool:
    """判断核心文本是否适合当 Wiki 页面标题查询：短、无句子标点、非多词长句。"""
    s = text.strip()
    if not s or len(s) > 32:
        return False
    if any(ch in s for ch in ".,;:!?。，；：！？\n\t"):
        return False
    if "  " in s:
        return False
    return True


class AiWorker(QThread):
    phase = Signal(str)
    scan_progress = Signal(int, int, str)
    extract_progress = Signal(int, int)
    translate_progress = Signal(int, int, str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(self, scan_root: str, server_exe: str, model_path: str,
                 output_dir: str, pack_name: str, grade: str | None = None,
                 web_search_enabled: bool = False, mc_version: str = "",
                 parent=None):
        super().__init__(parent)
        self.scan_root = scan_root
        self.server_exe = server_exe
        self.model_path = model_path
        self.output_dir = output_dir
        self.pack_name = pack_name
        # 模型等级（一级 / 二级 / 三级）：决定扫描档位与约束词宽严。
        self.grade = grade
        # 联网开关与目标 MC 版本：开启时合并官方语言文件、Wiki 术语兜底。
        self.web_search_enabled = bool(web_search_enabled)
        self.mc_version = str(mc_version or "")
        self._cancel = False

    def request_cancel(self) -> None:
        self._cancel = True

    def _cancelled(self) -> bool:
        return self._cancel

    def run(self) -> None:
        server = None
        try:
            self.phase.emit("正在扫描模组与资源包…")
            own_pack = os.path.abspath(
                os.path.join(self.output_dir, self.pack_name + ".zip"))
            jar_tasks = jar_scanner.scan_dir(
                self.scan_root,
                progress=lambda d, t, p: self.scan_progress.emit(d, t, p),
                should_cancel=self._cancelled,
                exclude={own_pack},
                grade=self.grade)
            if self._cancelled():
                self.finished_ok.emit({"cancelled": True, "reason": "已取消扫描"})
                return
            # 散文件强制翻译：FancyMenu / FTB / patchouli / kubejs 写死文本。
            loose_tasks = loose_scanner.scan_instance(
                self.scan_root, grade=self.grade)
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

            n_lines = C.worker_lines(pending)
            # 尾部 payload 模型（可超 4GB）：先流式释放到缓存（仅首次），再交给
            # 推理引擎；释放阶段高亮「加载本地模型」，进度经 extract_progress 反馈。
            if self_payload.has_payload():
                self.phase.emit("正在释放内置模型（首次运行，约需几十秒）…")
                resolved = self_payload.ensure_model(
                    progress=lambda d, t: self.extract_progress.emit(d, t),
                    should_cancel=self._cancelled)
                if self._cancelled() or not resolved:
                    self.finished_ok.emit(
                        {"cancelled": True, "reason": "已取消"})
                    return
                self.model_path = resolved
            self.phase.emit("正在加载本地模型（首次约需几秒）…")
            server = LlamaServer(self.server_exe, self.model_path,
                                 n_parallel=n_lines)
            server.start()
            if self._cancelled():
                self.finished_ok.emit({"cancelled": True, "reason": "已取消"})
                return

            # 展开全部待翻译单元：(task 索引, key, 英文)。
            units = []
            for ti, task in enumerate(tasks):
                for key, en in task.to_translate.items():
                    units.append((ti, key, en))

            translator = Translator(server.base_url)
            glossary = Glossary()
            if self.web_search_enabled and self.mc_version:
                # 联网拉官方简体中文并入术语表（失败返回空字典，安全降级）。
                official = official_lang.load_official_zh(self.mc_version)
                glossary.merge_official(official)
            results: list[dict] = [dict() for _ in tasks]
            lock = threading.Lock()
            state = {"done": 0}

            def work(unit):
                ti, key, en = unit
                # 已取消：未开始的单元直接跳过，不写结果、不计数、不刷新进度，
                # 避免取消后进度被快速推到 100% 并算出异常速度。
                if self._cancelled():
                    return
                # 术语表优先：命中官方译名直接采用，不请求模型；未命中再交给 AI。
                zh = glossary.lookup(key, en)
                if not zh:
                    # 保留前导/尾随空白（手册段落常以 \n 开头），只把核心交给模型。
                    lead, core, trail = book_manual.split_whitespace(en)
                    # 联网 Wiki 兜底：仅短词条（专有名词/物品名）查官方中文译名，
                    # 长句、含标点的描述不查，避免把整句当成页面标题。
                    if self.web_search_enabled and _is_wiki_term(core):
                        wiki_zh = wiki_term.lookup_zh(core)
                        if wiki_zh:
                            zh = lead + wiki_zh + trail
                    if not zh:
                        try:
                            zh = lead + translator.translate_one(core) + trail
                        except TranslateError:
                            # 单条失败保留英文：不写入译文，最终游戏回退英文原文。
                            zh = None
                # 翻译期间被取消：丢弃这条结果。
                if self._cancelled():
                    return
                if zh:
                    results[ti][key] = zh
                with lock:
                    state["done"] += 1
                    done = state["done"]
                self.translate_progress.emit(done, pending, key)

            self.phase.emit("正在并行翻译（%d 条翻译线）…" % n_lines)
            with ThreadPoolExecutor(max_workers=n_lines) as pool:
                list(pool.map(work, units))

            jar_items = [(jar_tasks[ti], results[ti]) for ti in range(n_jar)
                         if results[ti]]
            loose_items = [(loose_tasks[li], results[n_jar + li])
                           for li in range(len(loose_tasks))
                           if results[n_jar + li]]
            if not jar_items and not loose_items:
                self.finished_ok.emit({"cancelled": True, "reason": "已取消翻译"})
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
                    pack_dir, os.path.join(self.output_dir, self.pack_name + ".zip"))
            translated_count = sum(len(z) for _t, z in jar_items)
            ns_count = len({t.namespace for t, _ in jar_items
                            if isinstance(t, LangTask)})
            book_count = sum(1 for t, _ in jar_items
                             if isinstance(t, (BookTask, BookLangTask)))
            self.finished_ok.emit({
                "cancelled": self._cancelled(),
                "pack_dir": pack_dir,
                "zip_path": zip_path,
                "jars": len({t.jar_path for t, _ in jar_items}),
                "namespaces": ns_count,
                "book_pages": book_count,
                "translated": translated_count,
                "loose_files": len(loose_items),
                "loose_segments": loose_segments,
                "lines": n_lines,
                "disclaimer": C.TRANSLATION_DISCLAIMER,
            })
        except ServerError as e:
            self.failed.emit(str(e))
        except Exception:  # noqa: BLE001（兜底，把异常送回界面，避免线程静默崩溃）
            self.failed.emit("发生未预期错误：\n" + traceback.format_exc())
        finally:
            if server is not None:
                server.stop()
