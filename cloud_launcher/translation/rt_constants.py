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

"""服务器实时翻译：常量、预置国外服务器与本地模型探测（v1.5.1.0）。

本模块只承载「服务器」页实时翻译所需的静态数据与配置口径，不包含网络与界面
逻辑。当前阶段统一只做一个目标版本（1.21.1）与一个加载器（Fabric，开发最快）。

版本兼容说明（2026-11 实测）：主流大服（Hypixel / CubeCraft / Wynncraft）
部分已把最低可连版本提高到 1.21.5 或更新，1.21.1 原生协议直连个别服可能被拒；
必要时客户端侧借助 ViaFabric / ViaFabricPlus 把协议伪装成服务器要求的版本，
部署模块会预留该兼容 Mod 的位置，见 :mod:`server_deploy`。
"""
import os

# ---------------------------------------------------------------------------
# 目标版本 / 加载器（统一只做一个版本、一个加载器）
# ---------------------------------------------------------------------------
TARGET_MC_VERSION = "1.21.1"
LOADER_KIND = "fabric"
# 实例别名：选服务器后自动创建的隔离实例名（固定，便于复用与判定）。
INSTANCE_ID = "CLY-Server-1.21.1"

# ---------------------------------------------------------------------------
# 翻译模式
# ---------------------------------------------------------------------------
MODE_CLOUD = "cloud"
MODE_LOCAL = "local"
TRANSLATE_MODES = (MODE_CLOUD, MODE_LOCAL)
# 默认走本地：不产生云端费用，家庭自用更稳妥。
DEFAULT_MODE = MODE_LOCAL

# ---------------------------------------------------------------------------
# loopback 网关与本地推理端口（仅绑定 127.0.0.1，不对外暴露）
# ---------------------------------------------------------------------------
GATEWAY_HOST = "127.0.0.1"
GATEWAY_PORT = 19000
GATEWAY_BASE_URL = f"http://{GATEWAY_HOST}:{GATEWAY_PORT}"

LOCAL_LLAMA_HOST = "127.0.0.1"
LOCAL_LLAMA_PORT = 19001
LOCAL_LLAMA_BASE_URL = f"http://{LOCAL_LLAMA_HOST}:{LOCAL_LLAMA_PORT}"

# 网关单条请求处理超时（秒）：本地推理较慢，留足时间。
GATEWAY_TIMEOUT = 90.0
# 本地 llama-server 启动就绪最长等待（秒）。
LLAMA_READY_TIMEOUT = 60.0

# ---------------------------------------------------------------------------
# 提醒文案（用户明确要求：云端强调花钱、本地强调吃内存）
# ---------------------------------------------------------------------------
CLOUD_WARNING_TITLE = "云端 AI 翻译提醒"
CLOUD_WARNING_TEXT = (
    "当前选择「云端大模型翻译」。译文由 AI 生成，请谨慎参考；"
    "云端接口按用量计费，而实时翻译请求频繁，可能会消耗很多费用。"
    "确认继续使用云端翻译吗？"
)

LOCAL_WARNING_TITLE = "本地 AI 翻译提醒"
LOCAL_WARNING_TEXT = (
    "当前选择「本地大模型翻译」。本地推理速度较快、不产生云端费用，"
    "但模型运行需要占用大量内存（显存），内存不足可能导致卡顿或程序异常。"
    "确认继续使用本地翻译吗？"
)

# ---------------------------------------------------------------------------
# 预置国外大服务器（只放大型、在线稳定的，冷门服务器先不做）
# ---------------------------------------------------------------------------
FOREIGN_SERVERS = [
    {
        "id": "hypixel",
        "name": "Hypixel",
        "address": "mc.hypixel.net",
        "category": "小游戏",
        "country": "美国",
        "description": "全球最大的小游戏网络，含起床战争、空岛战争、SkyBlock 等。",
    },
    {
        "id": "cubecraft",
        "name": "CubeCraft Games",
        "address": "play.cubecraft.net",
        "category": "小游戏",
        "country": "国际",
        "description": "跨平台小游戏网络，含 SkyWars、Lucky Islands、生存游戏等。",
    },
    {
        "id": "wynncraft",
        "name": "Wynncraft",
        "address": "play.wynncraft.com",
        "category": "MMORPG",
        "country": "国际",
        "description": "大型多人在线角色扮演服，无需额外 Mod，任务与副本体系完整。",
    },
]


def get_server(server_id: str) -> dict | None:
    """按 id 取预置服务器；不存在返回 None。"""
    for item in FOREIGN_SERVERS:
        if item.get("id") == server_id:
            return item
    return None


# ---------------------------------------------------------------------------
# 本地推理引擎与 GGUF 模型探测（不写死单一路径，运行时按候选顺序找）
# ---------------------------------------------------------------------------
# llama.cpp 可执行目录候选（llama-server.exe 提供 OpenAI 兼容 /chat/completions）。
LLAMA_DIR_CANDIDATES = [
    r"D:\llama-win",
]
LLAMA_SERVER_EXE = "llama-server.exe"

# 各等级 GGUF 候选文件（按等级，数字越小模型越大）。运行时取第一个真实存在的。
GGUF_GRADE_CANDIDATES = {
    "一级": [
        r"D:\tmp\models\DeepSeek-R1-Distill-Llama-8B-Q4_K_M.gguf",
        r"D:\tmp\grade_build\一级\model.gguf",
    ],
    "二级": [
        r"D:\tmp\models\qwen2.5-3b-instruct-q4_k_m.gguf",
        r"D:\tmp\grade_build\二级\model.gguf",
    ],
    "三级": [
        r"D:\Cloudy-Launcher\xiaoyun_ai\bundled\models\model.gguf",
        r"D:\tmp\grade_build\三级\model.gguf",
        r"D:\XiaoyunAI\cache\models\三级\model.gguf",
    ],
}
# 默认本地等级：三级（1.5B）最省内存，适合 8GB 本机。
DEFAULT_LOCAL_GRADE = "三级"


def find_llama_server() -> str:
    """返回首个存在的 llama-server.exe 绝对路径；找不到返回空串。"""
    for directory in LLAMA_DIR_CANDIDATES:
        candidate = os.path.join(directory, LLAMA_SERVER_EXE)
        if os.path.isfile(candidate):
            return candidate
    return ""


def find_gguf(grade: str) -> str:
    """返回某等级首个存在的 GGUF 模型路径；找不到返回空串。"""
    for candidate in GGUF_GRADE_CANDIDATES.get(grade, []):
        if os.path.isfile(candidate):
            return candidate
    return ""


# ---------------------------------------------------------------------------
# 界面固定词表（原版官方简体译名，key 统一小写；命中直接返回，不走模型，避免发散）
# ---------------------------------------------------------------------------
GUI_GLOSSARY = {
    # 主菜单
    "singleplayer": "单人游戏",
    "multiplayer": "多人游戏",
    "options...": "选项…",
    "options": "选项",
    "quit game": "退出游戏",
    "language": "语言",
    # 通用按钮
    "done": "完成",
    "back": "返回",
    "cancel": "取消",
    "confirm": "确认",
    "yes": "是",
    "no": "否",
    "save": "保存",
    "close": "关闭",
    "search": "搜索",
    "refresh": "刷新",
    "delete": "删除",
    "rename": "重命名",
    # 选项分类
    "controls...": "控制…",
    "video settings...": "视频设置…",
    "music & sounds...": "音乐和音效…",
    "chat settings...": "聊天设置…",
    "resource packs...": "资源包…",
    "accessibility settings...": "无障碍设置…",
    "skin customization...": "皮肤自定义…",
    # 多人游戏
    "add server": "添加服务器",
    "direct connection": "直接连接",
    "join server": "加入服务器",
    "edit server info": "编辑服务器信息",
    "server address": "服务器地址",
    "server name": "服务器名称",
    # 单人 / 游戏内
    "create new world": "创建新的世界",
    "select world": "选择世界",
    "play selected world": "进入选中的世界",
    "game menu": "游戏菜单",
    "resume": "回到游戏",
    "advancements": "进度",
    "statistics": "统计信息",
    # 状态提示
    "loading": "加载中",
    "disconnected": "连接已断开",
}


def lookup_gui(text: str) -> str:
    """按小写整条匹配界面固定词；无命中返回空串。"""
    return GUI_GLOSSARY.get((text or "").strip().casefold(), "")


# ---------------------------------------------------------------------------
# 翻译缓存（同一文本不重复请求，云端可省钱、本地可省算力）
# ---------------------------------------------------------------------------
TRANSLATION_CACHE_FILE = "realtime_translation_cache.json"
# 内存缓存上限，避免长时间运行无限增长。
CACHE_MAX_ENTRIES = 4000
