# 多路供电联算与电压互校

在同一张直流电路里同时计算多路稳压输出。共用输入电阻时，一路负载变大，两路输入都会下降。级联时，下级的输出电流和静态电流会传到上一级。可以按工况、按电源轨查看结果和未计入的支路，再导出与当前模型对应的测点空表。

## 先看一个会越界的例子

双击 `start-network.cmd`，或运行 `python -X utf8 -B launch_studies.py --network`。已经启动本机服务时，可在“复算项目”打开[双路教学电路](http://127.0.0.1:8845/design?tab=static&example=network)。地址以启动窗口显示的端口为准。复算需要 64 位 Python 和 ngspice，沿用[本机项目的运行环境](static-studies.md)。

1. 保留 U1、U2 的典型值列，选择“低电压”。电池为 3.40 V，共用的 0.5 Ω 电阻上有约 120 mV 压降。DIGITAL 约 3.184 V，AUDIO 约 3.138 V。此时两路都已退出稳压，只有 AUDIO 低于示例设置的 3.15 V 下限。
2. 换成“音频重载”。R3 从 22 Ω 变为 18 Ω，电池电流约 267.96 mA，超过假设上限 260 mA。点击最小电流余量可回到对应工况和电源轨。
3. 换成“轻载超出手册”。470 Ω 让 U2 负载降到约 7.02 mA，低于模型下限，整组停算。原边界读数只供排查。测点仍能记录，仿真值留空。
4. 启用扫描，基准选“正常供电”，电源选 BAT，输入 3.2 V 到 3.8 V、13 点。点击表中 3.4 V 的 AUDIO 单元可查看该点的电源路径、压差、手册电流区间和原边界读数。
5. 点“本工况测点”，会显示这个点的 9 行。切到“全部工况”可查看 117 行。核对与导出保留全部行，切换筛选不会清除输入。

示例设每路允许 3.15 至 3.35 V，外部电流上限 260 mA。按这几项检查，13 个采样点中 8 个在限内，5 个越界。3.45 V 是本轮最低的在限采样点。相邻采样点间没有求解，不能把 3.45 V 当作精确门限。要分析一颗稳压器的压差拐点和门限，可用[原图电源扫描](static-sweep.md)。

### 手算核对低电压工况

教学电路的两颗 ME6210A33M3G 均设置 1.6 µA 静态电流。这里所处的典型值区间内，输出压差与电流之比为 1 Ω。两路都退出稳压时，共同输入节点满足下式。

```text
I1  = VIN / (33 Ω + 1 Ω)
I2  = VIN / (22 Ω + 1 Ω)
VIN = 3.40 V − 0.5 Ω × (I1 + I2 + 2 × 1.6 µA)
DIGITAL = 33 Ω × I1
AUDIO   = 22 Ω × I2
```

代回后还要确认两个负载电流都在手册区间内，两路输出也都低于 3.3 V。若一路恢复稳压，该路负载电流应改用 3.3 V 除以负载电阻。其余型号和最大值列请查对应表格。

如需比较多组负载或两套压差列，点击“多工况电压对照”。新窗口会在采样点之间补算，并把每个补算电压应用到所有组合。详见[多工况电压对照](static-window.md)。

## 用自己的项目

- 在本机项目预览中点击“多路供电”，读取保存时的工况与要求。也可从静态分析页打开当前单场景，或从工况对比打开 2 至 16 个原工况。此处不叠加选值、试算改动，也不回写原图。
- 每颗已接入输出的稳压器可保留原边界，或选择可用的手册列。一次最多选择 8 颗。若一个工况中缺使能、供电路径不完整、输入或负载不适用，该工况整组停算，其余工况继续。需要单独核对某一路时，手动将其余器件设为原边界，并留意这些理想输出对结果的影响。
- “未计入”按位号列出原因，并在能追溯供电路径时标出上游。点击定位可在单场景编辑区核对器件，原工况不会自动改动。未建模的负载仍需补齐。电流余量、功率以及扫描判读仅覆盖已经接入的支路。
- 选一组原工况扫描时，只有指定外部电源发生变化，负载、其他电源和读数要求保持不变。支持 3 至 16 个等间隔采样点，首尾相差至少 1 mV。越界、待核与停算会切断连续在限点组。没有读数要求和已知电流上限时，结果保持待核。
- 外部供电功率按外部电源端口的有符号功率求和。信号单列，不再累加中间输出。功率残差为外部供电与信号之和减去支路消耗和各级转换损耗。缺上游信息时，残差留空。小残差说明已建模项的收支相符，无法证明所有器件都已纳入。

## 把三次电压读数放在一起检查

在同一工况、相同负载和参考点下，分别记录输入对地、输出对地和输入对输出。正端减负端，反接测量按测点方向换号。差值为

```text
Δ = (VIN − GND)读数 − (VOUT − GND)读数 − (VIN − VOUT)直读
```

例如软件演练输入 3.250 V、3.100 V 和 150 mV，差值为 0 mV。若最后一项填 160 mV，差值变为 −10 mV。填写独立互校限值 5 mV 后，第二组会被标记超限。限值留空只显示差值，三项未填齐时不判定。即使模型停算，也可以核对这三项。请先排查测量方向、参考点、时间、仪器精度和负载变化，互校无法单独判断测量是否准确。

首次打开为空白表。实物记录必须写明来源，练习请选择“软件演练”。同一张表内各工况独立计算。模型、压差列、扫描设置或测点变化会改变清单编号。测点清单上限为 16 项，如提示缺少端点，请在“选择测点”中补齐，先导出原记录。详见[测点表与数据来源](static-meter.md)。

## 复用和复验

离线 HTML 可在断网时切换工况、查看电源轨和下载已求解点的网表。它保留当时的仿真结果。要重新求解，请打开相同的原项目和工况，导入多路供电 JSON。程序只取模型选择、扫描设置并检查上下文，重新生成结果。实测表是独立文件，须在匹配的测点窗口中导入。文件可能含原图网络、位号及测量信息，分享前请核对内容。

Python 最小例子可在仓库根目录运行。

```python
from designlab.network_example import demo
from designlab.static_plan import plan
from designlab.static_profiles import profiles
from designlab.static_regulation import run
from designlab.static_meter import build

graph = demo()
p = plan(graph)
original = profiles(graph, dict(revision=p['revision'], mode='network'))
matrix = {k: original[k] for k in ('revision', 'cases', 'targets')}
models = [dict(part=d['id'], column='typ') for d in p['ldos']]
scan = dict(case_index=0, source='BAT', low_V=3.2, high_V=3.8, points=13)
args = dict(matrix=matrix, models=models, scan=scan)
report = run(graph, dict(mode='network', **args))
sheet = build(graph, dict(side='network', loop_tolerance='5 mV', **args))
print(report['grid']['counts'], sheet['counts']['total'])
```

MCP 可用 `rc_open(file="demo:network")` 打开教学图，调用 `rc_design` 的 `static_plan` 和 `static_profiles`（`mode="network"`）取得版本、器件和工况。工况摘要每页 4 项，教学图需拼接 `offset=0` 和 `offset=4` 两页的 `cases`。调用 `static_regulation` 时，将上例传给 `run` 的第二个参数编码成 `scenario` JSON 字符串。`offset` 按工况分页，每页最多 4 条。测点调用 `static_meter`，改用 `side="network"`。仅核对原边界时显式传入 `models=[]`。要复算单个场景，用 `scenario` 替换内层的 `matrix`。实际项目用图纸上的器件实例 ID，不能只凭位号猜测。

```powershell
python -X utf8 -B -m unittest verify_power_network
python -X utf8 -B tools/check_power_network.py 8845
```

第二条命令需本机服务和 Playwright Chromium。复验涵盖共用路径、级联、反灌、负载缺项、越界、网表回放、测点及离线报告。

## 模型范围

沿用[稳压与压差](static-regulation.md)中的原厂表。ME6210A33M3G 使用 10 至 200 mA 典型值或最大值列，ME6211C33M5G-N 使用 100 至 200 mA 典型值列。程序检查完整型号、封装和引脚，依各工况确认供电、使能和已计入的静态电流。仅对 25 °C 手册点之间做线性插值。最大值列的插值未获得全区间最坏值保证。结果未验证启动、动态负载、限流过程、温升和实物工作范围。
