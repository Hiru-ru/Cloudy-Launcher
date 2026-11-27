# -*- coding: utf-8 -*-
"""加载 Qt 自带的简体中文翻译。

让所有标准对话框按钮（是 / 否 / 确定 / 取消 / 保存 / 打开 / 关闭等）以及
QInputDialog、QFileDialog 等内置界面显示中文，而不是默认的英文 Yes / No。
开发环境与 PyInstaller 打包后都能定位到 ``qtbase_zh_CN.qm``。
"""
import os

from PySide6.QtCore import QLibraryInfo, QTranslator

from cloud_launcher.resources import resource_path

# 基础模块翻译覆盖标准按钮与通用对话框；qt_zh_CN 为补充。
_QM_FILES = ("qtbase_zh_CN.qm", "qt_zh_CN.qm")


def _translation_dirs():
    dirs = []
    qt_path = QLibraryInfo.path(QLibraryInfo.TranslationsPath)
    if qt_path:
        dirs.append(qt_path)
    # 打包兜底：资源目录内的 translations 文件夹。
    dirs.append(resource_path("translations"))
    # 去重并保持顺序。
    result = []
    for d in dirs:
        if d and d not in result:
            result.append(d)
    return result


def install_chinese_translation(app) -> list:
    """在 QApplication 上安装简体中文翻译，返回成功加载的文件名列表。"""
    installed = []
    for name in _QM_FILES:
        translator = QTranslator(app)
        for directory in _translation_dirs():
            candidate = os.path.join(directory, name)
            if os.path.isfile(candidate) and translator.load(candidate):
                app.installTranslator(translator)
                installed.append(name)
                break
    return installed
