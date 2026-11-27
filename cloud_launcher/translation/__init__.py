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

"""启动器内置 AI 翻译子包。

提供云端通用大模型（OpenAI 兼容）翻译能力：扫描模组 / 资源包 / 手册中的英文，
术语表优先、大模型兜底，生成可在游戏内启用的汉化资源包。与独立「小云 AI」程序
并列，本包运行在启动器进程内，不依赖外部 exe，也不内置本地模型。
"""
