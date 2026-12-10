# 官方器件仿真模型获取渠道

核对日期：2026-12-08。以下 **59 个入口组**涵盖原厂直下、工具专用、认可合作方和官方平台；不是 59 个可直接导入的库，也不表示每个器件有完整模型。链接为正式来源页或由原厂提供的技术文件；未逐个下载所有型号文件。

## 查找顺序

1. 用立创 C 号认准厂牌、完整 MPN、后缀和封装，再查原厂型号页的 Design resources / Simulation model。
2. 查原厂家族总库及参数化导出工具。确认库版本、变体、频段及偏置。
3. 查原厂软件内置库、云仿真、原厂开发板或参考设计中的依赖。工程可运行不代表有可移植的单器件网表。
4. 查看原厂认可的 EDA 合作门户（例如 Qorvo 与 Modelithics）、IBIS 或 PLECS 委员会/工具索引，回到厂家页核身份。
5. 应用笔记或数据手册附录有时直接给模型卡或等效电路；按图重建必须标“基于原厂数据的派生模型”。
6. 没有公开文件时走原厂登录区、FAE、授权代理。见 [Bourns 的官方申请指引](https://www.bourns.com/resources/design-tools/design-files) 或 [Infineon 的需登录模型实例](https://www.infineon.com/gated/infineon-tld5097ep-simetrix-simulationmodels-en_2cd6f117-0528-4add-831c-1553e94fcb12)。

## 59 个入口组

|编号|厂商/渠道|官方入口|适用性与限制|
|---:|---|---|---|
| 01 | 综合：德州仪器 TI | [TL431 产品页](https://www.ti.com/product/TL431)；[PSpice for TI](https://www.ti.com/tool/PSPICE-FOR-TI/) | 产品页的 Design & development → Simulation model。TL431 列出了未加密的 PSpice 瞬态及 AC 包；另有只适合参考电路或 TI 工具的交付形式。 |
| 02 | 综合：Analog Devices / Linear Technology | [Simulation Models 总目录](https://www.analog.com/en/resources/simulation-models.html)；[LTspice](https://www.analog.com/en/resources/design-tools-and-calculators/LTspice-simulator.html) | 可按 RF、线性、转换器、电源、IBIS、EM 等找。LTspice 自带模型和演示工程，但安装包资产不当然是通用、可复制的 .lib。 |
| 03 | 综合：ST 意法半导体 | [LM358 模型所在产品页](https://www.st.com/en/amplifiers-and-comparators/lm358.html)；[eDSim](https://www.st.com/en/embedded-software/stsw-edsim.html) | 优先从精确器件页下载；另可在 ST 的 eDSim 内仿真电源。工具内可运行与器件网表可下载要分开记录。 |
| 04 | 综合：Infineon 英飞凌 | [Simulation Model Finder](https://www.infineon.com/design-resources/finder-selection-tools/simulation-model)；[Simulation & Modeling](https://www.infineon.com/design-resources/simulation-modeling) | 搜索 MOSFET、IGBT、驱动、功率 IC。看模型级别、温度端口、目标仿真器。电子设计套件、在线设计器与可下载模型是不同交付。 |
| 05 | 综合：onsemi 安森美 | [MMBFJ310 型号网表示例](https://www.onsemi.com/pub/Collateral/MMBFJ310.LIB)；[Elite Power Simulator](https://www.onsemi.com/design/elite-power-simulator) | 分立器件可有直接模型文件；功率平台可用于系统损耗评估。后者不是任意晶体管完整模型的下载库。 |
| 06 | 综合：Nexperia 安世 | [电热模型使用说明](https://assets.nexperia.com/documents/application-note/AN90034.pdf) | 对支持的 MOSFET 有精细电热模型；SPICE 与 VHDL-AMS 版本目标环境不同，产品页和应用笔记一起看。 |
| 07 | 综合：ROHM 罗姆 | [设计模型库](https://www.rohm.com/support/design-model)；[DC/DC 宏模型使用与下载说明](https://fscdn.rohm.com/cn/products/databook/applinote/ic/power/switching_regulator/usage_of_spice_dcdc_an-c.pdf) | 适合运放、稳压器、功率半导体等；文档说明模型、许可证和工况，不能把全部宏模型都当作开关级。 |
| 08 | 综合：Renesas 瑞萨 / Intersil | [EDA Data](https://www.renesas.com/en/support/eda-data)；[iSim:PE](https://www.renesas.com/en/software-tool/isimpe-offline-simulation-tool) | 器件页或 Documents & Downloads 可找 SPICE 参数、IBIS；产品标识和文档类型可交叉筛选。 |
| 09 | 综合：Toshiba 东芝 | [LTspice Simulation Model 库](https://toshiba.semicon-storage.com/ap-en/semiconductor/design-development/eda-cad-lib/ltspice-library.html) | 按器件或 ZIP 取模型；LTspice 包常含示意图、符号、网表等，不能把整个 ZIP 当作一个 .lib。 |
| 10 | 综合：Diodes Incorporated | [SPICE Models 目录](https://www.diodes.com/design/tools/spice-models) | 逐料号下载的好入口，标准整流器如 1N4001G 有 .spice.txt；要读内容而不是按扩展名排除 .txt。 |
| 11 | 综合：Microchip / Microsemi | [SiC 的 SPICE 和 PLECS 文件](https://www.microchip.com/en-us/software-library/sic-products-spice-files)；[MPLAB Mindi](https://www.microchip.com/en-us/software-library/analogsimmplabmindi) | SiC 文件和模拟 IC 工具分开；Mindi 使用 SIMetrix/SIMPLIS，含专用于该工具的模型。 |
| 12 | 综合：Vishay 威世 | [VO617A Design Tools](https://www.vishay.com/en/product/83430/tab/designtools-ppg/) | 实例：光耦页面列出指定电流条件的 SPICE ZIP。CTR 等级、测试电流、温度都要核，不应把一个档位推广给整系列。 |
| 13 | 综合：Nisshinbo 日清纺 / 原 NJR | [SPICE 宏模型下载](https://www.nisshinbo-microdevices.co.jp/ja/design-support/macromodel/) | 运放、比较器等模拟器件可查；按准确型号和软件版本取包。 |
| 14 | 综合：ABLIC 艾普凌科 | [PSpice Model Download](https://www.ablic.com/en/semicon/support/tools/pspice/) | 电源管理和模拟器件，按已发布清单下载 PSpice 模型。 |
| 15 | 国产：SGMICRO 圣邦微 | [Simulation Models](https://www.sg-micro.com/simulation-models) | 可按型号查模型文件；列表有 SGMPM07330 这类具体下载条目。是否有相应模拟器版本要逐料号确认。 |
| 16 | 国产：3PEAK 思瑞浦 | [Analog Tools & Simulation / FAE](https://www.3peak.com/simulation) | 官方模拟设计入口有 FAE 支持；若索引没有精确料号，记录“需确认/申请”，不把工具或目录当成已经取得文件。 |
| 17 | 国产：顺络 Sunlord | [Design Ancillary Data](https://www.sunlordinc.com/en/devise.html?type=0) | 磁珠、片式电感等有 S 参数、SPICE、静态/动态数据等不同栏目；需区分系列和封装。 |
| 18 | 国产：英诺赛科 Innoscience | [InnoGaN SPICE Model and Simulation Guide](https://www.innoscience.com/uploads/AN008-InnoGaN%20SPICE%20Model%20and%20Simulation%20Guide.-Rev1.0-en.pdf) | 是确定可用模型类型、仿真器及官方索取路线的原厂说明，不等于这份 PDF 本身就是模型文件。 |
| 19 | 功率：Wolfspeed | [LTspice & PLECS 模型](https://www.wolfspeed.com/tools-and-support/power/ltspice-and-plecs-models/) | SiC 功率管/模块。SPICE 和开关损耗热模型能回答的问题不同。 |
| 20 | 功率：EPC | [Device Models](https://epc-co.com/epc/design-support/device-models/models)；[LTspice 专区](https://epc-co.com/epc/design-support/device-models/ltspicemodels) | GaN 器件，优先使用器件编号和修订匹配的包。 |
| 21 | 功率：MPS 芯源系统 | [MPSmart 原厂指南](https://www.monolithicpower.com/en/mpsmart-user-guide) | 电源 IC 的原厂工具、应用电路或模拟器专用模型。需检查是稳态、平均还是逐周期切换模型。 |
| 22 | 功率：Power Integrations | [PI Expert](https://www.power.com/design-support/pi-expert) | 按本厂芯片设计电源并计算磁件等；标成“官方设计工具”，不宣称可以导出任意 IC 的 SPICE 模型。 |
| 23 | 功率：Vicor | [在线模块仿真入口](https://www.vicorpower.com/ja-jp/Vicor-tools/simulators) | 适用于官方列出的电源模块工况；与可导出的离线网表区别标注。 |
| 24 | 无源：Murata 村田 | [SimSurfing](https://www.murata.com/tool/simsurfing/characteristics-viewer)；[Design Support Data](https://www.murata.com/tool/data?sc_lang=en-US) | 电容、电感、磁珠、共模滤波器等。按确切品号导 SPICE 网表、S 参数；具体产品可用项目不同。 |
| 25 | 无源：TDK | [TVCL](https://product.tdk.com/en/technicalsupport/tvcl/index.html)；[MLCC 独立库](https://product.tdk.com/en/technicalsupport/tvcl/general/mlcc.html) | SPICE、S 参数及不同仿真器的元件库；供电直流偏置、RF 特性和朴素理想电容不是一回事。 |
| 26 | 无源：TDK Electronics / EPCOS | [SPICE 模型总入口](https://www.tdk-electronics.tdk.com/en/3467182/design-support/design-tools/spice-libraries)；[NTC 专库](https://www.tdk-electronics.tdk.com/en/180516/design-support/design-tools/ntc-thermistors/ntc-thermistor-library-for-pspice)；[磁芯工具](https://www.tdk-electronics.tdk.com/en/180490/design-support/design-tools/ferrite-magnetic-design-tool) | 温敏电阻和磁材是额外入口。只给磁芯材料时，必须另有绕组和气隙信息才能建特定变压器。 |
| 27 | 无源：太诱 TAIYO YUDEN | [型号 PDF、S 参数、SPICE](https://www.yuden.co.jp/jp/product/support/pdf_spice_spara/)；[TY-COMPAS](https://ds.yuden.co.jp/TYCOMPAS/ut/searcherMain) | MLCC、电感等可按品号查；下载标称条件与测试频段需记录。 |
| 28 | 无源：Panasonic Industry | [Circuit Simulation Data](https://industrial.panasonic.com/ww/downloads/simulation-data)；[SP-Cap 设计资源](https://industrial.panasonic.com/ww/products/pt/sp-cap/d-support) | 铝聚合物等电容有按个别品号下载的等效电路、S 参数。 |
| 29 | 无源：KYOCERA AVX | [Design Tools](https://www.kyocera-avx.com/design-tools/)；[SpiCat](https://spicat.kyocera-avx.com/) | 陶瓷/钽电容、压敏和热敏电阻、RF 件有不同工具；总目录也混有机械模型，须按资源类型筛选。 |
| 30 | 无源：KEMET / YAGEO | [K-SIM 实例](https://ksim3.kemet.com/?disty=digikey&pn=C0805C120G1HAC7800) | 按电容品号查看电气表现、工具提供的导出选项；不要把某一系列的功能类推到所有电容。 |
| 31 | 磁性：Coilcraft | [SPICE Models / S-parameters](https://www.coilcraft.com/en-us/models/spice/) | 有基于测量的集总、网表和 S 参数，也有部分软饱和电感的电流相关模型；非常适合把“高频小信号”与“大电流饱和”分开。 |
| 32 | 磁性与无源：Würth Elektronik | [厂家元件库](https://www.we-online.com/en/support/design-tools/libraries)；[LTspice 库](https://www.we-online.com/en/support/design-tools/libraries/ltspice)；[反激变压器实例](https://www.we-online.com/en/components/products/WE-FLYLT) | 电感、变压器、EMI 器件等；按系列和工具精确匹配。 |
| 33 | 无源与保护：Bourns | [Design Files](https://www.bourns.com/resources/design-tools/design-files) | 有 SPICE、LTspice、S2P 和电感等效电路。厂家特别提示，部分基于 S2P 的电感模型只适用于稳态小信号 AC，不能直接推断瞬态或 DC 偏置。 |
| 34 | 保护：Littelfuse | [SMDJ 资源页](https://www.littelfuse.com/products/overvoltage-protection/tvs-diodes/surface-mount/smdj) | 从系列和具体料号页寻找 TVS 模型。双向/单向、封装、反向工作电压及浪涌波形须核。 |
| 35 | 保护：Semtech | [RClamp04022S 产品页](https://www.semtech.com/products/circuit-protection/low-capacitance/rclamp04022s) | 按型号核可用的电气模型和数据；小信号插损或 S 参数不能验证 ESD 脉冲钳位。 |
| 36 | 传感：Allegro MicroSystems | [Design & Development / Current Sensor SPICE Models](https://www.allegromicro.com/en/design-support/design-and-development) | 官方电流传感器行为模型，例如 ACS 系列。磁场结构、噪声、外部母排等是否包含需单独看。 |
| 37 | 光电：Hamamatsu 滨松 | [Si photodiodes 原厂技术资料](https://www.hamamatsu.com/content/dam/hamamatsu-photonics/sites/documents/99_SALES_LIBRARY/ssd/si_pd_kspd9001e.pdf) | 确切成品网表未提供时，可找光电流、暗电流、结电容、负载等建模证据。按这些资料自建只能叫行为近似。 |
| 38 | 开关/继电器：Aratas / 原 Omron Components | [MOSFET Relay 设计支持数据](https://components.omron.com/jp-ja/technical-support/simulation-mosfet-relay)；[机械信号继电器 G6K](https://components.omron.com/sg-en/products/relays/G6K) | 区分固态光 MOS 继电器和电磁线圈继电器；触点 HF 数据、线圈释放、触点抖动是三类不同证据。 |
| 39 | 晶体：Abracon | [ABM8 具体品号的 SPICE 等效参数 PDF](https://abracon.com/Support/SPICE/Resonators/ABM8-Series%20ParameterTest%20Data_SPICE%20MODEL.pdf) | 厂家可能给等效图与运动支路 R1/L1/C1、并联 C0，而非 .lib。取与频点、负载和后缀相符的那一行，不用整个系列共享同一组参数。 |
| 40 | 时钟：SiTime | [Software and Models](https://www.sitime.com/tools-resources/sitime-tools) | 有源晶振可有 IBIS 与相位噪声分析工具。IBIS 描述输出引脚，不是晶振的起振或相噪行为模型。 |
| 41 | 数字/接口：TI 具体型号 | [SN74LVC1G08](https://www.ti.com/product/SN74LVC1G08)；[THVD1450 RS-485](https://www.ti.com/product/THVD1450)；[SAR ADC 模型说明](https://www.ti.com/lit/ab/sbaa531/sbaa531.pdf) | 直接查模型下载区。门逻辑、收发器电气 I/O、ADC 采样前端等模型的功能范围不同，不能冒充总线协议或完整 ADC。 |
| 42 | 数字/存储：AMD (Xilinx) | [Device Models](https://www.amd.com/en/support/downloads/adaptive-socs-and-fpgas/device-models.html) | FPGA/SoC 关注器件、封装、速度等级、I/O 标准，分清 IBIS、收发器、HDL 功能模型。 |
| 43 | 数字/存储：Altera | [FPGA IBIS Models](https://www.altera.com/developers/device-resources/models/ibis) | 按系列找 FPGA I/O，不是硅片内部的 ngspice 电路。 |
| 44 | 数字：Lattice | [Avant-G 的 IBIS 栏](https://www.latticesemi.com/en/Products/FPGAandCPLD/Avant-G?ActiveTab=IBIS+Model) | 按系列的单独 IBIS 栏找特定 I/O 模型。 |
| 45 | 存储：Micron | [SDRAM 产品和 Design tools 入口](https://www.micron.com/products/memory/dram-components/sdram) | 存储器设计工具列出 Simulation models；分开申请/使用所需的电气 I/O、逻辑/时序与耗电模型。 |
| 46 | 射频：Qorvo | [Qorvo / Modelithics](https://www.qorvo.com/design-hub/calculators-simulation/modelithics) | 厂商确认的合作建模渠道；是否免费、特定仿真器、申请授权或模型锁定要看具体条目。 |
| 47 | 射频：Mini-Circuits | [Modelithics 合作模型](https://www.minicircuits.com/applications/Modelithics.html) | 除了独立料号的测量数据，还有厂家认可的平台模型。高精度合作模型不等于可在 ngspice 导入。 |
| 48 | 射频：Skyworks | [SMV1281 变容二极管模型参数](https://www.skyworksinc.com/-/media/B792936D80E7477FA7408EB56F004FCB.pdf) | 有些器件把 SPICE 参数直接放在 PDF 中。参数表适合转录成受限的模型卡，但须保留厂家与适用条件。 |
| 49 | 连接器：TE Connectivity | [Electrical Models and Simulation](https://www.te.com/en/utilities/electrical-models.html) | 高速连接器/SI 电气模型和 3D 机械模型分门户，优先 Electrical Models。 |
| 50 | 连接器：Molex | [具体系列的多端口模型说明](https://www.molex.com/content/dam/molex/molex-dot-com/products/automated/en-us/electricalmodeldocumentpdf/781/78156/EE-78156-004-001.pdf) | 具体文件明确 .s16p、Touchstone 和端口映射。说明 PDF 与实际 S 参数文件是两个资源。 |
| 51 | 机电负载：maxon | [Motor data and simulation](https://support.maxongroup.com/hc/en-us/articles/360013761160-Motor-data-and-simulation) | 电机绕组和机械系统往往给电气/热/机械常数与模型说明。功率、负载惯量和温升预测不可只用一个电阻或电感。 |
| 52 | EDA 本地：嘉立创 EDA | [仿真模型及仿真库说明](https://docs.lceda.cn/cn/Simulation/Chapter2-Simulation-Model/) | 模型查找、绑定和仿真库的入口；“商城件有符号、封装或 3D”不等于原厂提供了 SPICE。要看模型类型、作者、官方来源和引脚。 |
| 53 | EDA 授权聚合：Cadence | [PSpice Model Library](https://www.cadence.com/en_US/home/tools/pcb-design-and-analysis/analog-mixed-signal-simulation/pspice/pspice-models.html) | 可按厂商找模型；核作者、许可证及标注的目标仿真器。平台提供和原厂发布是两个字段。 |
| 54 | EDA 授权聚合：Plexim | [Thermal Semiconductor Models for PLECS](https://www.plexim.com/download/thermal_models) | 汇集功率半导体厂家并指向厂家页面；适合损耗查表和热设计，PLECS 的热描述 XML 不是 SPICE 子电路。 |
| 55 | EDA 授权聚合：Keysight | [SystemVue / RF System Explorer 厂牌库](https://www.keysight.com/fi/en/lib/resources/miscellaneous/vendor-component-libraries-systemvue-rf-system-explorer.html) | 射频系统、器件与合作模型；适用平台、授权以及是否是厂商建模不能靠库文件名判断。 |
| 56 | EDA/原厂数字接口索引：IBIS Open Forum | [官方模型供应商索引](https://www.ibis.org/models/)；[格式标准](https://ibis.org/specs/) | 按官方索引回到原厂服务器找 .ibs、IBIS-AMI 等。委员会提供规范和索引，不替所有型号发布/背书。 |
| 57 | EDA/工具内置：SIMPLIS Technologies | [SIMPLIS Parts](https://www.simplistechnologies.com/documentation/simplis/sp_00_master/topics/simplis_parts.htm)；[SPICE → SIMPLIS 转换说明](https://www.simplistechnologies.com/documentation/simplis/sp_semi/topics/overview_installing_models.htm) | SIMetrix 和 SIMPLIS 两种引擎不要混同；SIMPLIS 的分段线性模型不是改后缀就能给 ngspice 用。 |
| 58 | EDA/云：Siemens PartQuest Explore | [官方云仿真平台](https://www.siemens.com/en-gb/products/pcb/partquest/explore/)；[Nexperia 电热模型说明](https://assets.nexperia.com/documents/application-note/AN90034.pdf) | 可使用合作厂商模型验证电路，VHDL-AMS 等模型不一定可直接下载或导入 ngspice。 |
| 59 | EDA/参数化系统模型：MathWorks | [Simscape Battery Part Collection](https://www.mathworks.com/help/simscape-battery/ug/pre-parameterized-components.html) | 列出与厂家数据对应的电池参数化部件。是平台按厂家数据提供的系统模型，不应一律写成电芯厂家的 SPICE 库。 |

## 如何覆盖 17 类器件

|类别|入口编号|验证重点|
|---|---|---|
|1 电阻、电位器、排阻、采样电阻|32、33、精确型号的参数表|滑臂、Kelvin 端口、排阻共端和寄生；仅标称阻值不能验证温漂。|
|2 MLCC、电解、钽、可变电容|24–30|偏置降容、ESR/ESL 与测量频率；普通电容不代表变容器件。|
|3 电感、变压器、共模电感、磁珠|17、24–28、31–33|阻抗曲线≠磁芯饱和；核同名端、漏感、非线性、损耗和频段。|
|4 整流、肖特基、快恢复、稳压、TVS、LED|03–07、10、12、34、35、48|一个正向工作点不验证反向恢复、浪涌或光强。|
|5 NPN、PNP、达林顿、数字三极管|03、05–07、09、10|封装、极性、级数、内置偏置电阻，另验饱和与储存时间。|
|6 N/P MOS、JFET、IGBT、GaN/SiC|04–07、09、11、15、18–20、54|栅电荷测试条件、体二极管、四线 Kelvin 连接与热节点。|
|7 通用、精密、轨到轨、双/四运放|01–03、07–09、11、13、16|单通道宏模型≠多通道封装；检查 GBW、压摆率、摆幅和共模范围。|
|8 比较器、施密特、基准、TL431|01–03、07、08、13、14、16|迟滞、开漏或推挽、传播延迟；区分 TL431 的 REF/A/K。|
|9 机械开关、继电器、模拟开关和 MUX|02–04、08、09、38|触点通断、反弹、线圈释放和模拟开关电荷注入相互独立。|
|10 LDO、Buck、Boost、电荷泵、恒流源|01–04、07、08、11、14、21–23、57|区分平均与逐周期模型；平均模型不产生真实开关纹波。|
|11 555、晶体、陶瓷谐振、有源晶振|01–03、24、39、40|分别核门限、晶体运动参数、起振与相噪；IBIS 仅看输出端。|
|12 逻辑门、三态、译码、计数、移位寄存器|01、06、08、41–45、56|IBIS 不实现真值表、计数或寄存器；功能应另找 HDL/时序或验证过的模型。|
|13 NTC、光敏、光电、电流传感器、光耦|07、09、12、26、29、36、37|外部温度、波长、照度、电流输入要有单位和条件；光耦要核 CTR 档位。|
|14 电平转换、CAN/RS-485、ADC、DAC|01、02、08、11、41、56|分清总线 I/O、采样前端、完整转换功能和协议；互不替代。|
|15 熔丝、PTC、MOV、ESD、电子保险丝|01、04、07、26、29、33–35|I²t、热恢复、过流保护需要动态模型；S 参数不是静电钳位数据。|
|16 电池、理想电源、激励、电子负载、电机、扬声器|22、23、51、59、仿真器原语|理想源无须厂商料号；电池需 SOC/温度，真实扬声器需阻抗或声机电参数。|
|17 接插件、排针、测试点、电源/地和网口|29、49、50、52、56|连接器 SI 要核配对件、端口顺序、参考面。地符号、网络名是拓扑，不需要原厂库。|

## 面向 ngspice 的收录规则

- **明文 SPICE**：先找 .MODEL、.SUBCKT，识别依赖和引脚映射，再在实际 ngspice 版本跑测试。PSpice、HSPICE、LTspice、SIMetrix 网表只是候选；商业加密模型不能由 ngspice 运行，不解密。见 [ngspice 官方兼容说明](https://ngspice.sourceforge.io/modelparams.html)。
- **SIMPLIS、PLECS、Simscape、VHDL-AMS**：目标引擎不同，不能靠改扩展名导入。可在官方工具做参考测试，另建近似模型时要保留标签。PLECS 热模型常用于损耗查表和热网络，并非导出全部开关波形。
- **IBIS / IBIS-AMI / Touchstone**：分别侧重引脚行为、高速串行链路的算法、随频率的多端口网络。保留电源、偏置、参考阻抗、频段、端口顺序和参考面；均不是芯片内部完整 SPICE。[IBIS/Touchstone 正式规范](https://ibis.org/specs/)。
- **HDL、时序、BSDL**：服务于数字行为、逻辑时序或边界扫描，不等于模拟电源和端口 SPICE。
- **PDF、CSV 和热阻曲线**：可用于从原厂资料重建或拟合，但模型作者仍是重建者。保留测试条件、出处和已核对的独立数据点。
- **原理图符号、PCB 封装、STEP、BOM**：可识别料号、引脚和外形；不能当成电气仿真库。
- 每个资产至少记录：C 号、厂牌、完整订货号与后缀、封装、型号页、模型 URL/作者/版本/校验值、目标引擎、模型端口及封装脚映射、适用工况、测试结果、许可状态。明确标成“精确原厂”“系列模型”“合作方”“专用工具内”“原厂参数自建”“需授权/暂不可达”或“仅机械资料”。
- **许可单独判断**：可下载、可内部使用、可修改、可存入公开仓库、可批量分发是不同权限；不明确就只保留官方链接/版本/哈希，不公开打包原文件。[Murata 下载许可入口](https://ds.murata.com/simsurfing/mlcc.html?lcid=en-us)、[ADI LTspice 许可](https://ltspice.analog.com/software/License.pdf)。
- 请求 FAE 时给完整 MPN、封装、平台、所关心的工作模式，索取引脚表、建议台架、适用范围和分发授权。不要把站点暂不可达、需要登录或 NDA 统称为“没有模型”。
