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

"""通用备份与回滚引擎（纯标准库）。

改动文件前，先经 :class:`BackupSession` 把原文件原样复制到
``CLY/backups/<时间戳>/`` 下，保留盘符与目录结构，并把原始绝对路径、大小、SHA256
写入 ``manifest.json``。回滚时按清单把每个文件还原到原路径（自动重建父目录）。

设计要点：
- 备份只做加法：同一文件在同一会话内只备份一次原始版本（幂等），不覆盖已备份内容；
- 路径全部规范化，备份目录自身永远排除，杜绝递归备份；
- 清单先写临时文件再原子替换，避免半成品清单；
- 不跟随符号链接，避免把链接指向的外部数据卷进来。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time

from .resources import data_dir

BACKUPS_DIR_NAME = "backups"
MANIFEST_NAME = "manifest.json"
_HASH_CHUNK = 1024 * 1024


class BackupError(RuntimeError):
    """备份或回滚无法完成。"""


def backups_root() -> str:
    """备份根目录（``CLY/backups``）。"""
    return os.path.join(data_dir(), BACKUPS_DIR_NAME)


def _sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(_HASH_CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _is_within(path: str, root: str) -> bool:
    """判断 path 是否位于 root 内；不同盘符 / 无法比较时安全返回 False。"""
    try:
        return os.path.commonpath([
            os.path.normpath(os.path.abspath(path)),
            os.path.normpath(os.path.abspath(root)),
        ]) == os.path.normpath(os.path.abspath(root))
    except ValueError:
        # Windows 上不同盘符没有共同前缀，commonpath 会抛 ValueError；
        # 此时路径显然不在备份目录内。
        return False


def _rel_for(abs_path: str) -> str:
    """把绝对路径映射为备份内的安全相对路径，保留盘符与目录结构。

    例如 ``D:\\a\\b.txt`` -> ``D_/a/b.txt``；无盘符的路径归到 ``root_`` 下。
    """
    normalized = os.path.normpath(os.path.abspath(abs_path))
    drive, rest = os.path.splitdrive(normalized)
    drive_token = drive.rstrip(":").strip()
    drive_part = (drive_token + "_") if drive_token else "root_"
    rel = (drive_part + rest).replace(os.sep, "/")
    return rel.lstrip("/")


class BackupSession:
    """一次改动对应的备份会话。"""

    def __init__(self, root: str, session_id: str, label: str = "") -> None:
        self._root = root
        self.id = session_id
        self.label = str(label or "")
        self.path = os.path.join(root, session_id)
        self._manifest_path = os.path.join(self.path, MANIFEST_NAME)
        self._entries: dict[str, dict] = {}
        self._finalized = False
        os.makedirs(self.path, exist_ok=True)

    # ---------- 备份 ----------
    def backup_file(self, abs_path: str) -> str | None:
        """备份单个文件的原始版本，返回备份内相对路径；无需备份时返回 None。

        文件不存在（如本次是新建）、位于备份目录内、或已备份过，都安全跳过。
        """
        if self._finalized:
            raise BackupError("备份会话已结束，不能再加入文件。")
        if not abs_path or not os.path.isfile(abs_path):
            return None
        source = os.path.normpath(os.path.abspath(abs_path))
        # 排除备份目录自身，防止递归。
        if _is_within(source, self._root):
            return None
        if os.path.islink(source):
            # 不跟随符号链接，避免把链接目标的外部数据复制进来。
            return None
        rel = _rel_for(source)
        if rel in self._entries:
            return rel  # 幂等：保留首次备份的原始版本。
        target = os.path.join(self.path, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy2(source, target)
        self._entries[rel] = {
            "orig": source,
            "rel": rel,
            "size": os.path.getsize(target),
            "sha256": _sha256_of(target),
        }
        return rel

    def backup_files(self, paths) -> list[str]:
        done = []
        for path in paths:
            rel = self.backup_file(path)
            if rel:
                done.append(rel)
        return done

    def backup_dir(self, dir_path: str, predicate=None) -> list[str]:
        """备份目录下满足条件的文件（默认全部普通文件）。"""
        if not dir_path or not os.path.isdir(dir_path):
            return []
        base = os.path.normpath(os.path.abspath(dir_path))
        if _is_within(base, self._root):
            return []
        collected: list[str] = []
        for dirpath, dirnames, filenames in os.walk(base):
            # 不进入符号链接目录。
            dirnames[:] = [d for d in dirnames
                           if not os.path.islink(os.path.join(dirpath, d))]
            for name in filenames:
                full = os.path.join(dirpath, name)
                if predicate is not None and not predicate(full):
                    continue
                rel = self.backup_file(full)
                if rel:
                    collected.append(rel)
        return collected

    # ---------- 清单 ----------
    def finalize(self, summary: dict | None = None) -> str:
        """写入清单并结束会话，返回清单路径。"""
        manifest = {
            "id": self.id,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "label": self.label,
            "file_count": len(self._entries),
            "files": [self._entries[key] for key in sorted(self._entries)],
            "summary": summary or {},
        }
        tmp = self._manifest_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(manifest, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, self._manifest_path)
        self._finalized = True
        return self._manifest_path

    # ---------- 回滚 ----------
    def rollback(self) -> dict:
        """把本会话备份的全部文件还原到原路径，返回还原统计。"""
        manifest = self._load_manifest()
        restored, failed = [], []
        for item in manifest.get("files", []):
            source = os.path.join(self.path, item["rel"])
            target = item["orig"]
            try:
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copy2(source, target)
                restored.append(target)
            except OSError as exc:  # 记录失败项，继续还原其余文件。
                failed.append({"path": target, "error": str(exc)})
        return {"restored": restored, "failed": failed,
                "count": len(restored)}

    def _load_manifest(self) -> dict:
        if not os.path.isfile(self._manifest_path):
            raise BackupError("备份清单不存在：%s" % self.id)
        try:
            with open(self._manifest_path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise BackupError("备份清单损坏：%s" % self.id) from exc
        if not isinstance(data, dict):
            raise BackupError("备份清单格式非法：%s" % self.id)
        return data

    def info(self) -> dict:
        return {"id": self.id, "label": self.label,
                "path": self.path, "file_count": len(self._entries),
                "finalized": self._finalized}


class BackupManager:
    """备份会话的创建、列举与回滚入口。"""

    def __init__(self, root: str | None = None) -> None:
        self.root = root or backups_root()
        os.makedirs(self.root, exist_ok=True)

    def create_session(self, label: str = "") -> BackupSession:
        # 时间戳精确到秒；同一秒内冲突则追加序号，保证目录唯一。
        stamp = time.strftime("%Y%m%d-%H%M%S")
        session_id = stamp
        index = 1
        while os.path.exists(os.path.join(self.root, session_id)):
            session_id = "%s-%d" % (stamp, index)
            index += 1
        return BackupSession(self.root, session_id, label)

    def list_sessions(self) -> list[dict]:
        out = []
        for name in sorted(os.listdir(self.root), reverse=True):
            manifest_path = os.path.join(self.root, name, MANIFEST_NAME)
            if not os.path.isfile(manifest_path):
                continue
            try:
                with open(manifest_path, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                out.append({
                    "id": data.get("id", name),
                    "created_at": data.get("created_at", ""),
                    "label": data.get("label", ""),
                    "file_count": data.get("file_count", 0),
                    "path": os.path.join(self.root, name),
                })
            except (OSError, ValueError):
                continue
        return out

    def get_session(self, session_id: str) -> BackupSession:
        path = os.path.join(self.root, session_id)
        if not os.path.isdir(path):
            raise BackupError("备份清单不存在：%s" % session_id)
        return BackupSession(self.root, session_id)

    def rollback(self, session_id: str) -> dict:
        return self.get_session(session_id).rollback()
