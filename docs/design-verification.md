# 设计验证工作台

## 从原理图开始

在 Windows 仓库根目录启动。原理图、电子元件和板文件在本机处理。原始项目保持只读。

```powershell
python -m pip install requests beautifulsoup4 PyMuPDF Pillow cryptography numpy scipy unicorn==2.1.4
npm ci --prefix firmware --ignore-scripts --registry=https://registry.npmjs.org/
python launch_preview.py
```

按 README 指定 ngspice 共享库。需要多项式受控源时还需随该版本一起安装的 spice2poly.cm。打开[主工作台](http://127.0.0.1:8771/)，导入工程后选择“设计验证”。也可以直接打开[缺模型演示](http://127.0.0.1:8771/design)。导入 .epro 或 .epro2 归档时需要系统中的嘉立创 EDA 专业版 CLI。文件夹格式请选择包含 .eprj3 索引和 sch 的目录，配套 .epcb2 在支持范围内时用于交叉核对。

### 器件工作条件

在主工作台导入可仿真的原理图，选直流扫描或瞬态分析，展开“器件工作条件”。选择位号后填写有依据的要求。电流用 A，例如 1 mA 填 0.001。设置仅用于当次工程会话的结果判读，重新导入需重新设置。交流小信号结果不能用于判断绝对供电。

- 稳压二极管按阴极对阳极电压、流入阴极的电流判读。持续稳压时检查电压和最低工作电流。过压钳位模式允许正常待机，仍检查已提供的钳位上限、功率及电流上限。手册测试电流与最低工作电流分别记录。
- 芯片按电源脚相对本地参考脚的差值判断。推荐范围、绝对上限和使能电平分别显示。线性稳压器检查输入余量、负载和给定的输出上下限。手册典型值只供对照。检查时间窗不屏蔽全程绝对供电超限、反接或稳压管过流、功耗提示。
- “模块与风险”按网络名做标称预检。预检不证明实际供电。工作点告警显示位号、最差采样、触发区间和排查建议。所列区间由采样点组成，不外推采样间的尖峰。缺少引脚、依据或波形时不能判定正常。
- 在“功能验证”中可运行 [稳压管](http://127.0.0.1:8771/design?tab=experiments&test=operating/zener)、[LDO](http://127.0.0.1:8771/design?tab=experiments&test=operating/ldo) 和 [芯片供电](http://127.0.0.1:8771/design?tab=experiments&test=operating/chip) 三个独立示例。指定工作点与完整扫描的提示分开显示。示例电压和电流不代表导入工程的实际激励。

自动判据只适用于 [已登记型号与厂商](../designlab/operating_limits.py) 和可解析的引脚。ES8311 按 [Rev. 7.0 第 8 页](https://dl.espressif.com/dl/schematics/Audio_ES8311.pdf#page=8) 分开检查 AVDD、DVDD、PVDD。稳压滤波支路只检查实际接至负载节点、且有回流依据的电源对。缺少 CE 波形时保留“假设使能”的限制。

### 精度与审核记录

“模型审核”把求解、同参数回代、手册典型值、独立留出点、未验证和偏差分别标明。例如 [ME6210A33 第 5–6 页](https://atta.szlcsc.com/upload/public/pdf/source/20180709/C236680_4A9EFC836B6D96276770F83E6DC5A093.pdf#page=5) 的测试按负载分别扫描输入，取输出降到起始值 98% 时的输入输出差。压差超出上限或模型限流使测试无法完成时保留记录并阻止该候选绑定。工况告警本身不会改变候选模型。

“对照同型号已有版本”按器件身份读取最近 12 个版本，可对照参数、复核问题和最近审核决定。可选的审核备注仅在原工程显示。只有本人批准且勾选保存的合格身份可进个人库，跨工程仍需重新试算和审核。撤销工程绑定与个人库记录分开管理。旧草稿需重新试算才能新绑定。

专项回归命令为 `python -X utf8 -m unittest verify_operating`。

### 模型审核

可选的 [引脚核对、封装组合和参数复核](package-models.md) 支持按实际引脚提取外围元件，并展示适用范围与试算对照。

1. 在左侧选择位号。打开后自动查本机个人库、芯片模板和器件索引。查公开资料会按公开料号及手册链接访问外部网站。批量检索会尝试按组生成独立试算草稿，可以在当前型号结束时暂停。
2. 没有合适资料时，选择“补交资料”“填写参数”或“替代件”。PDF 表格、图片识别结果和粘贴文字都要核对单位及对应工况。识别不了的列保留为缺口。图片识别需要 Windows OCR 和相应语言包。
3. 查看模型来源、各字段默认值、可编辑值、端口与焊盘证据。可说明稳压是否允许外供、开漏输出、使能极性等特性。仅内部使用的稳压器不能直接当作外部供电。只读原厂子电路可切换成可编辑的等效模板。
4. 生成并试算后核对波形与原网表。若有独立工作点，编辑后的模型必须再次满足该判据。确认具体版本和选中的实例才应用至副本。保存为个人库需要单独勾选，跨工程复用仍需确认。选择历史版本可重新试算。仅在当前绑定仍然有效时才能整批撤销。
5. 可以只保留草稿，或运行不依赖该器件的独立支路。同一实例生成较新的试算后，旧版需要重新试算。引脚不全、极性冲突、无法定位的走线或分支不会自动放行。

模型检索使用有明确来源的目录、可读取的公开手册和已支持的厂商适配器。目录命中不代表厂商模型可以直接执行。通用端口、预设时序或虚拟测量端口只用于对应台架。部分 MOS、晶体管和二极管只有静态单点信息，不能验证开关损耗、恢复和热稳定性。某些厂商文件会要求自行下载或提供，仓库不包含其专有载荷。

### AI 与 MCP

不使用云端服务时，工作台可用本机规则。勾选 Astra 时，可选择本机已配置的 Codex 提供方或独立登录模式，固定请求 gpt-6.3-astra 轻度。使用前请核对是否允许提交所列的型号、参数、问题与候选原文。公开检索、上传资料给本机处理和使用 AI 是不同操作。用户自行选择发送的材料，系统保留模型选择回执。没有模型权限时，部分操作会提示回退本机规则，其余可关闭 AI 后复跑。

详见 [AI 联网补模与人工审核](ai-model-recovery.md)。专用按钮可主动搜索网页，必要时复读公开手册或查找其他来源，并自动生成待审核的试算草稿。没有可用型号参数时只生成类别演示。

MCP 的 `rc_design` 提供 overview、find、research、preview、run 五个操作。research 需显式选择公开检索服务，只生成候选与草稿。先用 rc_catalog 和 rc_open 取得会话的工程编号，再用 overview 查看任务键。可读取原始波形。MCP 不提供批准或撤销动作。审核页和 MCP 要使用同一工程来源、图纸组和存储目录才可能共享历史，重新转换产生的文件标识可能不同。

### 功能验证

- 从工程问题生成计划，核对各步工况后运行。支持原图测点回查、同任务历史波形比较、改动项和差值。不同电路的原始数据不进行自动叠加。
- “自选支路”把已绑定的元件放在一个局部网表。选择端口及参考地，确认所有未纳入的负载和控制线。支持直流、交流及瞬态。使用半步长检查瞬态输出偏差。
- 大多数自动专项任务按原图标称值构造边界明确的局部对照。需要使用新批准的模型，请用“自选支路”，或在有模型版本选项的信号链任务里切换到“使用已审核版本”。单独理想试验不会替换工程芯片。
- 根据接线识别电源、反馈、指示灯、两线总线、复位和数字输入等结构。仪器负载加入网表，断点和续跑仅支持固定 RC 结构的源电压改动。重复运行和暂停续跑分别标记。
- 逻辑采集试验分为自编测试程序与核对过摘要的原始固件。GD32E230 用指定 AXF 中的捕获中断、绘图、按键和字符串格式化例程。RP2040 允许有明确复位向量的 UF2、指定映射的 BIN 和支持的 ELF 段。测试程序只在模拟器执行。含未模拟的外设记录时不得推断完整应用已通过。
- 读入两组外部 CSV，用第一组估计时间常数，第二组独立验收，第三组可选。手工对齐只改变预览。保留原始数据摘要、单位、参考端、采样率、负载和误差范围。支持额外读入数字事件。
- PCB 互连仅支持经过脚号和铜段核对的指定路径。双层外层单路径采用显式的理想连续参考面假设。缺层叠或分支未解析时不做这个对照。开关电源台架验证同一负载下的行为、平均和固定占空比开关模型。未建模实际专有补偿、温升与整板电磁耦合。

## 可复现检查

```powershell
python -X utf8 -m unittest discover -p "verify*.py"
python -X utf8 tools/verify_project.py --full-models
python -X utf8 tools/review_matrix.py runs/model-matrix
python -X utf8 tools/independent_circuits.py --out runs/independent.json
python -X utf8 tools/review_sources.py "工程所在目录" runs/sources
python -X utf8 tools/design_batch.py "工程所在目录" --out runs/verification
python -X utf8 tools/check_offline.py runs/verification runs/browser
```

联网核查可为 review_sources.py 添加 `--online`。另用 `python tools/prepare_pdf_checks.py` 取得已核对摘要的两份可选厂商手册。批量验证默认只运行按工程自动识别到的局部任务。工具缺失、固件未提供或参考面假设未确认会记录为阻断或限定试算。自动批处理对铜段使用明确的理想参考面假设。结果目录的“查看波形.html”可离线打开，完整采样为 evidence 目录下的压缩 JSON。报告含工程信息，分享前请先核对。

模型存储默认位于 generated_models/review。可设置 `RC_LAB_GENERATED_DIR` 分开不同测试的本地记录。上传的原始测量和固件仅作本地缓存。临时验证建议使用独立的输出目录。

## 专项来源与边界

- [TI TL072 原厂模型入口](https://www.ti.com/product/TL072)提供 SLOJ067。台架采用 ±15 V。其他供电、厂家和型号须另核对。
- [嘉立创示波器电路教程](https://wiki.lceda.cn/zh-hans/course-projects/microcontroller/32-simple-oscilloscope/circuit-principle-analysis.html)用于对照输入耦合、量程、调理和滞回。原始固件试验使用[作者 V2.0 版本](https://gitee.com/chen11232/GD32E230-Oscilloscope/tree/401d0f1073e0d6db86db17363c8e2bf8849db462/Oscilloscope-V2.0)的 Project/Objects/Oscilloscope.axf。
- [Exlink 作者仓库](https://github.com/physicsexpert/Exlink_Tool/tree/88a6e710e0d1a12d1f56185e48b6f1435d02341b/firmware)中的 pico_sdk_sigrok.uf2 需用户自行选择。RP2040 使用 [rp2040js](https://github.com/wokwi/rp2040js)、经摘要校验的 B1 ROM 和功能级双核握手。USB 仅检查特定采集数据区。
- [收音机项目资料](https://gitee.com/Lichengjiez/ESP32-Ink-Screen-MP3)用于核对音频支路。数字播放、调频接收、屏幕和低功耗仍需固件与实板验证。
