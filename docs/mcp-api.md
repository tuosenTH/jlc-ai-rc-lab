# 从 Codex 操作 RC Lab 和接入模型 API

## 设计验证新增入口

通过 `rc_open(file="demo:regulation")` 打开稳压器教学电路。用 `rc_design` 的 `static_plan` 取得图纸版本，`static_regulation` 可复算当前场景、多工况或独立台架。在 `scenario` 的 JSON 内指定 `mode="sweep"` 和 `scan` 可[扫描原图外部供电](static-sweep.md)，每页最多返回四条曲线的门限摘要。使用 `static_meter` 时可选择压差模型的测点表。参见[示例、请求格式和使用边界](static-regulation.md)。

网页可以选择 GPT-6.3-Astra 的本机配置模式或独立登录模式。原有的 API 提供方选择保留。详见[设计验证使用说明](design-verification.md)。

## 两条入口

- **MCP** 让支持 MCP 的宿主列出允许的工程、检查引脚、配置激励、临时改值、运行 ngspice 和回读波形。无需模型密钥即可调用本地工具。
- **模型 API** 在已有候选中推荐一个测量或支路，再从实际求解结果中选取优先说明的结论。支持 OpenAI Chat Completions 的非流式消息及单字母选择，未实现 Responses 或 Anthropic Messages 协议。只接受候选中的选项，模型生成的文字不能成为网表或脚本。

## 默认使用 GPT-6.3-Astra 轻度

RC Lab 的诊断页、MCP 诊断和支路推荐使用 `codex_astra`。程序通过 [Codex 非交互模式](https://developers.openai.com/codex/noninteractive/) 请求 `gpt-6.3-astra`，按次指定 `model_reasoning_effort="low"`。只需安装 Codex 并以有该模型权限的 ChatGPT 账号登录，不需要另设 API Key、PyTorch 或下载 Qwen 权重。不修改 Codex 全局模型和推理档位。当前 Windows 复验使用桌面自带的 codex-cli 0.177.1。若有多个版本，可把 `RC_LAB_CODEX` 设置为新版 codex.exe 的绝对路径。

```powershell
codex.exe --version
codex.exe login status
python launch_preview.py
```

打开 `/agent`，选择三极管共射放大示例，确认「GPT-6.3-Astra · 轻度」后运行。预期识别 Q1 饱和，R1 从 100 kΩ 调整至 330 kΩ，复验中回到放大区。展开规划记录，核对 `provider.called`、`provider.codex.requested_model` 和 `reasoning_effort`。安装 Playwright 和 Edge 后，可在另一个终端运行 `python tools/check_agent.py 8771 --astra` 验证真实调用。[查看本轮记录](astra-example.json)。

每次选择在空的临时工作目录中执行，使用只读沙箱、临时会话、受限 JSON 选项输出。模型通过 Codex 联网，使用当前账号额度。诊断发送问题、候选分析名称和求解结论。支路推荐可能包含位号、网络名。目标仿真页可选 Astra 做意图分类。建模实验室仅在勾选 AI 后才会发送型号、商品候选属性或 PDF 原文候选行。请按资料保密要求选择。程序不把完整原理图或 PDF 作为附件交给模型。

程序检查退出状态、完成事件、选项范围和工程拓扑。记录中的模型标识和档位来自请求参数，CLI 完成事件提供用量，不提供独立的后端权重版本证明。诊断请求失败会标明本地规则回退，未成功的调用不计作模型验证。缺模型或引脚不明的整图仍然阻断。无需联网时用 rules。自动化回归明确选用 rules，未使用旧 local_qwen 名称触发联网。

## 可选的 API 配置

启动后从工作台点「API 设置」或打开 [本机配置页](http://127.0.0.1:8771/api-settings)，端口按实际启动参数调整。选择服务商或自定义兼容服务，先填 Base URL 和 API Key，点击「获取模型列表」后选择模型。列表较长时可按名称搜索。若服务没有目录接口，可以点「手动填写」。查询目录不会触发推理或保存配置。已保存密钥只会用于相同的服务地址。常规服务读取 Base URL 下的 /models，Cloudflare Workers AI 通过账户下的 /ai/models/search 查询文本生成模型。目录可能包含未授权或需要付费的模型。「测试连接」发送固定选择题，不上传工程。测试与保存互相独立，连接成功不代表已保存。

「保存配置」使用 Windows 当前用户 DPAPI 加密后写入 `%LOCALAPPDATA%\RC-Lab\api.bin`，网页只显示地址、模型以及是否已保存密钥。重新打开或刷新诊断页即可使用。保持地址不变时，留空沿用已保存的密钥。改变服务地址需重新填写密钥。可点「清除配置」移除本机文件，不影响环境变量或服务商账户。

保存的服务仅在主动选择 API 模式时使用。勾选「同时用于 Codex」并保存后，启用了 `--allow-api` 的 MCP 进程在下一次指定 `provider=api` 时优先读取此设置，未勾选时沿用原来的环境变量。仅在自行确认服务商和费用后启用共享。服务地址中不要填写密钥。

## 运行 API

先按 README 配好 Python、ngspice。浏览器打开 `/agent`，选择「模型 API · OpenAI 兼容」。可选择由服务端配置、OpenAI、DeepSeek 或填写兼容地址。使用云服务前请检查目标域名与费用。诊断页直接输入的临时密钥只用于当次提交，结束后清空。自填地址不会使用服务端密钥。除本机回环地址外必须使用 HTTPS。

使用「服务端环境变量」时，在启动 RC Lab 前设置 `RC_LAB_API_BASE`、`RC_LAB_API_MODEL` 和 `RC_LAB_API_KEY`。Base 可填服务根路径或完整的 `/chat/completions` 地址。服务端密钥请用本机的环境变量或密钥管理器提供，不写到仓库、聊天或 MCP 命令行。接口说明见 [OpenAI](https://platform.openai.com/docs/api-reference/chat/create) 和 [DeepSeek](https://api-docs.deepseek.com/)。

如需复现旧版 Qwen 接口的历史验证，在第一个终端启动 Qwen。已有权重时可将 `RC_LAB_READER` 指向包含 model.safetensors 和 revision.txt 的本机目录，跳过下载。

```powershell
python -m pip install torch transformers requests
python tools/fetch_model_reader.py
python -X utf8 qwen_api.py --port 8814
```

第二个终端运行下列命令。校验工具只在内置 RC 样例中启用模型 API。目录中的工程默认不发给模型。内置适配器实现的是 RC Lab 专用选择任务，不能作为通用对话服务。

```powershell
$env:RC_LAB_API_BASE = 'http://127.0.0.1:8814/v1'
$env:RC_LAB_API_MODEL = 'Qwen2.5-0.5B-Instruct'
python -X utf8 tools/check_mcp.py verification/contest-circuit/fixtures/rc100 --out runs/mcp-demo --api-demo
python launch_preview.py
```

[查看实际运行摘要](api-example.json)。预期在 `runs/mcp-demo/regression.json` 的 api_demo 中看到 provider.called 为 true、provider.api 和 review.api 记录、RC 100 nF 改到 160 nF，截止频率约 1591.49 Hz 降至 994.67 Hz。模型为阿里千问 Qwen2.5-0.5B-Instruct，权重版本 `7ae557604adf67be50417f59c2c2f167def9a775`。记录包含问题、选项、结果、耗时与请求响应哈希。推荐和排序由模型执行，拓扑校验、参数解析、搜索及仿真为本地代码。仅验证了本地 API，未验收商业云端账号。云服务的 system_fingerprint 仅为服务返回的版本线索。

## 接入 Codex

在仓库目录执行一次，替换允许读取的路径。该命令会向当前用户的 Codex 注册一个 stdio 服务。已注册时可直接运行 `codex mcp get rc-lab` 检查。若当前会话尚未显示新工具，重新打开 Codex 新会话。

```powershell
$python = (Get-Command python).Source
$server = (Resolve-Path .\rc_mcp.py).Path
$projects = (Resolve-Path 'D:\Projects\Circuits').Path
codex mcp add rc-lab -- $python -B $server --root $projects
codex mcp get rc-lab
```

默认不开放独立 API，使用已登录的 Codex。仅当需要复现旧版接口时，可用以下命令代替上面的注册命令。仅在明确需要远程处理时才为 MCP 配置远程服务。发送内容限于问题、候选检查名或支路位号与网络名、求解结论。数据可能包含设计信息。

```powershell
codex mcp add rc-lab --env RC_LAB_API_BASE=http://127.0.0.1:8814/v1 --env RC_LAB_API_MODEL=Qwen2.5-0.5B-Instruct -- $python -B $server --root $projects --allow-api
```

| 工具 | 工作方式 |
|---|---|
| rc_catalog | 列出根目录下受支持的文件及演示案例 |
| rc_open | 传相对文件名或 demo:filter，返回本会话工程编号。多组工程需再传 group 确认图纸组 |
| rc_inspect、rc_parts | 按位号或网络查引脚、模型缺项和局部候选，可用 offset 翻页 |
| rc_recommend | 在最多 24 个局部候选中用 codex_astra 或 api 推荐，先筛选用户点名的电阻、电容，再检查模型选项 |
| rc_section | 指定 module，默认使用 1 V 理想源，可另设 voltage、load_ohm 和 load_pf。返回边界、误差、波形和网表文件 |
| rc_sweep | 对预检通过的原理图传 input、output、ground 和 ac/dc/tran 分析方式。rc_section 和 rc_sweep 均可用 values 按位号改 R/C，例如 {"C1":"200nF"}，只作用于本次副本 |
| rc_diagnose | 使用中文问题调用诊断和优化，默认 codex_astra，可选 rules，另行授权后可选 api |
| rc_design | 查看原图盘点和模块风险、查本地证据、提交草稿、执行列出的局部验证。静态分析可用 static_plan、static_loads、static_run、static_review、static_trial，以及[多工况对比](static-matrix.md)的 static_profiles 和 static_matrix，详见[场景参数及复算](static-module-simulation.md)。其他操作包括 overview、find、research、preview、run。缺模型审批保留给本机用户 |
| rc_experiment | 对独立芯片、工程有源支路、RP2040 测试固件或混合回路仿真，详见[模型与联合仿真](mixed-simulation.md) |
| rc_waveform | 用 run_id、check、case、offset 和 limit 分页读当前会话报告。索引从 0 开始，每次最多 200 点 |

.epro/.epro2 归档通过已安装的嘉立创专业版 CLI 转换临时副本，需要 lceda-pro 在 PATH 中。.eprj2、.eprj3、.eprj 使用原有读取器。板文件支持 .epcb2 和 .kicad_pcb，按指定焊盘检查直流压降。浏览器工作台也可以通过本机嘉立创 CLI 导入 .epro 和 .epro2 归档。MCP 默认把报告存到 runs/mcp。工程路径只从指定根目录选择，不提供任意文件读写或执行脚本的工具。

## 真实工程回归

运行 `python -X utf8 tools/check_mcp.py "自己的工程目录" --out runs/local-regression`。把绝对路径写入未跟踪的 work/regression-root.txt 或设置 RC_LAB_TEST_ROOT，随后 `python tools/verify_project.py` 会在通用测试之后增加本机项目回归。只有配置文件方式会读取同目录的 regression-baseline.json。基线按文件内容摘要和图纸组记录预检问题数、已验证支路及整图状态，不向仿真算法提供答案。更换工程版本时须复核变动后另立基线。

报告按导入、整图预检、局部数值对照分别记录。RC 仅模拟单电阻馈入，允许多只接地电容和并联负载；分压做 DC 扫描。不同地不直接合并，不把未识别的芯片当作理想器件。局部输出端外接引脚假设开路，额外负载显式给出。检测到疑似跨同一芯片反馈、未定阻容或不唯一支路时跳过。局部验证不覆盖闭环稳定性、芯片行为、通信或固件。已知整图阻断会如实记录，回归通过只表示相对基线没有退化。
