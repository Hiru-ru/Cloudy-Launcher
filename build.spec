# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：云朵启动器 v1.6.3.0（单文件、无控制台窗口）。

磁盘 exe 文件名沿用中文「云朵启动器」命名约定；品牌名保留英文（全名 Cloudy Launcher、缩写 CLY）。
v1.3.9.0 背景音乐使用 QtMultimedia，显式加入 hiddenimports 保证打包不缺模块。
v1.4.11.2 显式收集 Qt 简体中文 qm 到 resources/translations，保证标准功能按钮中文。
v1.4.11.3 显式加入下拉框圆角诊断模块 cloud_launcher.ui.combo_diag（运行时写 CLY/logs）。
v1.5.1.0 新增国外服务器实时翻译：resources 递归打包已含预编译翻译 Mod（resources/mods），
hiddenimports 显式加入 nbt_io 与 translation 下实时翻译四模块。
"""
import os

from PySide6.QtCore import QLibraryInfo

_QT_TRANSLATIONS = QLibraryInfo.path(QLibraryInfo.TranslationsPath)

block_cipher = None

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=[],
    # 内置资源统一放到解压根目录的 resources/ 下，与 resources.py 解析逻辑对应。
    # 源写目录名（而非 resources/*）以递归包含 glossary/ 等子目录。
    # Qt 简体中文翻译显式放到 resources/translations，作为 qt_locale 的 frozen 兜底。
    datas=[
        ('cloud_launcher/resources', 'resources'),
        (os.path.join(_QT_TRANSLATIONS, 'qtbase_zh_CN.qm'), 'resources/translations'),
        (os.path.join(_QT_TRANSLATIONS, 'qt_zh_CN.qm'), 'resources/translations'),
    ],
    hiddenimports=[
        'PySide6.QtOpenGL',
        'PySide6.QtOpenGLWidgets',
        'PySide6.QtMultimedia',
        'PySide6.QtMultimediaWidgets',
        # 启动器内置 AI 翻译子包（静态 import 已可发现，显式列出更稳妥）。
        'cloud_launcher.translation',
        'cloud_launcher.translation.tconstants',
        'cloud_launcher.translation.book_manual',
        'cloud_launcher.translation.jar_scanner',
        'cloud_launcher.translation.glossary',
        'cloud_launcher.translation.pack_format',
        'cloud_launcher.translation.lang_properties',
        'cloud_launcher.translation.resourcepack',
        'cloud_launcher.translation.cloud_translator',
        'cloud_launcher.translation.provider_store',
        'cloud_launcher.translation.cloud_worker',
        'cloud_launcher.translation.loose_scanner',
        # v1.5.1.0 国外服务器实时翻译：NBT 读写 + 实时翻译常量 / 本地模型 / 网关 / 部署。
        'cloud_launcher.nbt_io',
        'cloud_launcher.translation.rt_constants',
        'cloud_launcher.translation.local_server',
        'cloud_launcher.translation.realtime_gateway',
        'cloud_launcher.translation.server_deploy',
        # 下拉框圆角运行时诊断（函数内局部 import，显式列出保证打包不遗漏）。
        'cloud_launcher.ui.combo_diag',
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=['tkinter', 'pytest', 'PIL', 'numpy', 'scipy'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# 合规剔除：Qt 6.12 的 Qt Virtual Keyboard（Qt6VirtualKeyboard.dll 及其 platforminputcontexts
# 插件）是 GPLv3-only / 商业 授权的附加模块，本项目从未使用（只用 Core/Gui/Widgets/
# Multimedia/OpenGLWidgets/Network/Svg），由 PySide6 hook 无条件收集进来。剔除以保证
# 分发包内不携带未使用的 GPL-only 组件，同时减约 170KB。
a.binaries = [b for b in a.binaries if "virtualkeyboard" not in b[0].lower()]
a.datas = [d for d in a.datas if "virtualkeyboard" not in d[0].lower()]

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='云朵启动器',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon='cloud_launcher/resources/app_icon.ico',
)
