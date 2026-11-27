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

"""本机 Java 探测、JVM 启动命令组装与游戏进程拉起。

v1.2.12.0 新增。纯 Python 标准库 ``subprocess`` + ``os`` + ``winreg``（仅 Windows 注册表
只读探测），不引入第三方启动器库。

边界如实说明：

- 探测顺序：PATH 上的 ``java`` → 注册表 JDK 安装记录 → 常见安装目录通配扫描；任一命中即返回。
- 命令组装按合并后版本 profile 的 ``arguments.jvm`` / ``arguments.game``（现代版本）或
  ``minecraftArguments``（老版本）模板替换官方占位变量，拼接 ``-cp`` classpath 与 mainClass。
- 本机未安装 Java 时不伪造启动：返回明确错误码与缺失引导提示，由个人页弹窗告知用户安装。
- Forge / NeoForge 安装器内置的二进制补丁合并（installer processors）需要 Java 执行；本模块
  只负责拉起已下载到位的版本 profile，不代执行安装器处理器。
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import uuid
import winreg

from . import constants as C
from . import game_dirs
from . import version_profile


# --------------------------------------------------------------------------- #
# Java 探测
# --------------------------------------------------------------------------- #
_JAVA_VERSION_PATTERN = re.compile(r'version\s+"?([0-9][0-9A-Za-z._+-]*)"?')


def _parse_java_version(text: str) -> str:
    """从 ``java -version`` 输出中提取版本号；解析失败返回空串。

    v1.3.1.8：旧实现只认以 ``version`` 开头的行，OpenJDK / Adoptium 实际首行是
    ``openjdk version "25.0.4" ...``，永远匹配不到，导致版本号恒为空、Java 主版本
    校验形同虚设。改为在整段输出里找 ``version "x.y.z"`` 片段，兼容 ``java version``、
    ``openjdk version`` 与不带引号的写法。
    """
    match = _JAVA_VERSION_PATTERN.search(text)
    return match.group(1) if match else ""


def _probe_java_executable(executable: str) -> dict | None:
    """用给定可执行路径跑 ``-version``，成功返回 ``{path, version, source}``，失败 ``None``。"""
    try:
        proc = subprocess.run(
            [executable, "-version"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = proc.stdout.decode("utf-8", errors="replace")
        if proc.returncode == 0 or "version" in output.lower():
            return {"path": executable, "version": _parse_java_version(output), "source": "probe"}
    except (OSError, subprocess.SubprocessError, TimeoutError):
        return None
    return None


_HIVE_ALIASES = {
    "HKLM": winreg.HKEY_LOCAL_MACHINE,
    "HKEY_LOCAL_MACHINE": winreg.HKEY_LOCAL_MACHINE,
    "HKCU": winreg.HKEY_CURRENT_USER,
    "HKEY_CURRENT_USER": winreg.HKEY_CURRENT_USER,
}


def _registry_java_paths() -> list[str]:
    """只读扫描注册表 JDK 安装记录，返回全部 ``java.exe`` 路径；无权限 / 缺失返回空表。"""
    found: list[str] = []
    for root in C.JAVA_REGISTRY_ROOTS:
        try:
            hive_key, sub = root.split("\\", 1)
            hive = _HIVE_ALIASES.get(hive_key)
            if hive is None:
                continue
            with winreg.OpenKey(hive, sub) as version_key:
                index = 0
                while True:
                    try:
                        sub_name = winreg.EnumKey(version_key, index)
                    except OSError:
                        break
                    index += 1
                    with winreg.OpenKey(version_key, sub_name) as detail:
                        try:
                            install_dir, _ = winreg.QueryValueEx(detail, "JavaHome")
                        except OSError:
                            continue
                        candidate = os.path.join(str(install_dir), "bin", "java.exe")
                        if os.path.isfile(candidate) and candidate not in found:
                            found.append(candidate)
        except (OSError, AttributeError, ValueError, PermissionError):
            continue
    return found


def _expand_env(path: str) -> str:
    """展开 ``%USERPROFILE%`` 等环境变量占位，避免在常量里硬编码用户名。"""
    return os.path.expandvars(str(path))


def _common_dir_java_paths() -> list[str]:
    """扫描常见 JDK 安装目录，返回全部可用 ``java.exe`` 路径；未找到返回空表。"""
    found: list[str] = []
    for base in C.JAVA_SEARCH_DIRS:
        real = _expand_env(base)
        if not os.path.isdir(real):
            continue
        try:
            for entry in sorted(os.listdir(real)):
                candidate = os.path.join(real, entry, "bin", "java.exe")
                if os.path.isfile(candidate) and candidate not in found:
                    found.append(candidate)
        except OSError:
            continue
    return found


def _cache_dir_java_paths() -> list[str]:
    """扫描官方启动器风格的 Java 缓存（子目录名即主版本号，如 17 / 21）。"""
    found: list[str] = []
    for base in C.JAVA_CACHE_DIRS:
        real = _expand_env(base)
        if not os.path.isdir(real):
            continue
        try:
            for entry in sorted(os.listdir(real)):
                candidate = os.path.join(real, entry, "bin", "java.exe")
                if os.path.isfile(candidate) and candidate not in found:
                    found.append(candidate)
        except OSError:
            continue
    return found


def _runtime_dir_java_paths() -> list[str]:
    """扫描云朵自动下载的 Java 运行时目录（``CLY/runtime/java/<主版本>/``）。

    Temurin zip 解压后顶层是带构建号的目录（如 ``jdk8u512-b09-jre``），其下才有
    ``bin/java.exe``，故在每个主版本目录下同时探测本层与下一层，兼容不同打包结构。
    """
    from .resources import data_dir

    root = os.path.join(data_dir(), C.JAVA_RUNTIME_DIR_NAME)
    found: list[str] = []
    if not os.path.isdir(root):
        return found
    try:
        for major_entry in os.listdir(root):
            major_dir = os.path.join(root, major_entry)
            if not os.path.isdir(major_dir):
                continue
            direct = os.path.join(major_dir, "bin", "java.exe")
            if os.path.isfile(direct):
                if direct not in found:
                    found.append(direct)
                continue
            try:
                for inner in os.listdir(major_dir):
                    candidate = os.path.join(major_dir, inner, "bin", "java.exe")
                    if os.path.isfile(candidate) and candidate not in found:
                        found.append(candidate)
            except OSError:
                continue
    except OSError:
        pass
    return found


def list_java() -> list[dict]:
    """列出本机全部可用 Java（PATH → 注册表 → 安装目录 → 缓存 → 云朵运行时），按路径去重。

    每项 ``{"path", "version", "major", "source"}``；无可用 Java 时返回空表。供设置页
    「Java 列表」下拉展示与手动选择，未探测到的异常静默兜底为空表。
    """
    candidates: list[dict] = []

    path_probe = _probe_java_executable(C.JAVA_EXECUTABLE_NAME)
    if path_probe:
        path_probe["source"] = "PATH"
        candidates.append(path_probe)

    sources = (
        ("registry", _registry_java_paths()),
        ("directory", _common_dir_java_paths()),
        ("cache", _cache_dir_java_paths()),
        ("runtime", _runtime_dir_java_paths()),
    )
    for source, paths in sources:
        for candidate in paths:
            probe = _probe_java_executable(candidate)
            if probe:
                probe["source"] = source
                candidates.append(probe)

    seen: set[str] = set()
    result: list[dict] = []
    for item in candidates:
        key = str(item.get("path", "")).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        item["major"] = java_major_version(str(item.get("version") or ""))
        result.append(item)
    return result


def detect_java() -> dict:
    """探测本机可用 Java；返回 ``{"ok", "path", "version", "source"}``，未安装时 ``ok=False``。

    任何探测异常都静默兜底为未安装，不弹窗、不抛到界面线程。
    """
    detected = list_java()
    if detected:
        first = detected[0]
        return {"ok": True, "path": first["path"], "version": first["version"], "source": first["source"]}
    return {"ok": False, "path": "", "version": "", "source": "none"}


def _missing_java(required: int) -> dict:
    """构造“缺失所需 Java”的统一返回。"""
    return {
        "ok": False,
        "status": "missing",
        "path": "",
        "version": "",
        "major": 0,
        "source": "none",
        "required": required,
    }


def select_java(profile: dict, manual_path: str = "") -> dict:
    """按版本 profile 声明的 Java 主版本选择本机最匹配的 Java。

    返回 ``{"ok", "status", "path", "version", "major", "required", "source"}``：

    - ``status="ready"``：找到主版本精确匹配的 Java，可直接启动；
    - ``status="missing"``：本机没有所需主版本，调用方应询问是否自动下载（``required`` 为目标版本）。

    口径：老版本（如 required=8）不用高版本（Java 17/25）硬凑——过新的 JVM 模块 /
    ServiceLoader 严格性会让老的 launchwrapper 兼容服务直接崩，故找不到精确匹配即判缺失、
    触发下载。手动指定路径有效时优先尊重，但主版本不匹配仍按缺失处理。
    """
    required = required_java_major(profile)
    available = list_java()

    manual = str(manual_path or "").strip()
    if manual and os.path.isfile(manual):
        probe = _probe_java_executable(manual)
        if probe:
            major = java_major_version(str(probe.get("version") or ""))
            if not required or major == required:
                return {
                    "ok": True,
                    "status": "ready",
                    "path": probe["path"],
                    "version": probe["version"],
                    "major": major,
                    "source": "manual",
                    "required": required,
                }
            # 手动指定但主版本不匹配：如实判缺失，避免老版本被高版本带崩。
            return _missing_java(required)

    if not required:
        # 老 profile 未声明 javaVersion：退回默认探测（取第一个），保持历史行为。
        if available:
            first = available[0]
            return {
                "ok": True,
                "status": "ready",
                "path": first["path"],
                "version": first["version"],
                "major": first.get("major", 0),
                "source": first["source"],
                "required": 0,
            }
        return _missing_java(0)

    exact = [item for item in available if item.get("major") == required]
    if exact:
        chosen = exact[0]
        return {
            "ok": True,
            "status": "ready",
            "path": chosen["path"],
            "version": chosen["version"],
            "major": chosen["major"],
            "source": chosen["source"],
            "required": required,
        }
    return _missing_java(required)


# --------------------------------------------------------------------------- #
# 离线 UUID（与 Minecraft 离线账号 UUID 口径一致：MD5("OfflinePlayer:" + 昵称)）
# --------------------------------------------------------------------------- #
def offline_uuid(name: str) -> str:
    """离线（盗版）账号 UUID，等价于 Java ``UUID.nameUUIDFromBytes`` 对
    ``"OfflinePlayer:" + 昵称`` 的 MD5 结果：直接在 16 字节摘要上置 version 3 与 IETF variant。"""
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode("utf-8")).digest())
    digest[6] = (digest[6] & 0x0F) | 0x30
    digest[8] = (digest[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(digest)))


# --------------------------------------------------------------------------- #
# 占位变量替换与命令组装
# --------------------------------------------------------------------------- #
# 正常启动时所有可选 feature 均关闭：不启用 demo、不自定义分辨率、不使用 quick play。
_ENABLED_FEATURES = {
    "is_demo_user": False,
    "has_custom_resolution": False,
    "has_quick_plays_support": False,
    "is_quick_play_singleplayer": False,
    "is_quick_play_multiplayer": False,
    "is_quick_play_realms": False,
}

# v1.3.16.0：GC 策略 → JVM 参数；``default`` 不追加任何 GC 旗标，跟随 Java 默认。
_GC_FLAGS = {
    C.GC_G1: ["-XX:+UseG1GC"],
    C.GC_SERIAL: ["-XX:+UseSerialGC"],
    C.GC_CMS: ["-XX:+UseConcMarkSweepGC"],
    C.GC_DEFAULT: [],
}


def _split_args(text: str) -> list[str]:
    """把用户手写的参数字符串按空白拆成参数表；空串返回空表。

    口径：本轮按空白分词，参数值内若带空格需用引号包裹；含引号的进阶解析留待后续版本。
    """
    return [token for token in str(text or "").split() if token]


# 一个开关只对应一个值的模块选项。Forge / Modrinth 的 profile 可能把它们写成
# “一个开关后面跟多个连续值”，而 java 启动器每个开关只消费一个值，多余值会被
# 误当成主类（真机曾报“找不到主类 java.base/java.lang.invoke=…”）。组装前需展开。
_MODULE_ONE_VALUE_OPTIONS = {
    "--add-opens",
    "--add-exports",
    "--add-reads",
    "--patch-module",
}


def _normalize_module_options(jvm_args: list[str]) -> list[str]:
    """把“一个模块开关后跟多个值”展开为“开关 值1 开关 值2 …”。

    仅处理 :data:`_MODULE_ONE_VALUE_OPTIONS` 中的开关；开关后连续的非开关 token
    （不以 ``-`` 开头）都视为该开关的值，逐个补全开关。其余参数原样保留，
    因此 ``-cp`` 等自带值的普通选项不受影响。
    """
    normalized: list[str] = []
    i = 0
    total = len(jvm_args)
    while i < total:
        token = jvm_args[i]
        if token in _MODULE_ONE_VALUE_OPTIONS:
            values: list[str] = []
            j = i + 1
            while j < total and not jvm_args[j].startswith("-"):
                values.append(jvm_args[j])
                j += 1
            if values:
                for value in values:
                    normalized.append(token)
                    normalized.append(value)
                i = j
                continue
        normalized.append(token)
        i += 1
    return normalized


# BootstrapLauncher 用“文件名 startsWith 条目”匹配 ignoreList，命中的 classpath Jar
# 不会被当成独立模块。Forge profile 的 ignoreList 写的是标准命名 ``${version_name}.jar``，
# 但云朵下载的客户端 Jar 固定叫 ``client.jar``，无法命中，会被误建成自动模块 ``client``，
# 与 MinecraftLocator 的 ``minecraft`` 模块重复导出 net.minecraft.server，触发 JPMS
# split-package ResolutionException。组装前需保证实际客户端 Jar 被 ignoreList 覆盖。
_IGNORE_LIST_PREFIX = "-DignoreList="


def _ensure_client_jar_ignored(jvm_args: list[str], client_jar: str | None) -> list[str]:
    """确保实际客户端 Jar 会被 BootstrapLauncher 的 ignoreList 忽略。

    若 ignoreList 中没有任何条目能让客户端 Jar 的文件名 ``startsWith`` 命中（与
    BootstrapLauncher 的匹配口径一致），就把该文件名追加到 ignoreList 末尾。
    没有 ignoreList 参数或找不到客户端 Jar 时原样返回，不影响老版本 / 非 Forge。
    """
    if not client_jar:
        return jvm_args
    client_filename = os.path.basename(client_jar)
    for i, arg in enumerate(jvm_args):
        if not arg.startswith(_IGNORE_LIST_PREFIX):
            continue
        entries = arg[len(_IGNORE_LIST_PREFIX):].split(",")
        already = any(client_filename.startswith(entry) for entry in entries if entry)
        if not already:
            entries.append(client_filename)
            jvm_args[i] = _IGNORE_LIST_PREFIX + ",".join(entries)
        return jvm_args
    return jvm_args


def _memory_args(config) -> list[str]:
    """按内存模式生成 ``-Xmx`` / ``-Xms``：自动用默认值，自定义用配置上限（初始化为一半）。"""
    if getattr(config, "memory_mode", "auto") == "custom":
        mx = getattr(config, "custom_memory_mb", C.DEFAULT_JVM_XMX_MB)
        try:
            mx = max(512, int(mx))
        except (TypeError, ValueError):
            mx = C.DEFAULT_JVM_XMX_MB
        ms = max(256, mx // 2)
        return [f"-Xmx{mx}M", f"-Xms{ms}M"]
    return [f"-Xmx{C.DEFAULT_JVM_XMX_MB}M", f"-Xms{C.DEFAULT_JVM_XMS_MB}M"]


def resolve_game_dir(alias: str, config) -> str:
    """按版本隔离策略解析游戏工作目录。

    本轮仅落地「关闭隔离 → 全局共享 ``.minecraft``」与其余策略「按版本独立目录」；
    按版本类型（可装 Mod / 非正式版）细分隔离目录的规则在后续版本接入。
    """
    if getattr(config, "isolation_mode", C.ISOLATION_ALL) == C.ISOLATION_OFF:
        return game_dirs.minecraft_root()
    return game_dirs.version_dir(alias)


def resolve_java(manual_path: str = "") -> dict:
    """优先使用设置页手动指定的 Java 路径；路径无效或为空时回退自动探测。"""
    manual = str(manual_path or "").strip()
    if manual and os.path.isfile(manual):
        probe = _probe_java_executable(manual)
        if probe:
            probe["source"] = "manual"
            probe["ok"] = True
            return probe
    return detect_java()


def _os_matches(os_block: dict) -> bool:
    """判断规则的 os 条件是否命中当前 Windows 64 位系统。"""
    name = os_block.get("name")
    if name and name != "windows":
        return False
    arch = str(os_block.get("arch") or "").lower()
    if arch:
        # 规则里 x86 表示 32 位；当前为 64 位，x86-only 规则不命中。
        if arch == "x86":
            return False
        if arch not in ("x86_64", "amd64", "x64"):
            return False
    return True


def _features_matches(rule: dict) -> bool:
    """判断规则的 features 条件是否满足；正常启动这些 feature 全部为关闭。"""
    features = rule.get("features")
    if not features:
        return True
    return all(
        bool(_ENABLED_FEATURES.get(key, False)) == bool(required)
        for key, required in features.items()
    )


def _rule_allows(block: dict) -> bool:
    """按官方启动器语义评估参数块规则：顺序处理 allow/disallow，同时校验 os 与 features。

    每条规则先判断是否适用于当前系统（os 命中、features 满足），适用时 allow 置 True、
    disallow 置 False，不适用则不改变结论。
    """
    rules = block.get("rules")
    if not rules:
        return True
    allowed = False
    for rule in rules:
        if not _os_matches(rule.get("os") or {}):
            continue
        if not _features_matches(rule):
            continue
        if str(rule.get("action") or "allow") == "disallow":
            allowed = False
        else:
            allowed = True
    return allowed


def _build_variables(profile: dict, alias: str, session, config) -> dict:
    """构造启动占位变量表；离线 / 正版字段分别取会话与配置。"""
    mc_version = str(profile.get("id") or alias)
    is_ms = bool(getattr(session, "is_microsoft", False))
    player_name = getattr(session, "name", "") if is_ms else config.player_name
    player_name = player_name or config.player_name
    player_uuid = getattr(session, "uuid", "") if is_ms else offline_uuid(player_name)
    access_token = getattr(session, "mc_access_token", "") if is_ms else "0"
    assets_root = game_dirs.assets_root()
    asset_index = profile.get("assetIndex") or {}
    assets_index_name = str(asset_index.get("id") or profile.get("assets") or "legacy")
    return {
        "auth_player_name": player_name,
        "version_name": alias,
        "game_directory": resolve_game_dir(alias, config),
        "assets_root": assets_root,
        "assets_index_name": assets_index_name,
        "auth_uuid": player_uuid,
        "auth_access_token": access_token,
        "clientid": "",
        "auth_xuid": "",
        "version_type": str(profile.get("type") or "release"),
        "user_type": "msa" if is_ms else "legacy",
        "resolution_width": "854",
        "resolution_height": "480",
        "natives_directory": game_dirs.find_natives_dir(alias),
        "launcher_name": C.APP_UA_NAME,
        "launcher_version": C.APP_VERSION,
        "classpath_separator": os.pathsep,
        "library_directory": game_dirs.libraries_dir(alias),
        "user_properties": "{}",
        "quickPlayPath": "",
        "quickPlaySingleplayer": "",
        "quickPlayMultiplayer": "",
        "quickPlayRealms": "",
    }


def _substitute(token: str, variables: dict) -> str:
    """替换 ``${variable}`` 占位；未识别变量保留原样，避免误删官方后续新增参数。"""
    for key, value in variables.items():
        token = token.replace(f"${{{key}}}", str(value))
    return token


def _lib_coord_key(lib: dict) -> str:
    """Maven 坐标归并键：``group:artifact``；带 classifier 时含 classifier。

    用于 classpath 同 artifact 多版本去重（如 vanilla 继承的 log4j 2.8.1 与 Forge
    引入的 log4j 2.15.0）。无法解析坐标时返回空串，调用方退回以文件路径为键，避免误合并。
    """
    parts = str(lib.get("name") or "").split(":")
    if len(parts) >= 4:
        # group:artifact:version:classifier：natives 等同 artifact 不同 classifier 需保留。
        return parts[0].strip() + ":" + parts[1].strip() + ":" + parts[3].strip()
    if len(parts) >= 2:
        return parts[0].strip() + ":" + parts[1].strip()
    return ""


def _collect_classpath(profile: dict, alias: str) -> list[str]:
    """收集 classpath：profile libraries 本地存在的 jar + 客户端 Jar + 显式本地 loader Jar。

    v1.3.1.8：两个真机致命坑都按外部启动器口径补齐——
    - 依赖库既可能在版本隔离目录 ``versions/<别名>/libraries``（云朵下载），也可能在
      全局 ``.minecraft/libraries``（PCL2 / 官方启动器放入的标准版本），两处都要查；
    - 客户端 Jar 兼容云朵的 ``client.jar`` 与标准 MC 的 ``<别名>.jar`` 两种命名。
    旧实现只认版本目录内 ``client.jar`` 且只查版本内 libraries，外部版本 classpath
    里既没有主 jar 也没有库，JVM 直接报 ClassNotFoundException: net.minecraft.client.main.Main。

    v1.4.5.0：修复同 artifact 多版本同时进 classpath 导致的 NoSuchMethodError。
    vanilla 继承的旧库（如 log4j 2.8.1）与加载器引入的新库（如 log4j 2.15.0）GAV
    版本不同、按完整 name 去重时不会被合并，两个 jar 都进 classpath，JVM 优先加载
    排在前面的旧版本类，与 modlauncher 期望的 API 不匹配。这里按 ``group:artifact``
    归并，profile 中后出现的版本覆盖先出现的，并把保留条目移到其最后声明位置。
    """
    order: list[str] = []
    chosen: dict[str, str] = {}

    def _absorb(key: str, path: str) -> None:
        if key in chosen:
            order.remove(key)
        order.append(key)
        chosen[key] = path

    for lib in profile.get("libraries") or []:
        if not _rule_allows(lib):
            continue
        explicit = lib.get("_local_jar")
        path = ""
        if explicit and os.path.isfile(str(explicit)):
            path = str(explicit)
        else:
            found = game_dirs.find_library(alias, version_profile.library_relative_path(lib))
            if found:
                path = found
        if not path:
            continue
        key = _lib_coord_key(lib) or ("path:" + os.path.normcase(path))
        _absorb(key, path)

    client = game_dirs.find_client_jar(alias)
    if client:
        # 客户端主 Jar 用独立键，不与依赖库冲突，保持在 classpath 末尾。
        _absorb("__client__", client)
    return [chosen[k] for k in order]


def build_launch_command(profile: dict, alias: str, session, config,
                         java_path: str) -> list[str]:
    """按合并后 profile 组装完整 JVM + 游戏参数命令行（不含工作目录）。"""
    variables = _build_variables(profile, alias, session, config)
    jvm_args: list[str] = []
    game_args: list[str] = []

    # ---- 现代版本 arguments 分段 ----
    arguments = profile.get("arguments") or {}
    for item in arguments.get("jvm") or []:
        if isinstance(item, dict):
            if not _rule_allows(item):
                continue
            value = item.get("value")
            pieces = [value] if isinstance(value, str) else list(value or [])
        else:
            pieces = [item]
        for piece in pieces:
            jvm_args.append(_substitute(str(piece), variables))

    for item in arguments.get("game") or []:
        if isinstance(item, dict):
            if not _rule_allows(item):
                continue
            value = item.get("value")
            pieces = [value] if isinstance(value, str) else list(value or [])
        else:
            pieces = [item]
        for piece in pieces:
            game_args.append(_substitute(str(piece), variables))

    # ---- 老版本 minecraftArguments 模板字符串 ----
    legacy_template = str(profile.get("minecraftArguments") or "").strip()
    if legacy_template and not game_args:
        for token in legacy_template.split():
            game_args.append(_substitute(token, variables))

    classpath = _collect_classpath(profile, alias)
    # classpath 占位（部分 loader profile 的 jvm 参数里写了 ${classpath}）。
    classpath_value = os.pathsep.join(classpath)
    variables["classpath"] = classpath_value
    jvm_args = [_substitute(arg, variables) for arg in jvm_args]

    main_class = str(profile.get("mainClass") or "net.minecraft.client.main.Main")

    # ---- v1.3.16.0：内存 / GC / 用户自定义参数 ----
    # 先剔除 profile 自带的 -Xmx/-Xms，再按配置注入内存，避免重复开关。
    jvm_args = [arg for arg in jvm_args if not arg.startswith("-Xmx") and not arg.startswith("-Xms")]
    jvm_args = _memory_args(config) + jvm_args
    jvm_args.extend(_GC_FLAGS.get(getattr(config, "gc_mode", C.GC_DEFAULT_KEY), []))
    jvm_args.extend(_split_args(getattr(config, "jvm_args", "")))
    game_args.extend(_split_args(getattr(config, "game_args", "")))

    # 保证实际客户端 Jar 被 BootstrapLauncher 的 ignoreList 忽略：云朵的 client.jar
    # 与 profile ignoreList 里写的版本名.jar 不匹配，不补会被误建成独立模块触发 split-package。
    jvm_args = _ensure_client_jar_ignored(jvm_args, game_dirs.find_client_jar(alias))

    # 模块开关多值展开：避免一个 --add-opens/--add-exports 带多个值时，
    # 多余值被 java 误当成主类而启动失败。
    jvm_args = _normalize_module_options(jvm_args)

    command: list[str] = [java_path]
    command.extend(jvm_args)
    # 现代官方版本 JSON 的 jvm 参数里已经自带 `-cp ${classpath}`，此处只补主类；
    # 只有 profile 没自带 -cp 时才补完整 `-cp <classpath> <主类>`，避免命令行出现两段 -cp。
    has_classpath_option = any(
        arg == "-cp" or arg == "-classpath" or arg.startswith("-cp")
        for arg in jvm_args
    )
    if has_classpath_option:
        command.append(main_class)
    else:
        command.extend(["-cp", classpath_value, main_class])
    command.extend(game_args)
    return command


def required_java_major(profile: dict) -> int:
    """版本 profile 声明的 Java 主版本要求（``javaVersion.majorVersion``）；未声明返回 0。"""
    block = profile.get("javaVersion") or {}
    try:
        return int(block.get("majorVersion") or 0)
    except (TypeError, ValueError):
        return 0


def java_major_version(version_text: str) -> int:
    """把 ``java -version`` 的版本串换算成主版本号。

    兼容两种写法：``1.8.0_202`` → 8，``25.0.4`` / ``21`` → 对应数字；无法识别返回 0。
    """
    text = str(version_text or "").strip().strip('"').strip()
    if not text:
        return 0
    parts = text.replace("_", ".").replace("-", ".").split(".")
    try:
        first = int(parts[0])
    except (TypeError, ValueError):
        return 0
    if first == 1 and len(parts) > 1:
        try:
            return int(parts[1])
        except (TypeError, ValueError):
            return 0
    return first
