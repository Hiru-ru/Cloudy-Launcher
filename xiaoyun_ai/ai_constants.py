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

"""小云 AI（Xiaoyun AI）独立 APP 常量。

小云 AI 是独立于云朵启动器运行的本地汉化工具：扫描 mod jar 内的英文语言文件
（en_us.json），用本地 DeepSeek 模型批量翻译成简体中文，生成可在游戏内启用的
汉化资源包。版本号独立维护，模型与推理运行时不并入启动器安装包。
"""
import os
import sys

# 独立版本号（与启动器分开维护）。正式版三段号，未公开的内部测试版四段号。
# 1.1.3.6：内部测试版，修复本地翻译覆盖原版官方中文（两处）。
# ① 扫描器跳过 minecraft / realms 官方命名空间：实例根 client.jar 只含 en_us、缺
# zh_cn，旧逻辑把整个原版语言文件当待译送小模型，再写回 assets/minecraft/lang/
# zh_cn.json 覆盖官方译名，导致 创造→创意、作弊→偷货、版本→版数；官方命名空间
# 本就自带完整中文，现一律不生成任务，让游戏使用官方中文。
# ② pack_format 检测直接识别 inheritsFrom（如 1.16.5）：父 profile 缺失时旧逻辑
# 退回不精确的 assetIndex（1.16），把 pack_format 低估为 5，而 1.16.5 实需 6，
# 游戏据此提示不兼容；现优先用 inheritsFrom 精确版本号。
# 1.1.3.5：内部测试版，修复离线翻译「含 § 格式代码的手册段落整段保留英文」。
# 根因：ai_translator 的 is_valid_output 用英文链正则一刀切禁止连续英文单词，把
# 中文译文里合理保留的英文专名（被 § 包裹的书名，如 Fantastic Foundry、Puny
# Smelting、Mighty Smelting）误判为「未翻译」，两次校验都失败后回退英文。现改为
# 按中英文占比判定：含中文、无三叠乱码，且英文单词数没有明显超过中文字数才通过，
# 通用不写死任何专名。真机实测模型会完整保留 § 代码，整句英文仍会被正确拦截。
# 1.1.0：首个正式版，纯进度窗口（删除配置表单与主题切换，跟随启动器全局主题），
# 大卡片自动收缩为右下角小胶囊，本地 DeepSeek 模型翻译并生成汉化资源包。
# 1.1.3.4：内部测试版，识别 mod 自带的「半成品中文文件」：有些 mod 的 zh_cn 文件
# 里大量值仍是英文（伪中文），旧扫描只看键存在就当已译导致漏译；现新增
# is_pseudo_translation，值含汉字才算已译、无中文但英文是自然语言则重译，
# 缩写/单位/资源 id（TNT、EU、%s）保留，不写死任何 mod 或字段名。
# 1.1.3.3：内部测试版，通用补齐手册 JSON 里『数组中的纯字符串』：properties
# （Medium Damage / Sweep attack）与 effects（修饰符效果），按字符串形态通用判定，
# 资源定位符 / snake_case 内部名自动排除，不写死字段名。
# 1.1.3.2：内部测试版，通用补齐旧式 .lang（properties）：手册 language.lang
# （如匠魂动态章节页）与 lang 目录 en_us.lang，按语言代码目录+扩展名通用识别。
# 1.1.3.1：内部测试版，修复资源包 pack_format 写死导致旧版本判定不兼容、不加载。
# 1.1.3.0：内部测试版，术语表（官方译名优先、AI 兜底）+ 手册 / zip 全量扫描；
# 云端通用大模型由启动器侧接入，本程序负责本地翻译。
# 1.1.4.0：内部测试版，本地模型分级。新增 model_grade：解析 GGUF 文件头通用元数据
# （general.size_label / architecture / name），按参数规模自动判定一 / 二 / 三级
# （一级 8B 需 16GB 内存、二级 3B 需 3GB、三级 1.5B 需 2GB），窗口标题与卡片写明
# 等级、规模、推荐配置，并加云端 API 兜底提示。同一份代码配合不同内置模型即可分别
# 构建三个等级的独立 exe，判定不写死文件名、不加载权重。
# 1.1.6.0：内部测试版，给本地翻译加联网能力（由启动器统一联网开关控制）。开翻前先按
# 当前版本联网拉取 Minecraft 官方语言文件（BMCL 镜像优先、官方兜底），动态并入术语表
# 让原版词条命中官方译名、不调模型；仍拿不准的短词条再用 Minecraft Wiki 的 langlinks
# 接口查中文官方译名，查不到才回退本地模型。只接官方语言文件与 MC Wiki、带磁盘缓存，
# 联网失败不阻断翻译。
AI_VERSION = "1.1.6.0"
AI_APP_NAME = "Xiaoyun AI"
AI_DISPLAY_NAME = "小云 AI"
AI_VERSION_TAG = "v" + AI_VERSION
AI_STAGE = "测试版"

# 语言文件名（Minecraft 1.11+ 语言文件为 JSON，小写命名）。
LANG_EN = "en_us.json"
LANG_ZH = "zh_cn.json"
# jar 内语言文件路径片段：assets/<namespace>/lang/en_us.json
LANG_DIR_MARK = ("assets", "lang")

# ---------------------------------------------------------------------------
# 联网获取官方译名（v1.1.6.0）：只接官方 / 官方镜像，不碰杂站，纯标准库。
# 版本清单：BMCL 镜像优先、Mojang 官方兜底。
VERSION_MANIFEST_URLS = (
    "https://bmclapi2.bangbang93.com/mc/game/version_manifest_v2.json",
    "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json",
)
# 资产对象：BMCL 镜像优先、官方 piston-data 兜底。
BMCL_ASSET_URL = "https://bmclapi2.bangbang93.com/assets/{prefix}/{hash}"
OFFICIAL_OBJECT_URL = "https://piston-data.mojang.com/v1/objects/{hash}/{name}"
# Minecraft Wiki 官方接口（langlinks 取中文官方译名）。
WIKI_API = "https://minecraft.wiki/api.php"
# 元数据 / 资产下载超时（秒）。
META_HTTP_TIMEOUT = 10
ASSET_HTTP_TIMEOUT = 30
# 联网磁盘缓存目录与 Wiki 缓存有效期（译名稳定，缓存 1 天）。
OFFICIAL_CACHE_DIRNAME = "official_lang"
WIKI_CACHE_DIRNAME = "wiki_term"
WIKI_CACHE_TTL = 86400

# 资源包 pack_format 不写死：按实例真实 MC 版本探测，见 pack_format.py。

# 译文免责提示：写入资源包说明与界面，明确机器翻译可能有误。
TRANSLATION_DISCLAIMER = "AI 机器翻译，可能存在不准确，仅供参考。"

# 推理默认参数（与已验证的 llama-server 测试一致）。
DEFAULT_CTX = 2048
DEFAULT_THREADS = 6
DEFAULT_TEMP = 0.2
DEFAULT_RETRY_TEMP = 0.1
DEFAULT_N_PREDICT = 120

# 并行翻译：每个 server slot 的上下文大小（短文本 + 输出足够）。
PER_SLOT_CTX = 2048


def worker_lines(total_entries: int) -> int:
    """按待翻译条目总数返回并行翻译线数（真机实测，4 核 CPU 封顶 4 线）。

    实测：4 slot 吞吐最高（约 1.85 条/秒），8 slot 因 CPU 争抢反而倒退，故不采用
    更多线。分档：<200 用 1 线，200-499 用 2 线，>=500 用 4 线。
    """
    total_entries = int(total_entries or 0)
    if total_entries < 200:
        return 1
    if total_entries < 500:
        return 2
    return 4


# few-shot 示例：经实测可显著稳定短专有名词/菜单文本的翻译，并引导术语保留。
FEW_SHOT_EXAMPLES = (
    "EN: Video Settings\nZH: 视频设置\n"
    "EN: Clear Active Toasts\nZH: 清除当前通知\n"
    "EN: Sodium Options\nZH: Sodium 选项\n"
)
# 单条翻译的停止序列：译文通常为单行，遇到换行即停，防止补全模式续写模板。
STOP_SEQUENCES = ["\n", "EN:", "ZH:"]

# ---------------------------------------------------------------------------
# 玻璃主题三档（与启动器一致：磨砂 / 通透 / 普通），可在窗口内切换。
# ---------------------------------------------------------------------------
THEME_FROST = "frost"
THEME_CLEAR = "clear"
THEME_NORMAL = "normal"
THEME_KEYS = (THEME_FROST, THEME_CLEAR, THEME_NORMAL)
THEME_LABELS = {
    THEME_FROST: "磨砂",
    THEME_CLEAR: "通透",
    THEME_NORMAL: "普通",
}
DEFAULT_THEME = THEME_FROST

# 卡片三主题配色（RGBA），数值与启动器三档对齐。
CARD_GLASS_TOP = (255, 255, 255, 176)
CARD_GLASS_MID = (255, 255, 255, 102)
CARD_GLASS_BOTTOM = (255, 255, 255, 62)
CARD_GLASS_BORDER = (255, 255, 255, 188)
CARD_CLEAR_TOP = (255, 255, 255, 96)
CARD_CLEAR_MID = (255, 255, 255, 52)
CARD_CLEAR_BOTTOM = (255, 255, 255, 28)
CARD_CLEAR_BORDER = (255, 255, 255, 160)
CARD_NORMAL_PANEL = (255, 255, 255, 255)
CARD_NORMAL_BORDER = (214, 226, 236, 255)
# 磨砂两级缩放的短边像素（越小越糊）。
BLUR_SHORT_SIDE = 100
CARD_RADIUS = 16.0

# 收起态小胶囊尺寸（与启动器下载面板手感一致）。
PILL_WIDTH = 178
PILL_HEIGHT = 44
# 小胶囊相对启动器窗口右下角的留白。
PILL_MARGIN_RIGHT = 18
PILL_MARGIN_BOTTOM = 18
# 大卡片 ↔ 小胶囊几何动画时长（毫秒）。
PANEL_ANIM_MS = 320

# 源码运行（开发调试）时的模型 / 引擎回退候选；正式打包后改用内置的
# _MEIPASS/models/model.gguf 与 _MEIPASS/llama/llama-server.exe（见下方函数）。
# 克隆源码后，把量化模型放到 xiaoyun_ai/bundled/models/model.gguf，
# llama.cpp 运行时（llama-server.exe 及同目录 DLL）放到
# xiaoyun_ai/bundled/llama/。该 bundled/ 目录不入库（见 .gitignore）。
def _dev_bundled_model() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "bundled", "models", "model.gguf")


def _dev_bundled_server() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "bundled", "llama", "llama-server.exe")

# 术语保护：这些专有名词默认不翻译，避免小模型错译（如 Fabric→布料、Sodium→硅）。
# 键为小写英文词，值为应保留的写法。
PROTECTED_TERMS = {
    "sodium": "Sodium",
    "fabric": "Fabric",
    "lithium": "Lithium",
    "phosphor": "Phosphor",
    "iris": "Iris",
    "forge": "Forge",
    "neoforge": "NeoForge",
    "optifine": "OptiFine",
    "minecraft": "Minecraft",
    "java": "Java",
    "api": "API",
    "gui": "GUI",
    "hud": "HUD",
    "fps": "FPS",
    "tps": "TPS",
    "mod": "mod",
    "mods": "mods",
    "tick": "tick",
    "ticks": "ticks",
    "chunk": "chunk",
    "chunks": "chunks",
    "biome": "biome",
    "redstone": "红石",
}

# 版权致谢（公开分发时在「关于」页与 NOTICE 中列出）。
THIRD_PARTY_NOTICES = [
    "DeepSeek-R1-Distill-Qwen-1.5B：DeepSeek（MIT License），"
    "基座 Qwen2.5（Apache License 2.0）。",
    "llama.cpp：llama.cpp 团队（MIT License）。",
    "PySide6 / Qt：The Qt Company（LGPL / 商业授权）。",
]


def resource_path(relative: str) -> str:
    """返回打包内置资源绝对路径；兼容源码运行与 PyInstaller onefile。"""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS",
                       os.path.dirname(os.path.abspath(sys.executable)))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "resources", relative)


def first_existing(paths: list[str]) -> str:
    """返回候选列表中第一个真实存在的路径；都不存在时返回空串。"""
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return ""


def bundle_base_dir() -> str:
    """PyInstaller onefile 解压根目录（_MEIPASS）；源码运行时返回本模块目录。"""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS",
                       os.path.dirname(os.path.abspath(sys.executable)))
    return os.path.dirname(os.path.abspath(__file__))


def external_model_path() -> str:
    """外部模型 sidecar 路径：与 exe 同目录、同名 .gguf（不要求文件已存在）。

    一级 8B 模型约 4.58GB，挂到 exe 尾部会让整个文件超过 4GB 而无法启动
    （WinError 193），因此改为「小 exe + 外部 .gguf」。按 exe 同名定位，多个
    等级 exe 放在同一目录时各自匹配自己的 .gguf，互不串用。
    """
    if getattr(sys, "frozen", False):
        return os.path.splitext(sys.executable)[0] + ".gguf"
    return ""


def bundled_model_path() -> str:
    """模型路径。

    优先级（frozen）：外部同名 .gguf（一级方案，无需释放）→ 尾部 payload 释放
    缓存（二 / 三级旧方案）→ CArchive 内置 _MEIPASS/models；源码运行回退工程内
    bundled。
    """
    if getattr(sys, "frozen", False):
        side = external_model_path()
        if side and os.path.isfile(side):
            return side
        import self_payload
        if self_payload.has_payload():
            return self_payload.cached_model_path()
        path = os.path.join(bundle_base_dir(), "models", "model.gguf")
        return path if os.path.isfile(path) else ""
    return first_existing([_dev_bundled_model()])


def bundled_server_path() -> str:
    """内置推理引擎：打包后从 _MEIPASS/llama 取；源码运行回退到工程内 bundled。"""
    if getattr(sys, "frozen", False):
        path = os.path.join(bundle_base_dir(), "llama", "llama-server.exe")
        return path if os.path.isfile(path) else ""
    return first_existing([_dev_bundled_server()])
