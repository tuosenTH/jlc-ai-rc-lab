# RC Lab 动态、热、射频、USB 与实测闭环实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在 RC Lab V2.8 静态直流基线之上，建立固件时序、上电浪涌、热、射频/信号完整性、USB 负载和实测电流六类可复验工作流。

**Architecture:** 保留现有静态工作点作为每个场景的初始条件。新增统一的时间线场景格式，由 ngspice 瞬态引擎承担模拟电路，rp2040js 和已有固件执行器承担可核验的 MCU 行为，热部分先采用集中参数热 RC，射频部分先做 AC/传输线/Touchstone 导入，实测数据通过带元数据的 CSV 进入校准闭环。每个结果必须带工程版本、模型来源、假设、未解决项和可重放输入。

**Tech Stack:** Python 3.14、ngspice、现有 `designlab` 模块、rp2040js、现有浏览器工作台、CSV/JSON/HTML 离线报告。

**Spec:** `docs/superpowers/plans/2026-12-26-dynamic-validation-simulations.md`

## Global Constraints

- 静态结果、瞬态结果、热结果、射频结果和实测结果分开标注，不能把仿真称为实物验证。
- 所有外部模型、手册参数、固件映像、Touchstone 文件和实测 CSV 保存 SHA-256、来源和适用条件。
- 缺少供电、负载、控制状态、PCB 层叠、热阻或测量元数据时停止对应计算并报告缺项。
- 每次复算绑定原理图版本和场景版本，版本不匹配时拒绝载入旧结果。
- 保持现有 V2.8 静态回归通过，新增功能不能静默修改原图和已有保存工况。
- 用户工程、固件和实测文件默认只保存在本机运行包，不自动公开。

## Review Focus

- 固件执行时间和模拟时间必须使用同一时间基准，测试断点前后 GPIO、ADC 和外部电路状态要一致。测试归入任务 3。
- 启动浪涌不能把理想电源替代为无限能量源，必须显式建模电池内阻、ESR、软启动和限流。测试归入任务 4。
- 热模型不能用稳态功耗直接代替结温瞬态，必须区分功率、热阻、热容和环境温度。测试归入任务 5。
- 射频结果必须说明参考阻抗、层叠、端接和是否使用实测 S 参数。测试归入任务 6。
- USB 电流必须区分总线枚举、空闲、周期传输、满速负载和外设供电，不能由协议包数量直接推导整机电流。测试归入任务 7。

### Task 1: 修复基线并建立共享场景格式

**Files:**
- Modify: `verify_static_coverage.py`
- Create: `designlab/scenario_timeline.py`
- Create: `designlab/evidence.py`
- Modify: `designlab/experiments.py`
- Modify: `designlab/api.py`
- Test: `verify_scenario_timeline.py`
- Test: `verify_static_coverage.py`

**Interfaces:**
- `scenario_timeline.validate(scene, graph_revision) -> dict`
- `scenario_timeline.expand(scene) -> list[dict]`
- `evidence.fingerprint(path_or_bytes) -> str`
- 统一场景字段包括 `revision`, `states`, `events`, `sources`, `loads`, `models`, `measurements`。

- [ ] 删除 `verify_static_coverage.py` 末尾多余的字面量 `\\n`，先让源码副本可以直接编译。
- [ ] 为时间线写失败测试，覆盖事件逆序、重复时间、缺失参考地、版本摘要不一致和未知状态拒绝。
- [ ] 实现时间线验证和离散事件展开，保留每个事件的来源和单位。
- [ ] 将场景摘要接入 `experiments.run` 与离线 JSON，旧静态场景仍走原有路径。
- [ ] 运行 `python -m py_compile verify_static_coverage.py designlab/scenario_timeline.py designlab/evidence.py`。
- [ ] 运行现有静态测试并提交 `fix: add versioned simulation scenario schema`。

### Task 2: 统一瞬态网表和波形指标

**Files:**
- Create: `designlab/transient.py`
- Modify: `dynamic_models.py`
- Modify: `designlab/continuous.py`
- Modify: `designlab/experiments.py`
- Create: `verify_transient.py`

**Interfaces:**
- `transient.solve(deck, stop_s, step_s, probes, events=None) -> dict`
- `transient.crossings(rows, signal, level, direction) -> list[dict]`
- `transient.metrics(rows, probes, limits) -> dict`

- [ ] 写 RC、PWL 电源、阈值交越和停止时间的失败测试。
- [ ] 复用 `dynamic_models.solve_case`，统一步长、收敛、有限值和终止时间检查。
- [ ] 将峰值、过冲、建立时间、上升/下降时间、积分电荷和能量作为标准指标。
- [ ] 把现有 `continuous.py` 的暂停、改源、续跑和重放接入统一结果格式。
- [ ] 运行 `python -m unittest verify_transient verify_static_dc`，并检查步长减半结果在设定容差内。

### Task 3: 固件时序与控制闭环

**Files:**
- Modify: `designlab/firmware.py`
- Modify: `cosim.py`
- Modify: `designlab/experiments.py`
- Modify: `lab_control.py`
- Create: `verify_firmware_timing.py`
- Create: `docs/firmware-timing.md`

**Interfaces:**
- `cosim.run(settings, firmware_ref, port_map, timeline) -> dict`
- 输出 `instruction_count`, `cycle_time`, `gpio_edges`, `adc_samples`, `interrupts`, `watchdog`, `reset_reason`。

- [ ] 先支持 RP2040 UF2/ELF 的已验证固件、复位、单核或明确的双核边界和 GPIO/ADC 端口映射。
- [ ] 将固件事件时间映射到瞬态网表的 PWL 或受控源，保留采样前后的模拟状态。
- [ ] 增加中断、延迟、超时、GPIO 竞争和 ADC 阈值翻转测试。
- [ ] 把原有 `cosim.py` 的 2 mV 重放误差检查扩展为周期预算和最坏事件表。
- [ ] 报告明确列出未模拟的时钟抖动、未使用外设、第二内核和真实板级中断。

### Task 4: 上电时序与启动浪涌

**Files:**
- Create: `designlab/startup.py`
- Modify: `designlab/power.py`
- Modify: `designlab/static_supply.py`
- Modify: `designlab/experiments.py`
- Create: `verify_startup.py`
- Create: `docs/startup-surge.md`

**Interfaces:**
- `startup.build_case(graph, scenario) -> dict`
- `startup.run(graph, scenario) -> dict`
- 输出 `rail_rise_time`, `peak_input_current`, `inrush_charge`, `brownout_window`, `enable_order`, `settling_time`。

- [ ] 把电池内阻、连接线电阻、电容 ESR/ESL、LDO/DC-DC 软启动、限流和 EN 门限列为显式输入。
- [ ] 先实现 RC/LDO/负载阶跃和多路电源排序，未知芯片内部启动行为保留为待核项。
- [ ] 添加上电顺序错误、两路电源争用、欠压复位和负载突加测试。
- [ ] 通过最坏初始电压、最大负载和最大电容三个角点生成离线报告。
- [ ] 用示波器实测的 VIN、各电源轨和 RESET 波形做一次留出对照，仿真和实测分别列出。

### Task 5: 热和结温估算

**Files:**
- Create: `designlab/thermal.py`
- Create: `designlab/thermal_models.json`
- Modify: `designlab/experiments.py`
- Modify: `designlab/static_power.py`
- Create: `verify_thermal.py`
- Create: `docs/thermal.md`

**Interfaces:**
- `thermal.solve(power_trace, model, ambient_C) -> dict`
- `thermal.steady_state(power_W, theta_JA_C_per_W, ambient_C) -> float`
- 输出 `Tj_peak`, `Tcase_peak`, `thermal_margin_C`, `time_to_limit`, `steady_state_C`。

- [ ] 第一版采用结点热 RC，支持 `Rtheta_JA`, `Rtheta_JC`, `Ctheta`, 铜面积、环境温度和功率时间线。
- [ ] 将 LDO、DC-DC、MOS、LED、电阻和芯片耗流转换为热功率，禁止把缺少效率的转换器功率当作实测。
- [ ] 支持稳态、启动脉冲、周期负载和最坏温度四种工况。
- [ ] 用解析阶跃响应和能量守恒写测试，再用热像仪或热电偶数据做留出校准。
- [ ] 报告必须显示热阻来源、封装/PCB 假设和是否达到结温上限，不能输出整板 CFD 结论。

### Task 6: 射频和信号完整性

**Files:**
- Create: `designlab/rf_lab.py`
- Create: `designlab/touchstone.py`
- Modify: `instrument_lab.py`
- Modify: `designlab/interconnect.py`
- Modify: `designlab/experiments.py`
- Create: `verify_rf.py`
- Create: `docs/rf-signal-integrity.md`

**Interfaces:**
- `touchstone.read(path, expected_ports=2) -> dict`
- `rf_lab.ac_sweep(graph, scenario) -> dict`
- `rf_lab.touchstone_cascade(files, source_Z, load_Z) -> dict`
- 输出 `S11`, `S21`, `return_loss_dB`, `insertion_loss_dB`, `group_delay`, `rise_time`, `impedance_assumption`。

- [ ] 先复用 `instrument_lab.py` 的 AC 小信号台架和 `interconnect.py` 的分段 RLC 走线模型，支持 50 Ω 端接和明确层叠。
- [ ] 实现 Touchstone S1P/S2P 读取、频率单位、参考阻抗、端口顺序和文件摘要校验。
- [ ] 通过理想 50 Ω 直通、串联电阻、LC 谐振和已知传输线四个夹具测试解析结果。
- [ ] 对天线、PA、匹配网络和多层耦合保留“需 HFSS/实测 S 参数”的状态，先支持导入结果再讨论全波求解。
- [ ] 报告同时给出频域结果和由边沿频谱得到的时域指标，明确未计入连接器、过孔、耦合和辐射损耗的部分。

### Task 7: USB 外设工作负载与功耗

**Files:**
- Create: `designlab/usb_model.py`
- Modify: `designlab/capture.py`
- Modify: `designlab/firmware.py`
- Modify: `designlab/current_models.py`
- Modify: `designlab/experiments.py`
- Create: `verify_usb.py`
- Create: `docs/usb-load.md`

**Interfaces:**
- `usb_model.schedule(device, descriptors, traffic, host) -> dict`
- `usb_model.power_trace(schedule, current_model) -> dict`
- 输出 `enumeration_time`, `frame_utilization`, `endpoint_events`, `buffer_occupancy`, `device_current`, `bus_current`。

- [ ] 第一版明确 USB FS/HS、设备类、端点最大包长、帧/微帧、主机轮询和 DMA 缓冲区。
- [ ] 支持枚举、空闲、周期传输、持续满载和挂起/恢复五种场景。
- [ ] 将协议事件与芯片工作模式耗流绑定，区分 USB PHY、CPU、DMA、外部设备和板上电源轨。
- [ ] 复用现有 `capture.py` 的 PIO/DMA/CDC 结果，同时把当前“未验证最高采样率和真实 USB 带宽”的限制保留在报告中。
- [ ] 用固定描述符和固定包序列测试 NAK、STALL、超时、缓冲溢出和电流积分。

### Task 8: 实测电流校准闭环

**Files:**
- Create: `designlab/current_calibration.py`
- Modify: `designlab/calibration.py`
- Modify: `designlab/measurements.py`
- Modify: `designlab/experiments.py`
- Create: `verify_current_calibration.py`
- Create: `docs/current-measurement.md`

**Interfaces:**
- `current_calibration.read_csv(path, metadata) -> dict`
- `current_calibration.align(measurement, events) -> dict`
- `current_calibration.compare(simulation, measurement, holdout=None) -> dict`
- 输出 `mean_A`, `peak_A`, `state_current_A`, `rmse_A`, `max_error_A`, `uncertainty_A`, `coverage`。

- [ ] 规定 CSV 必须包含时间、通道、电流或分流电压、采样率、量程、探头/分流器、温度、供电电压和状态标签。
- [ ] 增加零点校正、分流器压降修正、探头带宽、时间对齐、重采样和不确定度传播。
- [ ] 将实测状态标签映射到统一时间线，分别比较启动、待机、工作、USB 传输和睡眠。
- [ ] 使用一份记录拟合，另一份记录留出验证，禁止只用同一条波形自证。
- [ ] 生成“仿真预测、实测均值、峰值、误差和原因”的离线报告，并把无法解释的差异转为待核项。

### Task 9: 四项目集成验收与 V2.9 交付

**Files:**
- Modify: `docs/verification.md`
- Create: `verify_dynamic_suite.py`
- Create: `docs/dynamic-validation-report.md`
- Create: `work/` 下的本机复验记录和哈希清单

- [ ] 为 BK7258、微澜、收音机和 Exlink 各建立至少一个启动、一个稳定工作和一个 USB/信号相关场景。
- [ ] 先跑现有 V2.8 静态覆盖，再跑瞬态、固件、热、RF、USB 和实测校准测试。
- [ ] 对每个项目输出已求解、停算、缺模型、缺测量和超出适用范围的数量。
- [ ] 重新生成源码包、运行包、离线 HTML、JSON/CSV 和 SHA-256，检查运行包与仓库提交的文件清单。
- [ ] 只有所有报告、版本绑定、包校验和未完成项清单齐全后，才把版本标记为 V2.9 候选。

## 实施顺序

1. 任务 1 和任务 2。先修复基线，统一场景、波形和证据格式。
2. 任务 3 和任务 4。它们最接近现有 `cosim.py`、`continuous.py` 和电源模型，先完成固件与上电闭环。
3. 任务 5。把现有功率结果转换成热 RC，先得到可解释的温升上界。
4. 任务 7。先做 USB 工作负载和电流模型，再连接真实采样数据。
5. 任务 6。先做 AC、分段 RLC 和 Touchstone 导入，全波射频交给 HFSS 或其他专用工具。
6. 任务 8 和任务 9。用实测数据校准和留出验证，最后封装交付。

## 第一阶段交付判据

- 固件时序至少能输出 GPIO 边沿、ADC 采样、指令数和周期时间。
- 上电仿真至少能输出峰值输入电流、各电源轨上升时间和欠压窗口。
- 热模型至少能输出功率时间线、结温峰值和热余量。
- RF 第一版至少能输出指定网络的 AC 或 Touchstone 结果，并保留参考阻抗和层叠假设。
- USB 第一版至少能输出枚举、空闲、传输和挂起四种负载下的设备电流曲线。
- 实测闭环至少能导入一份带完整元数据的电流 CSV，并生成独立留出误差。

