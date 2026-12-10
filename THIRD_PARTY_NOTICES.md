# 第三方来源与分发范围

- 两个 PCB 公开衰减板来自 [vrillusions/audio-attenuator-pcb](https://github.com/vrillusions/audio-attenuator-pcb)，使用上游 **CC0 1.0 Universal**。样例的固定提交、文件路径与 SHA-256 见 [UPSTREAM.json](verification/pcb-whole-github/UPSTREAM.json)；上游许可文本与说明同样保留。实验工作副本保留该来源说明。
- KiCad、ngspice、Edge、Playwright 及可选的 Qwen 模型是分别安装/取得的依赖，不打包其二进制文件或权重，各依赖各自的条款适用。
- 厂商官网取得的下载模型和手册、个人原理图及本机验收原始日志不随项目分发。随仓库提供自建模型、必要的公开规格事实和台架；厂商原包仅列入[来源索引](model-library/vendor-index/official-sources.md)，不因可免费下载而视为可再分发。第三方原件不适用本项目的 MIT 授权。
- 嘉立创 EDA 是兼容的输入来源，不包含其编辑器应用源码，也不代表与嘉立创有官方合作。
