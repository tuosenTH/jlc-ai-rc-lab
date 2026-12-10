# 嘉立创 AI｜六个复杂电路样例

本包有 6 份独立的 V2 SQLite .eprj：10、20、30 个实体元件各两份。只计每页实际实例化的电阻、电容、二极管和三极管；不计导线、网标、地或端口，也不计由仿真设置注入的输入源、电源和探针。图纸用**同名网标**连接分段绘制，读图时按网名跟踪；不是相同布局或线路、仅替换参数的样例。没有 PCB 封装或实物生产资料。

| 文件 | 实体数 | 功能和用料 | 最终验收数据 |
|---|---:|---|---|
| 10A-twin-T-notch.eprj | 10 | 双 T 陷波；6R、4C | 100 Hz～10 kHz 交流扫频；采样谷底 1,584.89 Hz、−53.68 dB；100 Hz / 10 kHz 分别 −0.60 / −1.62 dB |
| 10B-envelope-detector.eprj | 10 | 整流取峰、两级 RC 平滑；6R、3C、1D | 10 kHz、2 V 峰值单频正弦，20 周期；末周期输出均值 1.4478 V、6.12 mVpp 纹波；未验证 AM 包络跟踪 |
| 20A-bjt-audio-amplifier.eprj | 20 | 各有偏置及部分旁路的两级共射；13R、5C、2Q | 9 V 供电，小信号 1 kHz 增益 40.21 dB、相位约 +1.94°；10 Hz 为 27.98 dB；未验证大信号不削顶 |
| 20B-diode-compressor.eprj | 20 | 对称三段二极管软压缩；8R、12D | −5 至 +5 V 直流扫描，近零斜率 0.946 V/V；强信号端斜率 0.252 V/V；±5 V 输入时输出约 ±2.053 V |
| 30A-bjt-schmitt.eprj | 30 | 输入差分开关、正反馈、带低通的输出缓冲；19R、6C、2D、3Q | 5 V 供电、80 Hz 正弦；输出升／降沿的输出中点，对应输入为 2.414 / 1.294 V，回差 1.121 V；输出约 0.117～4.133 V |
| 30B-six-stage-multiplier.eprj | 30 | 六级 BAT54 倍压，含输入串阻和两段输出 RC；4R、14C、12D | 1 kHz、3 V 峰值正弦；第 5、20 周期输出采样均值 4.575、9.971 V，末周期波动 2.627 Vpp；只测启动，不宣称稳态 |

## 在工作台打开
1. 在已运行的原理图仿真工作台，点击“导入 .eprj”或拖入对应文件。
2. 将输入、输出和参考地分别选为 IN、OUT、GND。20A 和 30A 选择 VCC 作为独立供电节点并设 9 V、5 V；其余不接独立供电。
3. 其余条件见 examples/complex-lab/settings.json。网页若没有可编辑的周期数，长时间结果用下方批量命令重现；网页默认几周期的结果不与 20 周期的数据直接比较。

## 精确复现验收
将本 ZIP 的 examples/complex-lab 和 tools 中两个新脚本放入 RC Lab 体验版目录（保留原有文件），依赖同原项目：Windows、支持 SQLite 反序列化的 Python 及本机 ngspice DLL；默认按项目环境查找 DLL。不要覆盖别处同名版本。之后在 RC Lab 根目录：

~~~powershell
python tools/verify_complex_lab.py --out examples/complex-lab/verification.json
~~~

验证器只有在 6 份图纸都存在时才开始。它为验收建立临时服务器（默认 127.0.0.1:8783，可用 --port 修改），使用原应用的实际 /import 与 /sweep 路径和 ngspice DLL；不操作 8767 或 8771，也不读取原候选缓存。独立从 SQLite 记录数、工作台图模型、每颗器件值及引脚网名、连通性到端点数值核验全套。已验证数据文件为 examples/complex-lab/verification.json。要在新目录重生成本组六份文件：

~~~powershell
python tools/make_complex_lab.py --out examples/complex-lab-fresh
python tools/verify_complex_lab.py --dir examples/complex-lab-fresh --out examples/complex-lab-fresh/verification.json
~~~

只做了 RC Lab 后端导入和 ngspice 电气仿真，未在嘉立创专业版桌面客户端单独打开、未进行 PCB 或实体测量。
