# 核对供电与耗流缺项

打开单个场景，在“芯片耗流”中点“核对供电与缺项”。每次核对都会按当前边界重新求解。更换场景、参考地、参数、GPIO 或建议模式后，旧报告自动收起。原图、个人模型和已保存的工况不变。

## 从哪里看起

1. 看顶部的芯片负载数、有手册候选数、本次计入数和可补入数。部分计入包含在本次计入中。明确开路、未接入、供电对待核和没有依据的项目各自列出。
2. 搜索芯片位号、型号、模块、供电脚名称或网络。例如输入 `VREG_VOUT` 可以定位有这个脚的 RP2040。也可以输入关联的旁路电容、串阻或 PROG 电阻位号。
3. 展开一项，检查正端和回流端。网络追踪只沿电阻、电感及已设为导通的开关向外寻找边界，每个可达边界展示一条最短路径。路径示意没有计入二极管的状态，也不能证明供电已建立。实际读数来自求解结果。
4. 点击“查看耗流选项”核对模式、条件、测试电压、典型值和上限。手动选择时保留假设及资料来源，改变耗流数值后清除原来源。多路供电手填时须明确选择等效负载的两个端口。
5. “导出核对记录”保存本机 JSON，含图纸版本、场景摘要、接线依据、候选或已选用的资料、条件与未计项。要保留可以重算的图纸和工况，请另用[保存复算项目](static-studies.md)。

## 批量补值适用范围

只考虑未指定的原器件负载，要求该模式有唯一、正值、无需额外核对的典型值。供电脚须接入唯一的正电源边界，回流须直连参考地，有手册测试电压时还须与边界一致。外部信号、串阻、开关回流、不同电压、上限、模组芯片级参考、复合工作模式和需要额外确认的项目留空。仍需核对温度、时钟、端口和外设状态。

“可补入”是当前建议模式可使用的候选数。若已逐项取消下拉选择，批量按钮只采用仍被选中的建议。手动填写的零电流仍是已指定值，缺失数据保留为空。不能由软件中的零读数推断真实负载为零。

## 本地手册资料

下表页码按 PDF 文件从 1 起算。每个新增来源记录核对时的 PDF SHA-256 和页码。遇到新版手册须先对照版本、表号和引脚。无需随工程分发原厂 PDF。

| 器件 | 使用的资料与限制 |
| --- | --- |
| RP2040 | [表 658，PDF 第 601 页](https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf#page=601)按 DVDD、IOVDD 和 USB_VDD 给出典型平均与最大平均电流。BOOTSEL 活动和空闲可有条件折算。Popcorn、Dormant、Sleep 的缺项不填零。 |
| CH334F | [WCH V2.8 第 19 页](https://atta.szlcsc.com/upload/public/pdf/source/20251203/8637D32ED47CF794A9A8B48356F899BC.pdf#page=19)按 V5 与 VDD33 同接外部 3.3 V 核对。上行速率、下游设备数和上拉状态影响耗流。外接设备的电源需求另计。 |
| MCP4017T-103E/LT | [Microchip DS22147A 第 4 页](https://ww1.microchip.com/downloads/en/devicedoc/22147a.pdf#page=4)的 IDD 测试电压为 5.5 V。按注 8 另核电阻网络电流。 |
| XD7660 | [信路达 Rev 2.3 第 3 页](https://voron.ua/files/pdf/XINLUDA/XD7660.pdf#page=3)中 5 V、25 °C 的自由振荡数据仅作芯片自身参考，RL 条件缺字。没有套用下一页单位不清的条目，没有生成负电源。 |
| LTH7R. | [富满 V1.2 第 3 至 4 页](https://atta.szlcsc.com/upload/public/pdf/watermark/20200922/C841234_3C53FAF5AD8735FEFC41B6316B95ED82.pdf#page=3)的充电工况指定 10 kΩ。按注 3，ICC 包含 PROG，未包含流入电池的 BAT 电流。概述和电气表的待机值有差异，保留待核提示。 |
| CH224K | [WCH V2.1 第 14 页](https://atta.szlcsc.com/upload/public/pdf/source/20250227/6D68A1393FFD6E9F0B2393231A5DDBA5.pdf#page=14)列出并联稳压和吸收能力。没有把 Q/A 的 ICC 或 K 型的并联吸收能力作为芯片耗流。 |

### RP2040 分轨折算

只有各组物理引脚次序、名称、连接和未连接标记都通过核对，VREG_VOUT 与两个 DVDD 同网，VREG_VIN、IOVDD、USB_VDD、ADC_AVDD 共享同一个输入，且内核网络除直接对地电容外没有其他支路和边界源，才允许按片内线性稳压器折算。外部内核电源及不同输入域须单独建模。改变网络或电源连接后旧的折算依据会失效。

以 BOOTSEL 的 USB 活动为例，典型平均分项为 9.4、1.2、1.4 mA。把稳压器负载电流近似为内核电流，输入侧这三项之和为 12 mA。DVDD 只计一次。原厂数据在数秒内平均，各项最大平均值也可能出现在不同条件。该估算未计入 ADC_AVDD、稳压器自身耗流、Flash 和其他外设，不能用来验证瞬态供电能力。[供电方式和线性稳压说明见第 152 页](https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf#page=152)。

[原厂图 20](https://pip-assets.raspberrypi.com/categories/814-rp2040/documents/RP-008371-DS-2-rp2040-datasheet.pdf#page=155)在稳压器输入与输出脚附近各指定一颗 1 µF 电容。工具逐颗列出同网电容，并在有 PCB 证据时核对芯片引脚、电容两端和标称值。多个 100 nF 并联不会自动当作已找到一颗 1 µF。存在同网候选也要核对位置、回路、有效容值和装配情况。

### CH224K 并联稳压

仅在 VDD 供电串阻和 VBUS 检测串阻都唯一且来自同一电源时估算。给定输入高于稳压区间上端时，分别代入手册给出的 VDD 低端、典型值和高端。串阻电流为 `(Vin − VDD) / R`，功耗为 `(Vin − VDD)² / R`。是否进入稳压区仍取决于芯片耗流和其他实际条件。估算不写入网表，不能倒推协议、芯片耗流或整机电流。

## 接口与复验

`POST /design/static_supply` 使用本地设计接口，字段为 `project`、`scenario` 与可选的 `mode`（`active`、`idle` 或 `sleep`）。`scenario` 沿用当前图纸的版本、地、边界、器件设置及 GPIO。MCP 的 `rc_design` 选择 `action=static_supply`，将上述 `scenario` 和 `mode` 包成一个 JSON 字符串传给工具的 `scenario` 参数。按 `offset` 分页读取，每页最多六项。复算副本仅支持本机核对。

从仓库根目录运行以下命令，测试使用合成电路和临时数据库。

```powershell
python -X utf8 -B -m unittest verify_static_supply verify_static_loads verify_static_matrix verify_static_studies
```
