# RP2040 功能级时序

在仓库根目录运行 `npm ci --prefix firmware --ignore-scripts` 安装锁定的 rp2040js，再运行 `python -X utf8 -m unittest verify_firmware_timing verify_mixed verify_interaction`。随附程序从应用入口运行，未向硬件下载。

```python
import cosim
result = cosim.run(
    dict(samples=12, clock_Hz=125000000, breakpoints=[2, 7],
         buffer='none', period_budget_s=10e-6, watchdog_s=25e-6),
    None, dict(gpio=2, adc=0),
    [dict(time_s=1.003e-6, changes=[dict(kind='firmware', target='IRQ0', value='trigger')])])
print(result['instruction_count'], result['gpio_edges'], result['worst_events'])
```

* 时间线的秒值含 `reset_release_s`。原始模拟器纳秒读数和 PWL 以首次释放复位为零点。只支持一次释放。内置程序把 IRQ0 指向立即返回的测试向量，记录请求与实际异常入口的时间差。模拟器的异常开销不能用于板级截止时间认证。
* `cycle_time` 是一个仿真时钟周期的秒数。控制周期由两次 ADC 请求的时间差计算。每次 ADC 记录请求前电压、量化码、完成时刻和半步长重放得到的完成时电压。GPIO 的 PWL 使用 5 ns 斜坡。内置程序复查回读与上下阈值判决，重放偏差超过 2 mV 时停止。
* `breakpoints` 按从零开始的采样编号暂停内置程序，核对 PC、指令数和电平后续跑。外部映像可用 `pc_break`。超时、总周期上限、间隔预算及每次转换完成时喂狗均为独立监视判据，不改写芯片状态。
* 原图场景用 `experiments.run(graph, 'firmware_timing', dict(scenario=sc))`。在场景中填写 `firmware.settings` 和 `firmware.port_map`。内置台架需要 3.3 V、一个输出脚和 ADC0。系统按场景版本记录结果，原图本身不会被改写。

## 外部映像

直接调用时第二个参数为含 `raw` 字节、`format`（uf2、elf 或 bin）、`target`（RP2040）、`sha256`、`source`、`conditions` 的字典，BIN 另需 `base`。场景的 `firmware.image` 只引用已确认的本机映像库，省去 raw。核对格式、向量、段边界和摘要后交给现有执行器。启用 `bootrom=True` 只读取已缓存且摘要正确的 ROM。

默认只观察应用入口和实际事件。遇 ADC 请求停下。单核简单控制程序可加 `couple_adc=True, samples=7, steps=30000`，每次用已知 ADC 码重放确定性前缀，再用 GPIO 驱动 ngspice 计算下一个采样值。最多 16 个样本、累计预算 800 万条指令。只支持 ADC0 且首次驱动由低变高。遇到未知初态、双核、截断或不一致立即停止。双核原始映像仅作功能观察，时钟抖动、其他外设、竞争时序和真实板级中断均未验证。
