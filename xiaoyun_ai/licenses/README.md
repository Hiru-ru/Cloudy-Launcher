# 第三方许可证（Third-Party Licenses）

小云 AI（Xiaoyun AI）自身源代码以 GNU GPL v3 发布；本目录收录随程序分发的
第三方组件所对应的完整许可证文本，依据各许可证要求在分发副本中保留。

| 文件 | 对应组件 | 许可证 | 版权方 | 官方来源 |
| --- | --- | --- | --- | --- |
| LICENSE-Llama.txt | 一级模型 DeepSeek-R1-Distill-Llama-8B 的基座 Llama-3.1-8B | Llama 3.1 Community License | Copyright © Meta Platforms | https://github.com/meta-llama/llama-models |
| LICENSE-Qwen2.5.txt | 二级模型 Qwen2.5-3B-Instruct，以及三级模型的基座 Qwen2.5 | Apache License 2.0 | Copyright 2024 Alibaba Cloud | https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF |
| LICENSE-DeepSeek.txt | 三级模型 DeepSeek-R1-Distill-Qwen-1.5B（DeepSeek 蒸馏权重） | MIT | Copyright (c) 2023 DeepSeek | https://github.com/deepseek-ai/DeepSeek-R1 |
| LICENSE-llama.cpp.txt | 本地推理引擎 llama.cpp / llama-server | MIT | Copyright (c) 2023-2026 The ggml authors | https://github.com/ggml-org/llama.cpp |

说明：
- 三个等级的内置模型分别是：一级 DeepSeek-R1-Distill-Llama-8B（权重继承 Llama 3.1
  Community License）、二级 Qwen2.5-3B-Instruct（Apache 2.0）、三级
  DeepSeek-R1-Distill-Qwen-1.5B（DeepSeek 以 MIT 发布，基座 Qwen2.5 为 Apache 2.0）。
- DeepSeek-R1 代码仓库整体以 MIT 发布，但其中 Llama 蒸馏模型因源自 Llama-3.1，须
  同时遵守 Llama 3.1 Community License，故在此一并收录该许可证全文。
- 本目录文本取自上述官方仓库原文，未作修改；如各官方仓库许可证更新，以官方为准。
