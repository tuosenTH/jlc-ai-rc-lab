# 嘉立创 AI · RC Lab

本地运行的原理图编辑与仿真工作台。导入嘉立创 EDA 工程，确认器件模型和网络后运行 ngspice；目标仿真页可以从一句话建立限定工况，找不达标的边界，试算参数修订，并把关键波形与工程副本打包。软件验收结果不是实测认证。

参赛话题 `#嘉立创EDA AI生态热身赛`

- [逐轮时间表：几时做了什么](docs/development-timeline.md) 与 [34 段源码快照：查看每轮留下的差异](docs/source-checkpoints.md)
- [开发日志：工作结果与限制](CHANGELOG.md)
- [复验：原理图、公式对照与测试命令](docs/verification.md)
- [公开仿真库：自建 SPICE 模型、测试台架与原厂索引](model-library/README.md)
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

安装资料读取依赖后，可在 `/model-lab` 选择随仓库提供的 B0520W（C7428000），点击「生成候选模型并运行 ngspice」。样例使用公开商品页的正向压降参数，可离线复现所列工况。也可以输入其他立创 C 料号或官方商品详情链接查询。只有本地放有 `datasheet_lab/170款逐项验证.csv` 时，页面才显示该报告的下载入口。

输入精确立创 C 号时，建模实验室可离线查询并复跑已随仓库发布的批量候选台架。结果中列出归档工况与历史测量，本次求解状态单独显示。三个公开的二极管与双极晶体管示例使用教学模型，可在没有厂商模型包的环境下运行。

## 仅有数据手册时建模

从原理图中的缺模型元件打开建模实验室，或直接进入 `/model-lab`。选择本地可检索 PDF，展开「只有数据手册？用本地 PDF 建模」，填完整厂家型号、选择类型并读取手册。可选的本地 AI 会推荐原文行。用户从这些原文中确认参数值、单位、列类型和工况后，再生成模型并运行 ngspice。

| 器件 | 当前可从手册建立的模型 |
| --- | --- |
| 电阻、电容、电感 | 理想标称模型。缺值并且厂家型号相符时可绑定到原理图。 |
| 二极管、单管 BJT | 指定温度及工作点的正向压降或放大区增益近似。绑定时校验型号、引脚数和引脚角色。 |
| 单管 MOSFET、运放 | 导通电阻或单极点增益带宽的独立台架。可以下载模型和台架。 |

支持绑定的候选可保存到本机，随后按型号或模型编号重新加载并复跑。导出证据记录包含 PDF SHA-256、页码、原文行、采用值和模型范围。手册原文定位覆盖前 25 页，扫描版图片表格需要先得到可检索文本。台架复现所选参数，二极管反向恢复、三极管饱和与频响需要额外资料和验证。

## 三条可运行的验收案例

安装验证依赖：`python -m pip install playwright`（使用 Windows 上默认路径安装的 Microsoft Edge）。另开终端运行 `python launch_preview.py --port 8799`，保持运行；然后在仓库根目录执行：

| 命令 | 预期结果 |
| --- | --- |
| `python verification/contest-i2c-closure/live_test.py 8799` | 将 I²C 上拉从 4.7 kΩ 改为 2.4 kΩ，最坏上升时间约从 501.77 ns 降至 256.22 ns，低于 300 ns。 |
| `python verification/contest-rc-closure/test_rc.py 8799` | 使用 160 nF，温度及容差角点的截止频率约为 927.97–1070.19 Hz，符合 900–1100 Hz。 |
| `python verification/contest-divider/browser_test.py 8799` | 使用 1.5 kΩ/1.5 kΩ，带载输出约 2.256–2.556 V，最大空载电流 1.717 mA。 |

用 `python tools/verify_project.py` 运行公开版回归。三条浏览器命令也同时核验可下载的复验包。更细的验收项和限制在[中文目标验收表](docs/acceptance.md)。

## 目前做不到什么

- 有界的 RC、I²C、分压验证不代表任意工程都能自动补全模型、定位根因或自动修版；输入不全或拓扑不符时不给通过结论。
- PCB 能力包括限定条件的路径压降与静态全板直流实验，不支持所有铺铜、任意板卡或全波电磁分析。
- 本公开仓库包含已审查的功能模型、170 款离线来源和对应台架。个人工程、下载的厂商模型原件、模型权重、原始运行日志和本地备份未上传。历史验收中依赖厂商模型或 PDF 的测试需自行按来源取得资料。
- 仓库保留两个带 CC0 许可的公开衰减板及其上游来源；其原有许可和来源见[第三方声明](THIRD_PARTY_NOTICES.md)。

## 许可证

项目原创部分采用 [MIT 许可证](LICENSE)。第三方样例保留原许可；见 [第三方声明](THIRD_PARTY_NOTICES.md)。
