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

"""服务器实例部署（版本下载之后的同步后处理）。

版本（1.21.1 + Fabric）本体由现成的 :class:`VersionDownloadWorker` 下载安装；本模块
只负责其后的三件事，全部为可在后台线程直接调用的同步函数：

1. 经 Modrinth 下载与目标版本匹配的 Fabric API（mods 目录）；
2. 把预编译的 CLY 实时翻译 Mod 复制进 mods；
3. 把选中的服务器写入版本目录内 ``servers.dat``（gzip NBT），进游戏即在多人列表可见。

纯标准库 + 既有模块，不引入第三方依赖。
"""
import os
import shutil

from .. import content_install
from .. import game_dirs
from .. import nbt_io as N
from . import rt_constants as R
from ..resources import resource_path

# 预编译翻译 Mod 在打包资源中的相对路径（阶段 4 编译后放入 resources/mods）。
BUNDLED_TRANSLATION_MOD = os.path.join("mods", "cly-realtime-mc1.21.1.jar")
# Modrinth 上 Fabric API 的项目 slug（接口接受 slug）。
FABRIC_API_PROJECT = "fabric-api"


class ServerDeployError(RuntimeError):
    """服务器部署链路统一异常（消息直接用于界面提示）。"""


def mods_dir(alias: str) -> str:
    """版本隔离目录下的 mods 目录绝对路径（不保证已创建）。"""
    return os.path.join(game_dirs.version_dir(alias), "mods")


def install_fabric_api(alias: str, mc_version: str,
                       should_cancel=None, on_progress=None) -> str:
    """下载适配目标版本的 Fabric API 到 mods，返回落盘路径。"""
    result = content_install.download_content(
        FABRIC_API_PROJECT, "mod", alias, mc_version,
        loader=R.LOADER_KIND, overwrite=True,
        should_cancel=should_cancel, on_progress=on_progress,
    )
    return result["path"]


def install_translation_mod(alias: str, src_path: str = "") -> str:
    """把预编译翻译 Mod 复制进 mods，返回落盘路径；资源缺失时抛错。"""
    src = src_path or resource_path(BUNDLED_TRANSLATION_MOD)
    if not os.path.isfile(src):
        raise ServerDeployError(
            "预编译翻译 Mod 尚未就位，请先完成 Java Mod 构建。")
    directory = mods_dir(alias)
    os.makedirs(directory, exist_ok=True)
    dest = os.path.join(directory, "cly-realtime-mc1.21.1.jar")
    if os.path.abspath(src) != os.path.abspath(dest):
        shutil.copyfile(src, dest)
    return dest


def servers_dat_path(alias: str) -> str:
    """版本目录内 servers.dat 的绝对路径。"""
    return os.path.join(game_dirs.version_dir(alias), "servers.dat")


def add_server_to_dat(alias: str, name: str, ip: str) -> str:
    """把服务器加入版本目录 servers.dat；按 ip 去重，返回 servers.dat 路径。

    读出现有列表（缺失 / 损坏按空处理），已含同 ip 的条目只更新名称、不重复追加，
    然后整体 gzip 写回。
    """
    path = servers_dat_path(alias)
    root = N.read_gzip(path)
    servers = root.value.get("servers")
    if not isinstance(servers, N.NbtList):
        servers = N.NbtList()
        root.put("servers", servers)

    existing = None
    for entry in servers.value:
        ip_tag = entry.value.get("ip")
        if ip_tag is not None and str(ip_tag.value).strip() == str(ip).strip():
            existing = entry
            break

    if existing is not None:
        existing.put("name", N.NbtString(name))
    else:
        entry = N.NbtCompound()
        entry.put("name", N.NbtString(name))
        entry.put("ip", N.NbtString(ip))
        entry.put("hideAddress", N.NbtByte(0))
        entry.put("acceptTextures", N.NbtByte(1))
        entry.put("preventsChatReports", N.NbtByte(0))
        servers.value.append(entry)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    N.write_gzip(path, root)
    return path


def post_install(alias: str, server_info: dict,
                 translation_mod_src: str = "",
                 should_cancel=None, on_progress=None) -> dict:
    """版本下载完成后的完整后处理：Fabric API + 翻译 Mod + servers.dat。"""
    if not game_dirs.is_version_installed(alias):
        raise ServerDeployError("版本尚未安装完成，无法执行部署后处理。")
    api_path = install_fabric_api(
        alias, server_info.get("mc_version", R.TARGET_MC_VERSION),
        should_cancel=should_cancel, on_progress=on_progress)
    mod_path = install_translation_mod(alias, translation_mod_src)
    dat_path = add_server_to_dat(
        alias, server_info.get("name", ""), server_info.get("address", ""))
    return {"fabric_api": api_path, "translation_mod": mod_path,
            "servers_dat": dat_path}
