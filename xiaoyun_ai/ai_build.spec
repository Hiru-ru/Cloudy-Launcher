# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：小云 AI（Xiaoyun AI）基础程序（单文件、无控制台）。

在 ``xiaoyun_ai`` 目录下运行 PyInstaller。小云 AI 与启动器解耦，仅依赖
QtWidgets/QtCore/QtGui 与 Python 标准库，不包含 OpenGL、多媒体、网络等无关模块。

自 v1.1.4.0 起，大模型**不再进入 PyInstaller CArchive**：CArchive 的 TOC / Cookie
是 32 位字段，单文件 exe 有 4GB 上限，无法承载一级 8B 的 Q4_K_M（4.58GB）。本
spec 只构建不含模型的「基础 exe」（程序 + PySide + llama.cpp 引擎 + 许可证，约
85MB），随后由构建脚本把各等级模型以自定义 payload 追加到 exe 末尾并加 64 位
footer（见 self_payload.py / build_grade_exes.py），运行时再流式释放到缓存。

- llama.cpp 引擎运行时（llama-server.exe 及同目录 DLL）打包到 ``llama/``；
- 第三方许可证全文打包到 ``licenses/``；
- 图标等资源放到 ``resources/``。
"""
import glob
import os

block_cipher = None

try:
    _spec_dir = SPECPATH  # PyInstaller 注入的 spec 所在目录
except NameError:
    _spec_dir = os.path.abspath(os.getcwd())

_bundled = os.path.join(_spec_dir, "bundled")
_extra_datas = []

# llama.cpp 推理引擎（bundled/llama，构建前放入、不进 git/源码包）。
for _f in sorted(glob.glob(os.path.join(_bundled, "llama", "*"))):
    if os.path.isfile(_f):
        _extra_datas.append((_f, "llama"))

# 第三方许可证全文（DeepSeek MIT / Qwen2.5 Apache 2.0 / Llama 3.1 / llama.cpp MIT）
# 随 exe 分发，满足各许可证保留文本的要求。
_lic_dir = os.path.join(_spec_dir, "licenses")
for _f in sorted(glob.glob(os.path.join(_lic_dir, "*"))):
    if os.path.isfile(_f):
        _extra_datas.append((_f, "licenses"))

a = Analysis(
    ['ai_main.py'],
    pathex=[],
    binaries=[],
    # 图标等资源放到解压根目录 resources/，引擎放 llama/、许可证放 licenses/。
    # 模型不在此列，由构建脚本追加到基础 exe 末尾。
    datas=[
        ('resources/*', 'resources'),
        ('resources/glossary/*', 'resources/glossary'),
    ] + _extra_datas,
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=['tkinter', 'pytest', 'PIL', 'numpy', 'scipy',
              'PySide6.QtOpenGL', 'PySide6.QtOpenGLWidgets',
              'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets',
              'PySide6.QtNetwork'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

# 合规剔除未使用的 Qt Virtual Keyboard（GPL-only 附加模块），与启动器 spec 口径一致。
a.binaries = [b for b in a.binaries if "virtualkeyboard" not in b[0].lower()]
a.datas = [d for d in a.datas if "virtualkeyboard" not in d[0].lower()]

# 基础 exe 不含大模型，使用 PyInstaller 默认压缩即可，体积约 85MB。
# 构建脚本（build_grade_exes.py）会复制本 exe 并追加各等级模型，再改名为
# 「小云AI-<等级>.exe」。
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="小云AI-base",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon='resources/app_icon.ico',
)
