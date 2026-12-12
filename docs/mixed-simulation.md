# 芯片、单片机及联合仿真

本轮增加三种独立试验和两种工程内检查。仿真使用本机 ngspice 与 rp2040js。数值是指定模型和工况的计算结果，没有进行实板测量。分析不依赖在线模型。

## 启动与复现

已按主 README 安装 ngspice 和 Python 后，安装 Node.js 18 以上版本。在仓库根目录执行以下命令。独立模拟芯片台架不要求安装 Node.js。

```powershell
npm ci --prefix firmware --ignore-scripts --registry=https://registry.npmjs.org/
python -X utf8 -m unittest verify_mixed
python launch_preview.py
```

浏览器打开 [芯片模型台架](http://127.0.0.1:8771/agent?lab=chip)、[单片机执行](http://127.0.0.1:8771/agent?lab=mcu) 或 [固件联调](http://127.0.0.1:8771/agent?lab=joint)。端口按启动参数调整。浏览器复测需要 Playwright 与 Edge，另开终端执行 `python -X utf8 tools/check_mixed.py 8771 runs/mixed`。

自己的工程从工作台「导入工程」打开。对于 .epro 和 .epro2，需安装嘉立创专业版，并将 lceda-pro 加入 PATH。工作台在本地临时目录转换副本，多个原理图组会出现选择框。进入「AI 诊断」的「检查方式」查看「芯片与有源支路」和「单片机与模拟电路联调」。只有提取到相应候选才显示入口。已保存的板级连接和单独试算的设置分开记录。仅导入可信的本地工程。

## 28 个独立台架

[模型注册表](../chip_models.py)记录参数、来源网址和台架。下表按具体型号或电压版本计数，同一系列可共用一个行为模板。每项都执行了独立 ngspice 检查。型号与家族近似不构成厂商精度保证。

| 类别 | 型号 | 复核内容 |
|---|---|---|
| 运放 16 个 | TL071、TL072、TL074、LM358、LM324、NE5532、OPA197、OPA2197、OPA4197、TLV9001、TLV9002、TLV9004、MCP6001、MCP6002、MCP6004、LMP7721 | 用典型增益带宽积和压摆率构造单极点模型，跟随器的 −3 dB 截止频率与参数相差须小于 2% |
| 比较器 4 个 | LM393、LM2903、LM339、LM2901 | 开集电极模型、输出高低和上拉。假设导通 20 Ω，未模拟传播延迟 |
| 稳压器 3 个 | ME6211C33M5G-N、LM1117-3.3、LM1117-5.0 | 固定压差和假设输出内阻的带载直流工作点 |
| 降压 3 个 | TPS5450、TPS5450-Q1、LM2596-5.0 | 稳态目标和负载。未执行开关级仿真 |
| 监测及数字变阻器 2 个 | INA226、MCP4017-103 | 差分压降、有符号饱和量化和静态码值电阻。未执行 I²C 协议 |

数据取自公开资料，例如 [TL072](https://www.ti.com/product/TL072)、[LMP7721](https://www.ti.com/lit/ds/symlink/lmp7721.pdf)、[MCP6002](https://www.microchip.com/en-us/product/MCP6002)、[LM393](https://www.ti.com/lit/ds/symlink/lm393.pdf)、[ME6211](https://www.lcsc.com/product-detail/C82942.html)、[TPS5450-Q1](https://www.ti.com/lit/ds/symlink/tps5450-q1.pdf)、[INA226](https://www.ti.com/lit/ds/symlink/ina226.pdf) 与 [MCP4017](https://www.microchip.com/en-us/product/MCP4017)。共模、失调、温漂、噪声、过载恢复、功耗及保护均不能由这些台架完整验证。调节器输出假设串联 50 mΩ；Buck 另预留 0.5 V。LDO 的固定压差随电流变化的误差未校正。

## 从原理图提取

[提取器](../chip_sections.py)使用明确的型号别名、物理脚号、正负输入功能、供电和网络连接。拆分单元只有在料号一致、脚号不冲突且角色相符时才参与检查。未匹配部分仍保留在原图预检中。28 个台架中仅有具备匹配规则和足够连接证据的子集能自动提取。网表用内部节点名，下载 JSON 可查回原始引脚、网络、边界和假设。

- 示波器的 TL072 两级放入同一网表。第一级同相输入替换为 1 kHz、0.1 V 峰值的正弦激励。保留级间 20 kΩ、反馈 10 kΩ 和同相分压，未装的可选电容不参与。理论中心约 2.5 V，反相增益 −0.5。报告中的峰峰值比为正值。比较器独立检查保留反馈与上拉。华冠 LM393 仅按同系列功能近似，参考 TI 的 V+−1.5 V 共模上界触发提示，原厂范围需复核。
- 收音机按使能已有效计算 ME6211 到后级 10 Ω、1.2 μF 支路。用 330 Ω 电阻近似下游，滤波电容从 0 V 起算，未建模音频芯片内部、LDO 限流或启动过程。
- Exlink 功率控制板可检查 TPS5450-Q1 与 MCP4017-103 的稳态反馈。数字电位器码 64，假设 0 Ω 跳线已装、NC 不装，输入 12 V、负载 100 Ω。INA226 按外接试验电流检查 R28 的差分压降。原图 DC+5V 的驱动冲突提示仍需核对。
- 公开 [Wavie](https://github.com/reefmetrics/wavie-hardware) 工程的 LMP7721 两个模块保留反馈电阻和反馈电容。正端使用中点参考，反相输入支路的外端使用测试源。两条支路不计为完整传感器功能。

## MCU 与反馈

[测试程序](../firmware/control.c)以 ARM Thumb 机器码运行于 [rp2040js](https://github.com/wokwi/rp2040js) 1.4.3。测试夹具设置 Flash 入口、栈、时钟和 SRAM 参数。程序写 SIO 使能选定 GPIO，启动 ADC0 单次转换，等待 READY，读取结果，在码值不大于下限时置高，不小于上限时置低。程序逐次保存读回值和转换计数。寄存器规格参考 [RP2040 数据手册](https://datasheets.raspberrypi.com/rp2040/rp2040-datasheet.pdf)。

独立台架使用预设 ADC 序列。联合台架执行一个 CPU 核，记录 GPIO 翻转时刻。每次 ADC 转换开始，用截至该时刻的全部边沿生成 ngspice PWL，重新从 0 时刻积分，避免切片重置电容及运放内部状态。再按 0–3.3 V、12 位量化回送 ADC，推进下一次固件判决。最后用减半最大步长的完整波形重新采样，偏差超过 2 mV 或判决不一致即阻断。模拟器指令周期是近似值，未进行硬件时序认证。

默认使用 125 MHz、GPIO2、3.3 V、5 ns 边沿、25 Ω 引脚驱动、33 Ω 串联、外接 1 kΩ 与 22 nF、100 kΩ 并联负载、MCP6002 跟随器、上下阈值 2855 和 1240。在 32 次采样中约翻转 7 次。改成 47 nF 时约 4 次。把 22 nF 电路负载改为 100 Ω，会达不到高阈值。原图模式可选 RP2040 输出端口或用虚拟 RP2040 外接已识别的 RC 支路。两种模式都显式增加返回 ADC0 的测试路径。

当前未运行原始板卡程序、Boot ROM、第二核、USB 协议、ESP32 或 STM32 固件。无法由原理图推断程序。运行的是代码库内置、可重新编译的专用测试程序，不支持任意固件上传。使用 Zig 0.14.1 可执行 `python firmware/build.py "zig.exe 的绝对路径"`，重建带源码和镜像 SHA-256 的 control.json。重建后须复测，产物只用于模拟器。

## MCP 和批测

- `rc_catalog` 列出型号。例 `rc_experiment({"mode":"chip","model":"LM358"})`。
- `rc_experiment({"mode":"mcu","samples":32})` 执行单机程序。`rc_experiment({"mode":"joint","c_nf":47})` 进行独立联合试验。
- 对工程先用 `rc_open` 和 `rc_inspect` 获取 chips 和 modules，再传 project 与 module。普通芯片用 integrated，GPIO 或 RC 反馈用 joint。用 `rc_waveform` 按 run_id 和 case 取回波形。直流工作点只返回 metrics。
- `python tools/check_mcp.py "工程目录" --schematics-only --out runs/project-verify` 逐组执行，单独统计局部测量、整图阻断和失败。去掉 `--schematics-only` 还会检查目录中的独立板文件。配置了用户工程基线的完整回归会检查模块集合是否退化。
