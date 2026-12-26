# 从电流 CSV 到留出误差

`python -X utf8 -m unittest verify_current_calibration` 使用两组独立生成的数据验证处理流程。夹具中的电流、温度和误差不能用于实际项目的性能结论。

## 输入

CSV 编码用 UTF-8，第一行写 `time_s,channel,current_A,state`。分流器输入将 current_A 换成 shunt_V。每个文件只含一个通道、一次完整采集，采样时刻严格递增，间隔偏差不得超过声明周期的 1%。至少需要 3 行。时间以秒、量程以安、带宽以 Hz 表示。元数据可以在 CSV 中作为恒定列重复，也可以由第二个参数提供。两处同名字段要一致。

* 文件元数据包含 source、conditions、capture_id 和 kind。kind 取 synthetic 或 measurement。可给出 sha256 核对原始字节。
* 每次提供 channel、sample_rate_Hz、range_A、temperature_C、supply_V、probe、probe_gain、bandwidth_Hz、response 和 gain_uncertainty。响应模型 flat 假设通带平坦，single_pole 按带宽对预测序列施加一阶低通。增益不确定度为相对量。
* 电流探头填写 zero_A、noise_A。分流器填写 zero_V、noise_V、shunt_ohm、shunt_tolerance。先减零点再除以测量增益。分流电压再除以阻值求电流，被测端电压为电源电压减去分流压降。未对被测设备受压降影响后的行为作未经验证的补偿。
* 零点来自独立空载校零。噪声、增益、阻值按独立标准不确定度合成，未计入模型偏差和拟合参数协方差。

## 复算

```python
from designlab.current_calibration import read_csv, align, compare
from verify_current_calibration import data
events, simulation, meta, a, b = data()
fit = align(read_csv(a, meta), events)
holdout = align(read_csv(b, meta | dict(capture_id='B')), events)
report = compare(simulation, fit, holdout)
print(report['state_metrics'], report['raw_rmse_A'], report['rmse_A'])
```

时间线事件给出 time_s 和 state。可用 state_map 统一标签，如启动、待机、工作、USB、睡眠。首行和状态切换对齐到预期事件，默认取各锚点时间差的中位数，可显式指定 offset_s。超过一个样本的漂移会停算。仿真预测以 time_s、current_A 和可选 state 表示，重采样允许线性或零阶保持，禁止外推。真实连续采集应保留原始文件。

只用第一份记录拟合观测值相对预测值的增益与偏置，恒定输入只拟合偏置。两次采集须有不同编号、原始文件摘要及数值序列。报告原预测和校准后对第二份记录的偏差，各状态分别列样本均值和峰值。采样率、带宽或温度不匹配时列待核项。软件不能仅凭文件证明两次采集的物理独立性。
