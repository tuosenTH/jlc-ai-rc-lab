# 嘉立创 AI · RC Lab

本地运行的原理图编辑与仿真工作台。导入嘉立创 EDA 工程，确认器件模型和网络后运行 ngspice；目标仿真页可以从一句话建立限定工况，找不达标的边界，试算参数修订，并把关键波形与工程副本打包。软件验收结果不是实测认证。

- [开发日志：逐轮工作、结果与限制](CHANGELOG.md)
- [复验：原理图、公式对照与测试命令](docs/verification.md)
- [Git 使用：分支、提交、推送和撤销](docs/git-workflow.md)

## 启动（Windows）

1. 装 64 位 Python 3.14 与 KiCad/ngspice。若兼容 DLL 不在默认位置，明确指定其路径，例如：

   ```powershell
   $env:NGSPICE_DLL = 'E:\KiCad\bin\ngspice.dll'
   python launch_preview.py
   ```

2. 浏览器打开 <http://127.0.0.1:8771/>；目标仿真在 <http://127.0.0.1:8771/contest>，其中有 I²C、RC 和直流分压一键样例。若端口已被当前工作台占用，可用 `python launch_preview.py --port 8799` 单独打开克隆。
3. 原理图编辑器在 `/editor`，样例库在 `/editor/examples`，器件建模在 `/model-lab`，实验性全板 DC 在 `/pcb-whole`。实际导入工程不自动改写原文件。

资料读取（按需）：`python -m pip install requests beautifulsoup4 PyMuPDF`。实验性 PCB 几何步骤另需项目对应的 KiCad CLI/Python、NumPy、SciPy。目标仿真样例可用本地规则，不依赖外网模型；可选 Qwen 分类需安装 `torch transformers` 后运行 `python tools/fetch_model_reader.py`，并真实核对结果中的模型调用状态。

## 目前做不到什么

- 有界的 RC、I²C、分压验证不代表任意工程都能自动补全模型、定位根因或自动修版；输入不全或拓扑不符时不给通过结论。
- PCB 能力包括限定条件的路径压降与静态全板直流实验，不支持所有铺铜、任意板卡或全波电磁分析。
- 私有仓库不包含个人工程、厂商下载模型库、模型权重、原始运行日志和本地备份。依赖本地模型目录或资料台架的旧样例和验证脚本，在干净克隆上不会凭空恢复厂商模型。只使用已审核、可用的模型；不要把目录的历史通过记录当作新环境的结果。
- 仓库保留两个带 CC0 许可的公开衰减板及其上游来源；这不为项目其他文件授予开源许可。尚未作为比赛公开发布。
