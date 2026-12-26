# 二端口、走线与边沿

用 `python -X utf8 -m unittest verify_rf` 复算直通、串阻、LC、RC 原图、微带以及 Touchstone 级联。运行示例见 `verify_rf.setup`。

## 输入与口径

* 场景 rf 指定 input、output、source_Z、load_Z 和 stackup。一次扫频只用一个固定工作点。分立台架注明公共参考假设，微带输入线宽、长度、介质厚度、介电常数、铜厚和连续参考面假设。原图 network 模式调用已有 ngspice 双向 AC 激励，保留图内已有端接。through、ladder 与 line 是明确指定的等效试验网络。
* 微带采用已有 Hammerstad–Jensen 薄带近似。按估计传播时延在最高频率的每波长至少分成 20 个 π 段。电阻按直流铜阻，未覆盖趋肤效应、介质频散、辐射、连接器、过孔及邻线耦合。天线、PA、实际匹配和耦合边界需另给出 HFSS 或测量结果。
* S 参数按实数功率波归一化，数组元素为实部、虚部。输入阻抗由负载端接后的反射计算。回损和插损为反射和传输幅度的负 20 倍常用对数，零幅的无穷值留空。群时延按相邻点相位差除以负角频率差，要求相位变化小于半周。
* 由输入 10%–90% 时间构造高斯阶跃频谱。按复传输函数重建单位阶跃，计算输出交越和过冲。低频近似直流，传输零点和频带不足会停算边沿。该结果不代替眼图。

## Touchstone

```python
from designlab.touchstone import read
from designlab.rf_lab import touchstone_cascade
one = read('antenna.s1p', 1)
chain = touchstone_cascade(['feed.s2p','filter.s2p'], 50, 50)
```

实现遵循 [IBIS Touchstone 2.0 规范的选项行及端口顺序](https://ibis.org/touchstone_ver2.0/touchstone_ver2_0.pdf)。支持 1.x 的 S1P、S2P 和 2.0 完整矩阵子集，支持 Hz 至 GHz、RI、MA、DB，角度为度。端口顺序默认 S11、S21、S12、S22，2.0 双端口须显式说明。单文件仅支持公共实参考阻抗。不支持噪声块、混合模及多端口矩阵。文件间使用阻抗变换结和双向散射级联，要求相同频率网格。

场景 kind 取 touchstone，files 各项提供 base64、sha256、source、conditions 和 origin（synthetic、simulated、measured、unknown）。来自仿真的 S 参数单独标注。仅传文件路径时来源保持未知，文件字节不外发。
