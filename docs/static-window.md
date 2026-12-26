# 多工况电压对照

输入电压降低时，哪一路会先达不到要求？同一张图使用不同压差列、不同负载，结果差多少？本页把同一个外部电源依次设为指定电压，将参与对照的每个工况和模型方案放在各自的原图副本里重算。每个工作点仍使用[多路供电联算](static-network.md)的同一张直流网表。

## 两分钟上手

1. 双击 `start-window.cmd`。已启动服务时，可访问[双路教学例](http://127.0.0.1:8845/design?tab=static&example=network&view=window)。端口以启动窗口为准。也可在项目预览点击“电压对照”，或从多路供电窗口点击“多工况电压对照”。
2. 教学例初始勾选“正常供电”，BAT 从 3.2 V 扫到 3.8 V，共 13 个初始点。A 使用 U1、U2 的典型值，B 使用两颗的最大值列。测点要求为 DIGITAL 和 AUDIO 各 3.15 至 3.35 V，电池供电不超过 260 mA。原工况名称中的电压仅作识别，实际输入看矩阵横轴。
3. 点击共同边界两端的按钮。接近 3.4564 V 时，方案 A 已满足要求，方案 B 的 AUDIO 仍可能略低。下方表格按当前电压列出各工况，可切换电源轨，查看 B 相对 A 的差值和越界量。选择一行可下载网表，在本机服务中还能调出单点测点表。
4. 展开设置并勾选“所选稳压器均须维持稳压”，再算一次。此时两路不能退出稳压，模型拐点计作满足。共同边界移到约 3.620 V。此变化来自判断条件改变。
5. 取消稳压要求，增加“音频重载”。当两路均达到 3.15 V 时，两只负载至少需 3.15/33 + 3.15/18 ≈ 270.45 mA，已超过 260 mA，单靠提高电池电压无法同时满足。再勾选“轻载超出手册”，可看到停算如何影响共同结果。

从主工作台使用自己的图纸时，先明确供电来源、参考地、各路负载和测量要求。每颗参与建模的器件可独立选择列。A 设为原边界时，B 也保留该边界。只比较显式选定的一组或两组组合，未遍历其余器件排列。原场景、选值项目及源文件不会改写。

## 如何理解边界

- 每个电压对所有所选组合都复算。满足须符合各自的读数要求、已知电流上限和可选的稳压要求。没有适用要求时标记待核。模型条件不满足则停算，未获得的值留空。缺失负载和其他审查提示单列，仍需人工核实。
- 对每条组合，在相邻有效点从越界变为满足、由满足变为越界或两端越界原因完全不同时，取中点重算所有组合。因而即使初始点没有共同满足，也有机会定位两条边界之间的窄区间。不会跨待核、停算点给出该组合的门限。其他组合可能在同一段触发补算。
- 目标是两端电压差不超过 0.1 mV。表中“初始”列来自等间隔扫描，“补算”来自进一步求解。点击“上一个电压”“下一个电压”或下拉菜单可见全部结果。端点保留原始计算精度供复验，界面显示经过舍入。端点间隔不代表器件精度或测量不确定度。
- 共同满足点按连续的已算点分组。扫描范围边缘没有另一侧的证据。未采样的窄窗口、暂时越界和非单调变化都可能遗漏。若初始点过稀，建议缩小扫描范围或增加初始点数。达到上限时，未收窄的区间单独标记。
- 每次接受 3 至 16 个初始点、至多 16 条工况和模型组合、总计 768 个工作点。初始电压范围至少相差 1 mV，必须是各组工况中真实存在的同一个外部供电网络。单组可使用 0 至 8 颗已收录稳压器。过大的记录需分批复算。

### 教学电路的独立算法

正常负载、方案 B、两颗均退出稳压时，当前插值段对应 1.3 Ω。令 AUDIO 刚好 3.15 V，得到

```text
I2  = 3.15 / 22
VIN = 3.15 + 1.3 × I2
I1  = VIN / (33 + 1.3)
BAT = VIN + 0.5 × (I1 + I2 + 2 × 1.6e-6)
```

BAT 约 3.4564 V。还须确认 DIGITAL 满足下限、电池电流在限内且两支路电流落在模型范围。若要求稳压，则按输出 3.3 V 重算，较重一支的电流 150 mA，所需 BAT 约为 3.3 + 0.15 × 1.3 + 0.5 × (0.25 + 3.2e-6) V。上述均为教学模型计算。25 °C 的手册点间插值无法保证所有温度、芯片差异和动态负载下的表现。

## 复验和导出

逐点 CSV 包括电压、初始或补算标识、工况、模型、要求、状态、原因和每一路的数值。离线 HTML 可以切换结果并导出文件。重算时从对应图纸和工况打开电压对照，选择“导入对照并复算”。只读取设置，不执行文件中的网表或采用其中的结果。测点表沿用[实测对照](static-meter.md)，绑定到单独的原工况、供电电压和模型列。文件可能包含原图信息，请按原工程范围保管。

```python
from designlab.network_example import demo
from designlab.static_plan import plan
from designlab.static_profiles import profiles
from designlab.static_regulation import run
from designlab.static_meter import build

g = demo()
d = plan(g)
m = profiles(g, dict(revision=d['revision'], mode='network'))
matrix = {k:m[k] for k in ('revision', 'cases', 'targets')}
a = [dict(part=x['id'], column='typ') for x in d['ldos']]
b = [dict(part=x['id'], column='max') for x in d['ldos']]
scan = dict(case_indices=[0], source='BAT', low_V=3.2, high_V=3.8, points=13, regulated=False)
r = run(g, dict(mode='window', matrix=matrix, models=a, alternate=b, scan=scan))
print(r['counts'], r['common']['edges'])
v = r['common']['edges'][0]['high_V']
one = dict(case_index=0, source='BAT', points=1, at_V=v)
sheet = build(g, dict(side='network', matrix=matrix, models=b, scan=one))
print(sheet['sheet'], sheet['counts'])
```

MCP 的 `rc_design` 沿用 `static_regulation`，将上例传入 `run` 的第二个参数编码为 `scenario` JSON。摘要按电压分页，`offset` 从 0 起每页 4 个电压。工况和方案编号从 0 起。可用 `mode=network` 和上述 `one` 单独复算某一点。测点表使用 `static_meter`，传入示例中 `build` 的第二个参数。

```powershell
python -X utf8 -B -m unittest verify_network_window verify_power_network
python -X utf8 -B tools/check_network_window.py 8845
```

第二条需要已启动的服务与 Playwright Chromium，端口按本机调整。
