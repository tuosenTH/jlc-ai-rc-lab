# 可复验验收

先按 [启动说明](../README.md) 配好兼容的 ngspice DLL。从仓库根目录运行 `python tools/verify_project.py`，可执行基础、器件、仪表、EDA 验收和公开库清单检查。可用 `--full-models` 追加全部模型台架与独立 RLC 数值对照。也可以分别执行下列基础命令：

```powershell
python -m unittest verify
python verification/contest-circuit/test_measurements.py
python verification/contest-eda/test_contest_eda.py
python verification/contest-divider/guards.py
```

第三条核对本地样例与已保存的原生 Protel2 网络记录，不代表重新跑了嘉立创原生客户端；第四条包含缺少条件、不匹配拓扑及无合格标准阻值的拒绝路径。脚本写出的本地证明文件与运行日志默认忽略。

## 三个闭环从浏览器复跑

脚本直接驱动 Windows 版 Microsoft Edge（默认安装路径）并核对实际 HTTP 结果、ngspice 数值、ZIP 与修订项目拓扑。先安装 `python -m pip install playwright`；另开一个 PowerShell 启动 `python launch_preview.py --port 8799`（不影响 8771 的预览）。

| 命令 | 独立核对 | 预期 |
| --- | --- | --- |
| `python verification/contest-i2c-closure/live_test.py 8799` | 一阶充电曲线的 30%–70% 上升时间；复验包重导入 | 4.7 kΩ → 2.4 kΩ；最坏上升时间约 501.77 ns → 256.22 ns，低于 300 ns；核对灌电流预算。 |
| `python verification/contest-rc-closure/test_rc.py 8799` | 公式 1/(2πRC) 与温度/容差独立对照；重导入 | 100 nF → 160 nF；温度 −20 至 70 °C 下约 927.97–1070.19 Hz，落入 900–1100 Hz。 |
| `python verification/contest-divider/browser_test.py 8799` | 独立算带载输出和空载电流；重导入 | 10 kΩ/10 kΩ → 1.5 kΩ/1.5 kΩ；10–100 kΩ 负载约 2.256–2.556 V，最大空载 1.717 mA。 |

上述浏览器测试使用规则解析。另选 GPT-6.3-Astra 轻度 才能核验模型调用，必须区分模型实际被调用和规则回退。表中给出的全是软件比较，不是台架实测。其他项目只在拓扑受支持并且条件齐全时执行；对用户导入的工程，推荐值是在临时仿真副本里验证，不会回写上传的原文件。

## 公开仓库的建模实验室

按 README 安装资料读取依赖并启动 8799 服务，运行 `python tools/check_clean_model_lab.py 8799`。浏览器加载 B0520W（C7428000）并运行 ngspice，正向压降约为 0.385 V。带公开模型库的克隆应显示 170 个样本且报告可下载；若某份最小部署没有 `datasheet_lab`，则显示内置的一个备用样本，下载区隐藏，报告端点返回 HTTP 404。

## 本地手册到整张原理图

启动预览服务后运行 `python tools/check_manual_model_lab.py 8799`。该脚本用自建 PDF 测试页走完原文选择、确认、生成、保存、重载、绑定和原理图仿真，并检查台架压降约 0.385 V。也可在端口后传入 B0520W 手册的本地路径，用其中的同型号原文验证。

## 入库时的干净克隆验收

2026-12-10（UTC+08:00）：以 Git 提交 816b6c0 在独立克隆运行以上测试。21 项单元测试通过，1 项依赖非仓库个人工程的可选测试跳过；分压拒绝路径通过。三条 Edge/ngspice 闭环均通过，核对了独立公式、复验包及修订后项目。未在该轮测试任意真实项目、Qwen 或整板求解。

## 触点、工况和走线复验

在仓库根目录运行 `python -X utf8 -m unittest verify_assisted -v`。测试覆盖闭合、断开与定时触点、参考地不唯一、矩阵检测行、走线顺序、缺失参考面、分支、过孔，以及原理图脚号错误等情况。

浏览器进入 `/trace`，点「I²C 原理图与 PCB 配对样例」。配对用的 `verification/contest-pcb/i2c-test.epcb2` 是为测试专门构造的 60 mm SDA 走线，电路参数取自 `verification/contest-circuit/fixtures/i2c`。R1.2 与 CBUS.2 在同一 SDA 网，另两个端点分别接 VDD 和 GND。保留 3.3 V、100 pF、1 ns 输入边沿，铜厚 35 μm，假设连续参考面间距 0.2 mm、相对介电常数 4.2。将串联电阻改为 3400 Ω 后运行。预期 30%–70% 上升时间约从 288.08 ns 增至 303.72 ns，越过设定的 300 ns 上限。改为 3300 Ω 后约为 294.78 ns。该测试只核对指定负载及上升沿，器件灌电流、工差和实际板材需要单独检查。

计算采用 [Hammerstad–Jensen 准静态微带线模型](https://qucs.github.io/tech/node75.html)，以薄带近似得到特性阻抗 Z₀ 与传播速度 v。每段按 R = ρℓ/(wt)、C = ℓ/(Z₀v)、L = Z₀ℓ/v 计算。ngspice 对同源、同负载的两条支路同时求解，取第一次向上跨越两个阈值的时刻之差。几何取板文件，介质和参考面连续性为明确的测试假设。未计入焊盘、临近导体耦合、过孔及高频损耗。将 30%–70% 理想值与 RC 解析值 R·C·ln(7/3) 对照，脚本另核对铜截面电阻和走线连续性。
