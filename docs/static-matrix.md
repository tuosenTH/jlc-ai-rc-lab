# 多工况电路审查

在仓库根目录运行 `python -X utf8 -B launch_studies.py --no-open`，打开[四工况示例](http://127.0.0.1:8845/design?tab=static&example=matrix)。每个工况单独求直流工作点。示例的“上电后”指给定负载下已经稳定的工作点，无法描述启动浪涌和上电时序。

## 先看一个容易漏掉的问题

在示例中，Q1 要求饱和导通。给定 β 为 100、VBE 为 0.7 V、饱和压降为 0.2 V。3.3 V 输出电流上限假设为 17 mA，独立输入为 5 V，稳压器静态电流假设为 1 mA。将同一只基极电阻从 130 kΩ 调整为 75 kΩ，下表均为简化仿真。

| 工况 | U2 假设耗流 | 原 3V3 需求 | 副本 3V3 需求 | 副本余量 |
| --- | ---: | ---: | ---: | ---: |
| 上电后 | 2 mA | 4.350 mA | 5.465 mA | 11.535 mA |
| 待机 | 0.25 mA | 2.600 mA | 3.715 mA | 13.285 mA |
| 正常工作 | 8 mA | 10.350 mA | 11.465 mA | 5.535 mA |
| 满载 | 14 mA | 16.350 mA | 17.465 mA | −0.465 mA |

四组中的 Q1 都从放大区进入饱和区。满载时电流超过指定上限，不能把改值视为所有工况都合适。满载的外部输入功率按 5 V × (17.465 + 1) mA 计算，约 92.32 mW。3.3 V 侧的负载已经回算到输入，不能再次相加。

## 在自己的图纸上使用

1. 从主工作台导入原理图，进入“静态仿真”。先核对参考地、边界电源、稳压器使能和负载。按需指定 GPIO、用途、预期和审查门限。
2. 在“管理工况”输入名称并选择“加入当前工况”。改变设置后另存下一组。已保存的副本独立于单个场景编辑区。点击“载入”会将副本复制回编辑区，修改后需选择“用当前值替换”才会更新该工况。
3. 也可以选“参数扫描”，为一个或两个条件选择离散取值。两个条件逐项组合，最多 16 组。电源取值按 V，场景阻值按 Ω。GPIO 和通断状态用勾选框。手填芯片耗流会去掉该项的旧手册标记。扫描稳压器电压时请核对型号输出和分压设定。
4. “按手册模式生成”只为原来空白、供电对明确、典型值唯一且没有待核提示的芯片填值。缺少明确模式时继续留空。原有手填负载和 GPIO 不变。该功能不会联网或推测固件实际执行状态。
5. 可选填最多 12 项读数要求。上下限包含端点，各项单独比较。支路功率只计算已建模端口的净吸收功率。单支路电流和主动 GPIO 驱动电流按幅值检查。多支路器件、悬空节点或未启用的电源没有唯一读数时显示“—”。开路、未计入和待核条件均需另外查看。
6. “运行全部工况”后可切换边界电流、选中工况并定位原理图。电流上限按绝对值核对，负余量表示超出上限。反灌时普通供电余量不适用。按独立输入组合分组比较功率，缺少上游时不推算整机功率。
7. 从可试算建议中选一项，点击“在全部工况试算”。每一组都应用同一改动。若另一工况对该电阻有不同改值，或所需电源未接入，会保留受阻原因。更改接线的副本只展示数值和网表，避免把新拓扑标在旧图上。切换至“原工况明细”可读原图。
8. 可以下载 CSV、JSON 和独立 HTML。CSV 每个边界一行，外部功率是该工况的总值，不能对重复行求和。重新导入同一图纸版本的对比 JSON 时只读原工况及要求，重新计算，忽略文件中的旧读数。导出内容可能包含工程网名、图形与位号，按原工程的共享范围保管。

## 离线回放和 MCP

组合多份导出文件，无需运行模型服务。

```powershell
python -X utf8 tools/static_matrix_report.py 记录1.json 记录2.json --out 工况复核.html
python -X utf8 -m unittest verify_static_matrix
```

通过 `rc_design` 的 `scenario` 传 JSON 字符串。先读 `static_plan` 获取 revision、网络和实例 ID。使用 `static_profiles` 生成清单时支持 `mode=modes` 或 `mode=sweep`。只在独立示例中使用 `mode=demo`。下面的名称和版本是占位值。

```json
{
  "revision": "与原图相同的版本",
  "mode": "sweep",
  "scenario": {
    "revision": "与原图相同的版本",
    "ground": "GND",
    "sources": [{"net": "VIN", "volts": 5}],
    "edits": {}
  },
  "axes": [
    {"kind": "source", "target": "VIN", "values": [4.75, 5, 5.25]},
    {"kind": "param", "target": "器件实例ID", "param": "load_mA", "values": [2, 8]}
  ]
}
```

也可以用 `kind=gpio` 加引脚 key 和模式列表，或 `kind=evidence` 加实例 ID 和耗流依据 key 列表。使用 `static_matrix` 时传入相同 revision 和 cases，每项含 name、scenario，可带 notes 字符串数组。可选的 targets 示例如下。

```json
[
  {"metric":"node_V","net":"VLOAD","min":3.15,"max":3.35},
  {"metric":"margin_mA","net":"3V3","min":0},
  {"metric":"input_mW","max":120}
]
```

如需在相同工况下自动比较多个阻值，参见[标准电阻选值与容差端点](static-selection.md)。`static_select` 另传 `search`，返回的 `selection` 可交给 `static_matrix` 进行单点复算。

参见[外部信号与输入保护检查](static-protection.md)，包括 `mode=protection`、`kind=source_ohm` 和最大单结电流 `clamp_mA`。

其他 metric 包括按 net 选择的 rail_mA，按 id 选择的 load_V、part_mW、branch_mA，以及按 pin 选择的 gpio_mA。试算时仅从 choices 复制 batch、name、finding 三个字段到 trial，程序从原审查重新生成候选。更改清单或要求后旧标识失效。MCP 按 offset 返回四组摘要与候选，完整网表保存在本机报告的 static_result 中。两项操作均不写入图纸或模型库。
