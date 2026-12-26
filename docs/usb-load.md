# USB 工作负载与取电

`python -X utf8 -m unittest verify_usb`。输入样例见 `verify_usb.fixture()`。协议调度和负载估算可独立执行。

```python
from verify_usb import fixture
from designlab.usb_model import schedule, power_trace
device, descriptors, traffic, host, model = fixture()
protocol = schedule(device, descriptors, traffic, host)
result = power_trace(protocol, model)
print(protocol['transferred_bytes'], result['charge_C'])
```

## 调度假设

FS 按 1 ms 帧，HS 按 125 µs 微帧。按速度检查端点地址与最大包长。支持批量和中断数据端点，中断间隔用已换算的帧或微帧数。协议背景见 [USB-IF USB 2.0 规范](https://www.usb.org/document-library/usb-20-specification) 和 [Microsoft 批量传输说明](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/usb-bulk-and-interrupt-transfer)。

状态依次可用 enumeration、idle、periodic、full、suspend、resume。时间线每段给出状态，事件的 traffic 指定端点、生产字节数和可选握手脚本。枚举长度由场景给定。一个时间段只调度一个数据端点。IN 每帧生产后按主机轮询取数，DMA 容量在端点间共享。OUT 在轮询时提供对应字节数，设备按 drain_bytes 消费。NAK 保留缓存，STALL 持续到 clear_halt。利用率以主机给出的有效载荷字节预算为分母，未计算位填充及链路开销。传输量不代表硬件可达到的最高速率。

`capture.usb_traffic` 只复用已核对的 PIO、DMA 与虚拟 CDC 数据区。按给定包长重新分配编码后的字节，不反推原始 USB 包时刻或真实吞吐。

## 电流口径

current_model 按每个状态给出 phy_A、cpu_A、dma_A、peripheral_A 和 external_A。前四项在指定板上电源轨求和。external_A 在总线侧单独加一次。buck 用效率和两端电压折算，ldo 另计静态电流，direct 对应同电压，self 表示板上电路自供电。每帧按该状态恒流积分。缺项时仅保留调度结果。数据手册和台架假设须写明来源及适用条件。电流序列是估算值。
