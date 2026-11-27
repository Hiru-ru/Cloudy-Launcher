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

"""小云 AI 后端：独立程序导入、落盘与进程启停（不含界面控件）。

小云 AI 是独立打包的程序，启动器不内置：用户在「设置 · AI」页导入其可执行文件
（.exe）或发布压缩包（.zip），复制到 ``CLY/ai`` 并记录；版本设置页的「AI 翻译」
据此拉起独立程序，通过命令行传入该版本目录、资源包输出目录与当前主题。进程枚举与
整树终止复用 :mod:`pet_controller` 的通用工具，不重复实现。
"""
import os
import shutil
import subprocess
import sys
import time
import uuid
import zipfile

from .resources import data_dir
from .pet_controller import kill_process_tree, running_pet_pids

AI_DIR_NAME = "ai"
AI_EXE_NAME = "小云AI.exe"
APP_EXTS = (".exe", ".zip")


def ai_dir() -> str:
    """小云 AI 程序目录（``CLY/ai``）。"""
    path = os.path.join(data_dir(), AI_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def imported_ai_path() -> str:
    """导入后小云 AI exe 的固定落盘路径。"""
    return os.path.join(ai_dir(), AI_EXE_NAME)


def is_ai_imported() -> bool:
    """是否已导入小云 AI 程序。"""
    return os.path.isfile(imported_ai_path())


# ---------------------------------------------------------------------------
# 分级程序（一 / 二 / 三级各一个 exe，互不覆盖）
# ---------------------------------------------------------------------------
def grade_exe_name(grade: str) -> str:
    """某等级小云 AI 落盘文件名，如「小云AI-一级.exe」。"""
    return "小云AI-%s.exe" % grade


def grade_ai_path(grade: str) -> str:
    """某等级小云 AI exe 的固定落盘路径。"""
    return os.path.join(ai_dir(), grade_exe_name(grade))


def is_grade_imported(grade: str) -> bool:
    """某等级小云 AI 是否已导入。"""
    return os.path.isfile(grade_ai_path(grade))


# 分块导入的单次读取大小：8MB 兼顾 U 盘吞吐与取消响应速度。
DEFAULT_IMPORT_CHUNK = 8 * 1024 * 1024
# 导入落盘前的临时文件后缀，全部写完才原子改名，避免半成品被当成已导入。
PART_SUFFIX = ".part"


class GradeImportCancelled(InterruptedError):
    """用户在导入过程中取消；半成品临时文件已清理。"""


def import_grade_app(grade: str, src: str, should_cancel=None,
                     on_progress=None,
                     chunk_size: int = DEFAULT_IMPORT_CHUNK) -> str:
    """把用户选择的等级程序（exe/zip）分块导入该等级固定路径，返回落盘路径。

    全程分块读写：``on_progress(done, total)`` 回传字节进度，``should_cancel()``
    返回真即中断并抛 :class:`GradeImportCancelled`。先写 ``<dst>.part`` 临时文件，
    全部成功后 ``os.replace`` 原子改名；取消或失败时清理临时文件，不会留下被误判为
    已导入的半成品。
    """
    dst = grade_ai_path(grade)
    part = dst + PART_SUFFIX
    # 先准备临时写入路径：残留 .part 被占用（杀毒/上次取消未释放）时换唯一文件名，
    # 避免 open 固定路径直接 Permission denied。
    write_part = _reserve_part_path(part)
    ext = os.path.splitext(src)[1].lower()
    if ext == ".exe":
        total = os.path.getsize(src)
        with open(src, "rb") as src_f:
            _stream_to_part(
                src_f, write_part, total, should_cancel, on_progress, chunk_size)
    elif ext == ".zip":
        gguf_dst = os.path.splitext(dst)[0] + ".gguf"
        total = _stream_grade_zip(
            src, write_part, gguf_dst, should_cancel, on_progress, chunk_size)
    else:
        raise ValueError("仅支持导入小云 AI .exe 程序或其 .zip 压缩包。")
    # 原子改名前再复查一次：若此时已请求取消，绝不能把成品落盘，
    # 清理临时文件并按取消处理，避免出现「文件已落盘但配置未更新」的孤儿。
    if should_cancel is not None and should_cancel():
        _safe_remove(write_part)
        raise GradeImportCancelled("已取消导入。")
    _atomic_replace(write_part, dst)
    if on_progress is not None:
        on_progress(total, total)
    return dst


def _stream_to_part(src_f, part: str, total: int, should_cancel,
                    on_progress, chunk_size: int) -> int:
    """从打开的源文件分块写到临时文件；取消/失败即清理并向上抛异常。

    源文件若正被其它进程写入（如尚未复制完），用 fstat 动态刷新总大小，并在
    read 暂时返回空时复查文件是否仍在增长，避免出现 done > total、百分比错误。
    """
    done = 0
    can_stat = _current_file_size(src_f) is not None
    eff_total = total
    out_f = _open_for_write(part)
    ok = False
    try:
        idle_checks = 0
        while True:
            if should_cancel is not None and should_cancel():
                raise GradeImportCancelled("已取消导入。")
            chunk = src_f.read(chunk_size)
            if not chunk:
                # 本地文件读取可能在写入端尚未关闭时先到达临时 EOF。
                if can_stat:
                    cur = _current_file_size(src_f)
                    if cur is not None and cur > eff_total:
                        eff_total = cur
                        idle_checks = 0
                        continue
                    # 连续两次大小不变才认定真正结束，期间可被取消。
                    idle_checks += 1
                    if idle_checks < 2:
                        time.sleep(0.1)
                        continue
                break
            idle_checks = 0
            out_f.write(chunk)
            done += len(chunk)
            if can_stat:
                cur = _current_file_size(src_f)
                if cur is not None:
                    eff_total = cur
            if on_progress is not None:
                on_progress(done, max(eff_total, done))
        out_f.flush()
        ok = True
    finally:
        out_f.close()
        if not ok:
            _safe_remove(part)
    return done


def _find_gguf_member(zf):
    """在压缩包中找到第一个安全的 .gguf 模型条目（跳过路径穿越与目录）。"""
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name.endswith("/") or not name.lower().endswith(".gguf"):
            continue
        if os.path.isabs(name) or ".." in name.split("/"):
            continue
        return info
    return None


def _stream_member(zf, member, out_path, state, total, should_cancel,
                   on_progress, chunk_size) -> None:
    """把 zip 内某个成员分块写到目标，累计到共享 state 并回传聚合进度。"""
    with zf.open(member) as src_f, open(out_path, "wb") as out_f:
        while True:
            if should_cancel is not None and should_cancel():
                raise GradeImportCancelled("已取消导入。")
            chunk = src_f.read(chunk_size)
            if not chunk:
                break
            out_f.write(chunk)
            state["done"] += len(chunk)
            if on_progress is not None:
                on_progress(state["done"], total)
        out_f.flush()


def _stream_grade_zip(src: str, exe_part: str, gguf_dst: str,
                      should_cancel, on_progress, chunk_size) -> int:
    """从分级压缩包解出 exe（必含）与外部 .gguf（一级含，二/三级可无）。

    两类成员的字节数合并为总进度；gguf 先写 .part 再原子改名，取消或失败时清理
    半成品，避免出现 exe 已就位但模型缺失的半导入状态。
    """
    with zipfile.ZipFile(src) as zf:
        exe_member = _find_exe_member(zf)
        if exe_member is None:
            raise ValueError("压缩包内未找到小云 AI 可执行文件（.exe）。")
        gguf_member = _find_gguf_member(zf)
        total = int(exe_member.file_size) + (
            int(gguf_member.file_size) if gguf_member else 0)
        state = {"done": 0}
        gguf_part = gguf_dst + PART_SUFFIX
        try:
            _stream_member(zf, exe_member, exe_part, state, total,
                           should_cancel, on_progress, chunk_size)
            if gguf_member is not None:
                _stream_member(zf, gguf_member, gguf_part, state, total,
                               should_cancel, on_progress, chunk_size)
                _atomic_replace(gguf_part, gguf_dst)
        except BaseException:
            _safe_remove(gguf_part)
            _safe_remove(exe_part)
            raise
    return total


def _find_exe_member(zf):
    """在压缩包中找到第一个安全的 exe 条目（跳过路径穿越与目录）。"""
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name.endswith("/") or not os.path.basename(name).lower().endswith(".exe"):
            continue
        if os.path.isabs(name) or ".." in name.split("/"):
            continue
        return info
    return None


def _current_file_size(f):
    """尽力获取已打开文件对象的当前大小（fstat）；不支持时返回 None。"""
    try:
        return os.fstat(f.fileno()).st_size
    except Exception:
        return None


def _open_for_write(path: str, attempts: int = 5):
    """带退避重试地打开写文件，应对杀毒/索引服务的短暂锁定。"""
    last_exc = None
    for i in range(attempts):
        try:
            return open(path, "wb")
        except PermissionError as exc:
            last_exc = exc
            time.sleep(0.2 * (i + 1))
    raise last_exc


def _reserve_part_path(part: str) -> str:
    """准备临时写入路径。

    先尝试清理同名残留；若残留被独占锁定（删除失败），改用唯一临时文件名，
    保证后续 open 不会因固定路径被占用而 Permission denied。
    """
    try:
        os.remove(part)
    except FileNotFoundError:
        pass
    except OSError:
        for _ in range(20):
            cand = "%s.%s.tmp" % (part, uuid.uuid4().hex[:8])
            if not os.path.exists(cand):
                return cand
    return part


def _atomic_replace(src: str, dst: str, attempts: int = 5) -> None:
    """带重试的原子改名，处理目标文件被占用/杀毒锁定的情况。"""
    last_exc = None
    for i in range(attempts):
        try:
            os.replace(src, dst)
            return
        except OSError as exc:
            last_exc = exc
            time.sleep(0.2 * (i + 1))
    raise last_exc


def _safe_remove(path: str) -> None:
    """删除文件，忽略不存在或占用导致的 OSError。"""
    try:
        os.remove(path)
    except OSError:
        pass


def remove_grade_app(grade: str) -> None:
    """移除某等级小云 AI；先终止占用该 exe 的进程，再删除 exe 与外部模型。"""
    path = grade_ai_path(grade)
    if not os.path.isfile(path):
        return
    for pid in running_pet_pids(path):
        kill_process_tree(pid)
    if os.path.isfile(path):
        os.remove(path)
    gguf = os.path.splitext(path)[0] + ".gguf"
    if os.path.isfile(gguf):
        os.remove(gguf)


# ---------------------------------------------------------------------------
# 程序导入
# ---------------------------------------------------------------------------
def _import_from_exe(src: str) -> str:
    dst = imported_ai_path()
    shutil.copyfile(src, dst)
    return dst


def _import_from_zip(src: str) -> str:
    """从发布压缩包中找到唯一 exe 解压到固定路径；做 zip-slip 防护。"""
    exe_member = None
    with zipfile.ZipFile(src) as zf:
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if name.endswith("/") or not os.path.basename(name).lower().endswith(".exe"):
                continue
            if os.path.isabs(name) or ".." in name.split("/"):
                continue
            exe_member = info
            break
        if exe_member is None:
            raise ValueError("压缩包内未找到小云 AI 可执行文件（.exe）。")
        dst = imported_ai_path()
        with zf.open(exe_member) as src_f, open(dst, "wb") as out_f:
            shutil.copyfileobj(src_f, out_f)
    return dst


def import_ai_app(src: str) -> str:
    """把用户选择的小云 AI 程序（exe/zip）导入固定路径，返回该路径。"""
    ext = os.path.splitext(src)[1].lower()
    if ext == ".exe":
        return _import_from_exe(src)
    if ext == ".zip":
        return _import_from_zip(src)
    raise ValueError("仅支持导入小云 AI .exe 程序或其 .zip 压缩包。")


def remove_ai_app() -> None:
    """移除已导入的小云 AI 程序；先终止仍占用该 exe 的进程，再删除文件。"""
    path = imported_ai_path()
    if not os.path.isfile(path):
        return
    for pid in running_pet_pids(path):
        kill_process_tree(pid)
    if os.path.isfile(path):
        os.remove(path)


# ---------------------------------------------------------------------------
# 进程启停
# ---------------------------------------------------------------------------
def build_ai_argv(app_path: str, game_dir: str, output_dir: str,
                  theme: str, anchor: tuple | None = None,
                  web_search: bool = False,
                  mc_version: str = "") -> list[str]:
    """构造拉起小云 AI 的命令行；握手标志确保双击无法单跑。

    ``anchor`` 为启动器主窗口的全局几何 ``(x, y, w, h)``，传入后小云 AI 据此把
    卡片居中到启动器正中央。``web_search`` / ``mc_version`` 透传统一联网开关与
    目标版本，决定小云是否拉官方语言文件 / Wiki 术语。
    """
    argv = [app_path, "--from-launcher"]
    if game_dir:
        argv.extend(["--game-dir", game_dir])
    if output_dir:
        argv.extend(["--output-dir", output_dir])
    if theme:
        argv.extend(["--theme", theme])
    if anchor and len(anchor) == 4:
        argv.extend(["--anchor", "%d,%d,%d,%d" % tuple(int(v) for v in anchor)])
    if web_search:
        argv.append("--web-search")
    if mc_version:
        argv.extend(["--mc-version", str(mc_version)])
    return argv


# 跨进程共享启动器几何的文件名（小云进程侧用同名常量，勿单边改名）。
ANCHOR_FILE_NAME = ".launcher_anchor.txt"


def anchor_file_path(output_dir: str) -> str:
    return os.path.join(output_dir or "", ANCHOR_FILE_NAME)


def write_anchor_file(output_dir: str, anchor: tuple) -> None:
    """原子写启动器当前几何，供独立小云进程实时跟随（失败静默，不影响翻译）。"""
    try:
        if output_dir and len(anchor) == 4:
            path = anchor_file_path(output_dir)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write("%d,%d,%d,%d" % tuple(int(v) for v in anchor))
            os.replace(tmp, path)
    except OSError:
        pass


def launch_ai(app_path: str, game_dir: str, output_dir: str,
              theme: str, anchor: tuple | None = None,
              web_search: bool = False,
              mc_version: str = "") -> subprocess.Popen:
    """启动小云 AI 子进程；不显示控制台，独立于启动器事件循环运行。"""
    argv = build_ai_argv(app_path, game_dir, output_dir, theme, anchor,
                         web_search=web_search, mc_version=mc_version)
    return subprocess.Popen(  # noqa: S603（列表参数，无 shell 注入）
        argv,
        executable=argv[0],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        close_fds=True,
    )


def stop_ai(process: subprocess.Popen) -> None:
    """整树终止本次启动的小云 AI 进程（含 onefile 子进程）；已退出则不处理。"""
    if process is None or process.poll() is not None:
        return
    if sys.platform == "win32":
        pid = getattr(process, "pid", None)
        if pid is not None:
            kill_process_tree(pid)
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
