# 小云 AI（Xiaoyun AI）

小云 AI 是云朵启动器配套的**本地汉化工具**：扫描 Minecraft mod、资源包 / 材质包、
各类 zip 嵌套与手册书籍中的英文，用内置 llama.cpp 加载本地大模型批量翻译成简体中文，
生成可在游戏内直接启用的汉化资源包。默认全程离线、不产生 API 费用；在云朵启动器
开启联网后，会额外联网核对 Minecraft 官方译名，让翻译更准确（联网失败自动回退离线，
不阻断任务）。

> 小云 AI 不能单独运行：直接双击会提示退出。请打开云朵启动器，在「设置 · AI」页
> 导入并启动小云，启动器会带 `--from-launcher` 握手标志拉起本程序。

## 版本：1.1.6.0（内部测试版）

本版给**本地小云 AI** 加上可选联网能力，并打通整合包的翻译与修复（一/二/三级同一份
代码，三个等级的 exe 自动包含）：

- **统一联网开关**：开关在云朵启动器「设置 · AI」页离线 AI（小云程序）卡片同一列，
  翻译与修复共用。关闭后两边都不联网、全程离线，动作前明确提示「离线、翻译可能不
  准确」并由你确认是否仍要执行；开启后动作前提示当前为「联网搜索」。
- **翻译只接两个官方来源**（不接杂站）：
  - 开翻前按当前 MC 版本联网拉取 **Minecraft 官方简体中文语言文件**（BMCL 镜像
    优先、Mojang 官方源兜底），并入术语表，让原版词条命中官方译名、不再调用模型；
  - 术语表未命中的短词条，再用 **Minecraft Wiki 的 langlinks 接口**查中文官方译名，
    查不到才回退本地模型；Wiki 无中文页时绝不拿英文页标题冒充译文。
- **整合包贯通**：递归扫描版本目录下全部模组 jar（含 jar-in-jar 内嵌、多平台
  Architectury 架构），并修复多平台与 jar-in-jar 内嵌依赖导致的模组冲突、缺前置
  误判。
- **纯标准库实现**（urllib，无第三方 HTTP 依赖）、带磁盘缓存（官方译名长期缓存、
  Wiki 术语按 TTL 缓存），任何联网 / 解析失败都安全降级、不阻断翻译。

### 本地模型分级（持续有效）

同一份代码配合不同内置模型，分别构建三个等级的独立 exe，用户按自己电脑的内存配置
选择，等级数字越小、模型越大、译文越准：

| 等级 | 内置模型 | 参数规模 | 推荐内存门槛 |
| --- | --- | --- | --- |
| 一级 | DeepSeek-R1-Distill-Llama-8B | 8B | 16GB 内存 |
| 二级 | Qwen2.5-3B-Instruct | 3B | 3GB 内存 |
| 三级 | DeepSeek-R1-Distill-Qwen-1.5B | 1.5B | 2GB 内存 |

### 单文件 exe 如何承载超过 4GB 的模型

PyInstaller 的 CArchive 归档格式（TOC / Cookie）全部使用 32 位无符号字段，单个
条目与整个单文件 exe 都不能超过 4,294,967,295 字节（约 4GB），而一级 8B 的
Q4_K_M 模型有 4.58GB，无法直接内置。为仍把完整模型打进单个 exe，本方案让大模型
**不进入 CArchive**：

- `ai_build.spec` 只构建不含模型的「基础 exe」（程序 + PySide + llama 引擎 + 许可证，
  约 74MB）；
- 构建脚本把各等级模型以自定义 payload 流式追加到 exe 末尾，再写 64 位 footer
  （magic + 模型偏移 + 长度 + 等级 + 规模，见 `self_payload.py`）；
- 运行时 `self_payload.ensure_model()` 读取 footer，把模型流式释放到固定缓存目录
  （D 盘优先：`D:\XiaoyunAI\cache\models\<等级>\model.gguf`，无 D 盘时回退
  `%LOCALAPPDATA%\XiaoyunAI\cache`），已存在且长度一致则直接复用，再交给 llama-server。

PyInstaller bootloader 通过从文件末尾向前搜索 cookie magic 定位自身归档，因此尾部
追加的 payload 不影响启动。联网代码写在基础层，三个等级自动包含。

## 目录结构

```
xiaoyun_ai/
├── ai_main.py          # 入口：握手校验、命令行参数、创建进度窗口
├── ai_constants.py     # 版本号、推理参数、联网 URL、主题与路径常量
├── model_grade.py      # 解析 GGUF 元数据，自动判定一/二/三级与推荐配置
├── self_payload.py     # 读取自身 exe 尾部 payload，流式释放内置模型到缓存
├── ai_window.py        # 毛玻璃翻译进度窗口（大卡片 / 小胶囊）
├── ai_worker.py        # 扫描→释放模型→加载模型→联网核对→翻译→生成资源包
├── ai_translator.py    # 本地模型翻译封装（含术语保护、重试）
├── ai_server.py        # llama-server 进程管理（启动、就绪、整树关闭）
├── official_lang.py    # 联网拉官方简体中文语言文件（缓存、标准库）
├── wiki_term.py        # 单条术语查 Minecraft Wiki langlinks 中文译名（TTL 缓存）
├── jar_scanner.py      # jar/zip 扫描、语言文件与伪中文识别
├── book_manual.py      # 手册 JSON 片段提取、自然语言判定、写回
├── lang_properties.py  # 旧式 .lang（properties）解析与写回
├── glossary.py         # 术语表查找与官方译名合并（官方译名优先、AI 兜底）
├── pack_format.py      # 按 MC 版本探测资源包 pack_format（不写死）
├── resourcepack.py     # 汉化资源包生成
├── ai_build.spec       # PyInstaller 配置：只构建不含模型的基础 exe
├── resources/          # 图标与术语表（小资源，随源码分发）
├── licenses/           # 第三方许可证全文与致谢
└── bundled/            # 构建前放入：llama 引擎与模型（不入库、不进源码包）
    ├── llama/
    └── models/
```

## 从源码构建

1. 安装依赖：`pip install PySide6==6.12.0`（构建还需 `pyinstaller`）。
2. 把三个量化模型准备到下载暂存目录（三级 1.5B、二级 3B、一级 8B），llama.cpp
   运行时（`llama-server.exe` 及同目录 DLL）放到 `bundled/llama/`。
3. 运行构建脚本 `build_grade_exes.py`：先用 PyInstaller 构建一次不含模型的基础 exe
   （`dist/小云AI-base.exe`），再对每个等级复制基础 exe、流式追加模型与 64 位 footer，
   按「基础 exe 字节 + 模型字节 + footer 字节」校验总长度，产出三个等级 exe 并各
   带版本号留档、算 SHA256。也可传等级参数只构建指定档。
4. 联网模块（`official_lang.py` / `wiki_term.py`）在 `ai_worker.py` 顶层被正常
   import，PyInstaller 静态分析自动收集，无需额外 hiddenimports。

## 许可证与致谢

本程序源码采用 **GPL-3.0-or-later**。三个等级内置的模型与第三方组件保留各自许可证
（全文见 `licenses/`）：

- 一级 DeepSeek-R1-Distill-Llama-8B：源自 Llama-3.1-8B，权重继承 **Llama 3.1 Community
  License**（DeepSeek-R1 仓库整体为 MIT，但该蒸馏模型须同时遵守 Llama 3.1 许可）；
- 二级 Qwen2.5-3B-Instruct：阿里巴巴（**Apache License 2.0**）；
- 三级 DeepSeek-R1-Distill-Qwen-1.5B：DeepSeek（**MIT License**），基座 Qwen2.5
  （Apache 2.0）；
- llama.cpp：llama.cpp 团队（MIT License）；
- PySide6 / Qt：The Qt Company（LGPL / 商业授权）。

AI 机器翻译，可能存在不准确，仅供参考。
