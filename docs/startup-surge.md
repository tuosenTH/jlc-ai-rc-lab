# 启动浪涌与复位

`python -X utf8 -m unittest verify_startup` 从给定初态求解 RC、单向 LDO、效率折算的降压输出，并核对过载、EN 短脉冲、顺序、半步长和多路争用。下面的输入来自软件夹具，数值不代表具体器件保证值。

```python
from verify_startup import demo, fixture
from designlab.startup import run, corners
s = fixture()
r = run(demo(), s)
variants = corners(demo(), s, dict(min_initial_V={'3V3':0},
                   max_load_A={'3V3':.10}, max_cap_F={'3V3':56e-6}))
```

## 物理输入

* 电源边界只允许一条输入，填写 `battery_ohm`、`wire_ohm` 和输入上升时间 `rise_s`。VIN 在两项串阻之后。每条轨指定实际网络、父网络和唯一的负载，不允许环路、多源争用或把输出短接到参考地。
* 每轨明确给出目标电压、初压、ESR、ESL、输出电阻、电容、压差、静态电流、软启动时间、输出限流、EN 高低条件、欠压电平及释放延迟。降压级另需效率。可指定 `static_scenario` 和 `initial_V="static"`，由原图重新求直流电位。未参与的负载仍会列出。
* 负载电流低于 `floor_V` 后线性衰减。给出 ESL 时须提供负载节点并联的 `pin_F`，负载阶跃另填切换时长 `slew_s`，关闭 EN 时填 `disable_s`。使用真实参数或明确标为台架假设。过快的边沿和不连续的理想负载可能导致不收敛，求解器异常时不发布读数。
* `enable` 事件以电源轨名为目标，按门限切换。单向调整器跟随软启动命令并受瞬时输入及限流约束。RC 级用相同的限流串联通路，作无压差测试时显式设压差、静态电流为零。未建模开关纹波、反灌、折返、锁存和真实芯片内部时序。

## 判据

电压上升按标称值的 10% 至 90%，建立按最后一次进入 ±2% 后保持至时窗末尾。分别给出使能顺序和达到 90% 顺序，`required_order` 核对后者。首次上电欠压和运行中再次欠压分列。RESET 低有效，电压连续高于门限达到指定延迟后释放，中途跌落会重新计时。未达到条件的时间为空。输入电流正方向为电源向负载供电。电荷含负载，自首个有效样本到所有轨首次达到 90%，单位为 C。

`compare_holdout(r, csv_bytes, metadata, training_ids)` 接受 UTF-8 记录，列为 `time_s,VIN_V,3V3_V,3V3_RESET_V`，多轨逐条增加电压和复位列。元数据需给出 source、conditions、capture_id、kind（measurement 或 synthetic）、revision、scenario_revision、offset_s、reset_threshold_V。训练记录的 ID 和文件 SHA-256 加入排除清单。不外推、不补齐缺列。尚无实物留出记录。
