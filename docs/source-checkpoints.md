# 历史源码快照索引

这 34 条提交由本次从当时留下的文件逐份恢复。每条都用真实留档文件，不把现在的整套源码拆成假历史。Git 提交日期是恢复日期；下表是源码文件写入、备份或回滚包留档时间（UTC+08:00）。不要把改前备份当成该轮验收时间。

每条提交的 snapshot.json 列本次成功核对的文件和 SHA-256。相邻的并行副本不一定来自同一工作树，比较时请看提交说明和本次变动的文件。若部分备份的源码和上一个采集点完全相同，则不重复提交。各阶段不包含原工程、下载厂商模型与运行数据，不能视为可启动的完整旧版。

查看[真实交付时间表](development-timeline.md)或[分阶段恢复提交](https://github.com/tuosenTH/jlc-ai-rc-lab/commits/history/recovered-snapshots/)。

| 源证据时间 UTC+08:00 | 阶段 | 本次实际变化 | Git 恢复提交 |
| --- | --- | ---: | --- |
| 2026-12-08 23:54:19 | 缺模型导引版早期工作台 | 1 个源码文件 | [a9b0990](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/a9b09906e7f5e7cca1d0764bbec41bf9752cd3ee) |
| 2026-12-09 01:22:42 | 六个内置样例入口 | 9 个源码文件 | [c4e036c](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/c4e036cf8b9c403d95a25b7d0a3e18b9a710cdbb) |
| 2026-12-09 01:33:52 | 有线原理图切换前 | 1 个源码文件 | [d6f194e](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/d6f194eef94afb57f6177a2a6dbd662dde5c2373) |
| 2026-12-09 01:40:56 | 运放、比较器与 MOS 验收副本 | 9 个源码文件 | [c5f659d](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/c5f659d3b9addc772af70abea35c138acdcb947e) |
| 2026-12-09 01:47:43 | 电压、电流和功率仪表后端 | 2 个源码文件 | [ce17e1b](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/ce17e1bee001779b4ecf4bcb77beba24fa188dd6) |
| 2026-12-09 01:48:41 | 仪表面板集成 | 2 个源码文件 | [c398ee0](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/c398ee042e42a329c408f9e2052d8125cf98aec1) |
| 2026-12-09 02:03:03 | 可拖吸附表笔上线前 | 1 个源码文件 | [da49a6d](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/da49a6d53145e27fb6a8c1404eb3fee61a9c3d1c) |
| 2026-12-09 02:15:50 | B 组虚拟仪器 | 4 个源码文件 | [6c7ca53](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/6c7ca53ad2d917fb8c7f0a5a89eb58d8ccb2fafa) |
| 2026-12-09 02:23:39 | C、D 组高级分析与波形 | 4 个源码文件 | [ade2ed8](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/ade2ed87ab1af6de30703a6c525033730aee97ed) |
| 2026-12-09 02:35:32 | 导线电流表笔 | 3 个源码文件 | [39d4c3f](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/39d4c3fb8a9f7399dcba7d81a5a531ae58fc54a5) |
| 2026-12-09 02:48:40 | 扩大样例库之前 | 2 个源码文件 | [b0e9d36](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/b0e9d366d9be884cc0df990b9eb5d14b017327f8) |
| 2026-12-09 02:52:15 | 样例更新/另存入口之前 | 3 个源码文件 | [ed0cf30](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/ed0cf3078e72349a8468321cc66b3d3f2e115ead) |
| 2026-12-09 02:54:08 | 扩展元件库发布前 | 4 个源码文件 | [6c79960](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/6c79960548b2ec25c04f54e837f7f73ea245a0df) |
| 2026-12-09 02:54:40 | A 组编辑器集成副本 | 4 个源码文件 | [00db263](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/00db263e7d5e71857475bf40757b8ed583415150) |
| 2026-12-09 02:57:02 | 统一单页样例展示前 | 3 个源码文件 | [4e30381](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/4e30381aca5f4c00b3ee2ccd294865b001fb4de3) |
| 2026-12-09 03:00:26 | 扩展样例放入菜单前 | 2 个源码文件 | [da7cb4e](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/da7cb4e1b88c45bf5d4c4af200ead81c4b2fc761) |
| 2026-12-09 03:06:52 | 修正仿真与编辑往返连线前 | 2 个源码文件 | [38170df](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/38170df5877d675765d5371c1cd5bc943982dc5a) |
| 2026-12-09 03:09:34 | 引脚正交显示修复前 | 2 个源码文件 | [bb5344f](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/bb5344fee066d0930aa31867f29c2794c331a44b) |
| 2026-12-09 03:10:24 | 原生 EPRJ2/EPRJ3 接入前 | 6 个源码文件 | [2e0e8df](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/2e0e8df78e41ecf13ee6653bbb8bbfc70eddcf18) |
| 2026-12-09 03:15:52 | 双击编辑元件参数 | 17 个源码文件 | [55dc70c](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/55dc70c7febef5a248526617ce4ce6cf6bf108cc) |
| 2026-12-09 03:26:31 | 元件参数版本回退发布前 | 2 个源码文件 | [36d64ce](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/36d64ce8fed69e34e7c91f081227f1645da11488) |
| 2026-12-09 03:32:35 | 静态触点模型上线前 | 4 个源码文件 | [d3c9e64](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/d3c9e644084800927d3f560fccc671b5686e71f8) |
| 2026-12-09 03:45:45 | 商城链接建模合并前 | 3 个源码文件 | [eaef19f](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/eaef19f518212e425f989e7cc6f9a22ac3caba16) |
| 2026-12-09 03:48:30 | 换肤前完整备份（仅源码） | 14 个源码文件 | [90ed0c0](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/90ed0c032d01a2943e78fed2d8bbbe86e1b1c49d) |
| 2026-12-09 04:06:15 | PCB 导入和连通、路径阶段 | 7 个源码文件 | [f6575a1](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/f6575a12cabe77bcbd924663e18fad64dab4030d) |
| 2026-12-09 04:09:38 | 导线段拖拽验收页 | 1 个源码文件 | [b32e0da](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/b32e0da3fb5e98be1bc79eb372abdb4c7bda7147) |
| 2026-12-09 04:11:46 | 100–500 件样例阶段 | 7 个源码文件 | [1706c9e](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/1706c9e3712e09bece6114b8c63634993d1b1e10) |
| 2026-12-09 22:38:17 | 赛题闭环推进前完整备份（仅源码） | 2 个源码文件 | [3092496](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/3092496e0a52b23ae266a363d65831ee61849baf) |
| 2026-12-10 00:37:09 | 实际铺铜 V2 上线前 | 3 个源码文件 | [20445a1](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/20445a1127469bb834006b1c8950d973076b158e) |
| 2026-12-10 00:43:52 | 从固定案例拓展普通 KiCad 之前 | 3 个源码文件 | [c8edb76](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/c8edb767649aae9ca267bdbfb0b54e615f89cbf9) |
| 2026-12-10 01:04:06 | 按厂家核对跳线前 | 4 个源码文件 | [2af1bb8](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/2af1bb8a44e7321ab368dfe87035e1685835a081) |
| 2026-12-10 01:22:17 | I²C 自动诊断闭环接入前 | 5 个源码文件 | [50edb83](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/50edb83f089aa39dc8a2372357710468a77014e7) |
| 2026-12-10 01:28:59 | RC 温度容差闭环接入前 | 4 个源码文件 | [43a24f5](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/43a24f528a73629e9d9b8723e836344847972efd) |
| 2026-12-10 01:36:40 | 直流分压带载闭环接入前 | 4 个源码文件 | [f7c65f3](https://github.com/tuosenTH/jlc-ai-rc-lab/commit/f7c65f38eccb3f50258633fcd490991cae735dc2) |
