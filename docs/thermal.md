# 集中参数热 RC

运行 `python -X utf8 -m unittest verify_thermal`。温度单位 °C，热阻单位 K/W，热容单位 J/K，功率单位 W。模型表只提供数学夹具。真实器件需提供封装、铜面积、适用条件、来源和 PCB 修正系数。

```python
from designlab.thermal import solve
import json
from pathlib import Path
model = json.loads(Path('designlab/thermal_models.json').read_text('utf8'))['fixture-100mm2']
result = solve([[0, 4], [2, 0], [200, 0]], model, 25)
print(result['energy'], result['Tj_peak'], result['Tcase_peak_s'])
```

修正后的总热阻为 RθJA × pcb_factor。铜面积记录试验条件，不凭面积推断热阻。单节点以 Cθ 为结热容、热时间常数为 RθJA（修正后）× Cθ。壳温按热阻分配。给出 Ccase 后按结至壳、壳至环境两个串联热阻及两个独立热容求解。壳至环境热阻取修正总热阻减 RθJC，必须为正。该串联等效需与具体散热条件相符。各段使用常值功率的指数解，记录段内峰值、首次到限时间、累计输入热量、储热、排热及守恒残差。

时间线的 `thermal` 填 `ref`、`model`、`ambient_C` 和唯一热源。可直接填 `power_W`，或用 `static_id` 加顶层 `static_scenario` 从相同器件的直流工作点重算，也可用 `device` 填 LDO、降压、MOS、电阻、芯片或 LED 的耗散参数。降压必须有效率，MOS 填开关损耗，LED 填光功率。把芯片输入电功率全部算热属于上界假设。

功率事件的 kind 为 power、target 与 ref 相同、unit 为 W。每次变化保持至下一事件。填写 cycles 可在总时长内重复首个周期，最高环境温度另填 worst_ambient_C。输出的稳态温度按末值持续计算，有限时窗峰值另列。独立热像或热电偶 CSV 由 `compare_holdout` 读取 time_s、Tcase_C，元数据与启动波形一致，无须复位门限。尚未进行实物标定。模型不处理整板 CFD。
