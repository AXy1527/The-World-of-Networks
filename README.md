# 网链世界平台（wanglian_platform）v0.5

态势感知与推演的独立平台。参照态势感知（zhilian-news-graph）与推演（industrial_agentic_rag_web）的代码重写，运行时不加载两边的任何代码。

平台**不重建完整本体**。大本体世界（产业节点、企业、产品概念、路线图链与项目）只导入推演要用的部分；在它上面建一个**产业事件本体**，作为感知和推演的打通点。

## 接入 iChainWorld 本体智能平台（v0.5）

平台（[ZJU-REAL/iChainWorld](https://github.com/ZJU-REAL/iChainWorld)）是**唯一数据源**：产业节点、企业、企业产品、产品概念、供应关系、资讯与事件都从平台读。

- **两种来源，同一接口**：`wlp/base/ichainworld.py`。有平台密钥（`cn_` 开头，只读 viewer 即可）时走平台开放 API（`/api/objects/{type}/search`、`/api/objects/{type}/related`，`X-Space` 限定空间）；没有密钥时读平台导出的离线快照 `data/ichainworld/snapshot.json`。配置见 `config/ichainworld.yaml`，密钥放 `config/ichainworld.env`（gitignored）。
- **字段用平台的**：`chain_nodes` / `companies` / `company_products` / `node_supply_relations`（`raw_supply` / `part_supply` / `equip_supply` / `serv_supply`，只取 confirmed）。节点编码与平台一致（`4.22.106.5`，L0—L4）；企业产品挂在 L5 时自动上朔到 L4。
- **过渡快照**：`POST /api/platform/snapshot` 把本地世界数据按平台字段导出，供应关系由链见依赖经「概念 → L4」对照折算，并补上同产业链内相邻环节（标注为过渡值）。拿到平台密钥后用 API 替换即可，接口不变。
- **逐期扩展推演**（`wlp/hub/sim/expanding.py`）：不预先生成子图。从冲击源开始，每期只向平台取「本期冲击超过阈值的环节」的邻居；节点进图时才去取挂在它上面的企业；态势感知的后续事件在对应期作为追加冲击注入。每个环节都记录**哪一期、因为什么进图**。不注入、不设预算时与一次性全图推演逐数一致（测试保证）。
- **接口**：`GET /api/platform`（数据源状态）· `POST /api/sim/expand {event_id|node|concept, severity, periods, budget, injections[]}`。影响推演页有「逐期扩展」卡片，可按期注入一条态势并重跑。
- 方案与对齐细节见 [docs/iChainWorld对接方案.html](./docs/iChainWorld对接方案.html)。

## 三层架构（v0.3）

| 层 | 代码 | 存储 | 放什么 |
|---|---|---|---|
| **群体智能编排层** | `wlp/agents/` | `data/orchestration.db` | AI 态势监测智能体（`agents/monitor`）、产业事件智能体、推演智能体、主体智能体群、策划智能体、报告智能体；任务、工作流、日志、模型网关；智能体工作记忆（识别过程、监测预警、多主体环境与对话） |
| **本体中枢** | `wlp/hub/` · `config/world_schema.yaml` | `data/world.db` | **事实区**：世界对象、关系、身份对照与治理、已准入的产业事件；**模型层**：事件类型、情景小类、参数登记、统一行动目录、函数登记；**假设区**：情景、推演结果（影响 / 多主体）、方案 |
| **数据底座** | `wlp/base/` | `data/sources/` + `data/world.db` 的来源登记与 `monitor_*` 表 | 原始资料只读连接（仓库样例文件，或生产 Mongo / Neo4j 实时库）、收件箱、访问审计；**监测动态库**（全网检索得到的动态全量留存、可追溯）；本体构建（import）从这里投射世界对象 |

- **进中枢的判据**：别的智能体要用、需要治理、结论要追溯、丢了不能重算 —— 任一为是就进中枢，否则留在产生它的智能体里。
- **事实区与假设区**：推演、策划只能写假设区（`guard_hypothesis`），写事实区会被拒绝；事实区只经本体构建、事件准入、治理确认改变。
- **智能体只经中枢协作**：产业事件智能体提交事件提案、中枢准入；推演智能体读情景写结果；主体智能体从中枢行动目录选动作；工作流只在步骤之间传中枢对象编号。
- 页面：侧栏按三层分组；「本体中枢 · 中枢总览」看分区、参数、行动、函数；「智能体工作台」从一条事件一键跑工作流（情景 → 影响推演 → 多主体推演 → 受冲击链方案对比 →（报告））。

方案与取舍见 [docs/世界架构调整方案-三层.html](./docs/世界架构调整方案-三层.html)。

> **设计文档**：[docs/态势感知与推演结合设计说明.html](./docs/态势感知与推演结合设计说明.html) —— 以《网链世界模型设计（1127）》为基准，讲清态势感知与推演在哪里结合，并详细展开**产业事件本体**（事件库分层、24 类事件 → 12 个情景小类、三段契约与过期判定、完整案例、口径边界）。文档自带样式与图示，用浏览器打开即可。

> **数据已随仓库提供**：`data/world_seed.db` 是静态世界快照（9.5 MB，产业节点 5190、企业 6831、产品概念 224、路线图链 104、项目 1006 与身份对照）；`data/sources/` 是重建世界与事件库所需的源文件（两张 xlsx、链见 / 路线图 / 桥接的纯 JSON、100 条资讯语料）。没有密钥、模型调用缓存和运行时状态。
> 运行时库 `data/world.db`（中枢）与 `data/orchestration.db`（编排层）不提交（`.gitignore`）：服务第一次连接时自动从快照复制中枢库，编排库自动新建。

## 两条主线

| 主线 | 用户路径 |
|---|---|
| 事件 → 影响 | 事件库浏览 → 选一个事件 → 推演影响（缺参数时补上）→ 调参数做假设分析 → 波及的产业链 →「测试方案」带着冲击进入项目策划 |
| 项目 → 方案 | 项目策划 → 选链 → 看原清单项目 → 关掉、替换或新增项目 → 与「不行动」「原清单」对比 2030 达标概率 → 可叠加事件冲击 → 保存方案 |
| 冲击 → 主体应对 | 影响推演结论 → 多主体推演：把冲击波及的省内企业与政府作为主体，逐期决策行动 → 与「不行动」对比 → 报告智能体写报告 → 访谈主体、追问报告 |

## 多主体推演（架构参考 MiroFish）

影响推演回答「冲击怎么传」，多主体推演回答「各主体会怎么应对、应对能不能赶上」。流水线参考 [MiroFish](https://github.com/666ghj/MiroFish) 的五步设计：

| 步骤 | MiroFish | 本平台（`wlp/swarm/`） |
|---|---|---|
| ① 种子 | 上传文档，构建 GraphRAG 图谱 | 影响推演结论（冲击源、强度、持续期、受波及环节） |
| ② 环境搭建 | 大模型从文档抽实体 → 生成 Agent 人设与模拟配置 | `env.py`：从**企业产品表真实挂接**里选主体（事件主体、同环节替代供给方、下游使用方、政府）；产能份额、库存月数、切换时滞由数据和规则算出，大模型只可选地写一句画像 |
| ③ 逐轮模拟 | OASIS 驱动 Agent 在社交平台发帖评论 | `runner.py`：每期「观察 → 决策 → 行动 → 改变网络 → 冲击重新传导」；动作有时滞，与影响推演 IOPE 的见效窗口同一口径；支持上帝视角注入（某期改变强度 / 持续期） |
| ④ 报告 | ReportAgent：先大纲，再逐章 ReACT 调用检索工具 | `agents.py`：同样「大纲 → 逐章 ReACT」，工具是总览 / 时间线 / 主体记录 / 环节对比 / 时机检查 / 访谈；工具次数上下限、冲突处理、剔除模型伪造的工具结果 |
| ⑤ 深度互动 | 与模拟中的 Agent 对话、追问 ReportAgent | 访谈主体（只依据画像与推演记录）、追问报告（可调工具） |
| 基础设施 | TaskManager 异步任务 + 进度；JSONL 日志；文件持久化 | `manager.py`：状态机 created→ready→completed、异步任务与进度轮询、增量日志，存 SQLite（`swarm_sim / swarm_task / swarm_log`） |

和 MiroFish 的关键区别：**数字全部由确定性引擎计算**，大模型只做两件事——从封闭动作集中选动作（选错退回规则，日志标明 `decided_by`），以及写报告 / 回答访谈（只能引用事实编号，引用不存在的句子删除；访谈声称做过没做的动作会被指出并重答）。规则策略完全可复现，不需要大模型也能跑完前三步。

> **许可说明**：MiroFish 采用 AGPL-3.0。本平台只借鉴其架构与流程设计，`wlp/swarm/` 的代码为独立实现，没有复制 MiroFish 源码；如果将来直接引入其代码，需要按 AGPL-3.0 开源本项目。

## 大模型（DeepSeek，可选）

默认配置沿用推演项目的设定：`deepseek-chat`，接口 `https://api.deepseek.com/v1`（`config/llm.yaml`）。任何 OpenAI 兼容的接口都可以用，在 `config/llm.env` 里覆盖 `LLM_BASE_URL` 和 `LLM_MODEL` 即可。**如果用推理型模型**（先输出思考再作答），不要在调用方传入较小的 `max_tokens`，否则答案可能为空；`config/llm.yaml` 里的 `max_tokens` 已按这种情况给足。
**启用方法**：在 `config/llm.env` 中写入 `LLM_API_KEY=你的密钥`，然后重启服务。`config/llm.env` 已加入 `.gitignore`。没有配置密钥时，平台按规则正常运行，所有 AI 区块会提示如何配置。

| 位置 | 大模型做什么 | 怎么防止编造 |
|---|---|---|
| 感知 · 事件抽取 | 抽取事件类型、主体、客体、方向、强度、持续时间；在候选产品概念中选出锚点 | 每一项都要附原文引用，引用在原文里找不到就丢弃；锚点只能从候选里选。结果的知识状态记为 I（推断）。规则能确定的动作词方向优先于模型 |
| 推演 · 研判解读 | 用一段话解读推演结果，列出接下来需要关注的点 | 每个要点必须引用事实编号 [F…]，编号不存在的要点丢弃 |
| 分析 · 态势简报 | 归纳本体事件和推演结论 | 每条必须引用 [E…] / [O…]，并可以跳回对应的事件或结论 |
| 策划 · 智能体 | 通过工具调用读取链图、达标缺口、冲击和项目清单，提出 2—3 套方案 | 每套方案都必须调用策划引擎评估，数字以引擎结果为准；没评估过的方案、对不上的百分数会被标出来 |
| 多主体 · 决策 / 报告 / 访谈 | 主体逐期选动作；报告智能体 ReACT 写报告；回答访谈与追问 | 动作只能从封闭集合选，选错退回规则；报告与追问只能引用事实编号；访谈只能说记录里的动作 |

大模型的调用记录存在 `llm_call` 表里，也作为缓存：同样的输入不会重复调用、不会重复计费，结果可以复现。人工复核按约定暂时不做。

## 事件库：该留的留，该进的进

参照 OntoFlow / OntoQL 的做法，配置在 `config/event_store.yaml`，实现在 `wlp/base/sources.py`（原库连接）与 `wlp/hub/events.py`（准入、退出、跨源查询）；生产环境用 `WLP_EVENT_STORE_CONFIG=event_store.live.yaml` 改连 Mongo / Neo4j 实时库。

- **留在原库**：历史事件留在态势感知的资讯库和事件簇库。平台只读连接，不搬、不改、不复制，每次读取都记审计（`source_access` 表）。查询时临时识别对象，结果不落库。
- **进入本体**：满足以下任一条件的事件成为 IndustryEvent 对象，挂到节点、企业和产品概念上，可以推演：
  - 新近：在时间窗内，默认 120 天。
  - 平台接入：从平台新接入的事件。
  - 人工纳入：用户手动把原库事件纳入。
- **退出本体**：过了时间窗、没有被人工纳入、也没有被推演结论引用的事件，会退出本体。原库记录不受影响。
- **跨源查询**：事件库和对象画像用同一个查询，同时返回本体事件和原库事件。

## AI 产业态势监测（感知 · 由同学贡献，v0.4 并入三层架构）

在三层里的位置：**监测智能体**在编排层（`wlp/agents/monitor/`），它以中枢的世界对象（104 链、1,756 链节点、5,190 产业节点、6,831 企业）为关注点检索全网；得到的**动态库**属于数据底座（`monitor_*` 表，全量留存、可追溯，与中枢同库便于研究员只读接口直接打开）。动态**不会**自动进入中枢事件——要推演某条动态，由产业事件智能体提案、中枢准入，和其他原库事件同一条路。

平台新增「AI 态势监测」入口：以平台的 104 条产业链、1,756 个链节点、6,831 家企业为关注点，每天全网检索、去重、归链，形成本地动态库，再合成因果链和产业简报。老师报告的 335 条动态 / 8 条因果链 / 10 篇简报作为种子与口径对照，不替代平台本体。

- 查询预算默认 300 次/天；链/赛道/宏观固定，L3、链节点、企业、英文按轮转。
- 动态挂到链 / 链节点 / 产业节点 / 企业；8 类、影响力 1-10、摘要、产业影响、对浙江影响。
- 研究员通过 **OAG API**（`/api/oag/v1/*`，Bearer Key）和 **MCP** 只读访问动态库，不再访问外部搜索。
- 监测库与推演事件库分层：动态不会自动进入 `onto_event`。

```bash
python -m wlp monitor init      # 建监测表、FTS、WAL
python -m wlp monitor seed      # 导入老师报告种子
python -m wlp monitor collect --mode daily --budget 300
python -m wlp monitor synth     # 因果链 + 日报
python -m wlp monitor status
```

详细部署、回补、OAG/MCP 合同见 [docs/monitor_oag.md](./docs/monitor_oag.md)。

## 运行

```bash
python -m pip install -r requirements.txt
python -m wlp run        # 从快照初始化 world.db，产业事件智能体按时间窗扫描原库 → 中枢准入 → 派生情景并推演；监测库为空时导入老师报告种子
python -m wlp serve      # http://127.0.0.1:8780/
```

`python -m wlp import` 是可选的：需要**从源文件重建世界**时才跑（约 35 秒），数据源已随仓库放在 `data/sources/`。也可用 `WLP_SOURCES_ROOT` 指向另一套源文件。

### 一键启动（推荐）

在自己的终端里执行，服务就属于登录会话，不会随 AI 工具调用结束被回收：

```bash
./scripts/run.sh              # 启动并自动打开浏览器；Ctrl-C 停止
./scripts/run.sh --headless   # 不打开浏览器
PORT=8781 ./scripts/run.sh    # 换端口（WLP_PORT）
```

脚本会自动挑选可用的 Python（先找托管 venv，再找系统 python3），不需要先激活环境；端口已有本平台在跑时只打开浏览器，不重复启动。

### 为什么服务会“一会就挂”

不是程序出错：日志里没有异常，进程是被外部终止的。平台是一个常驻的 HTTP 服务（浏览器每打开/刷新页面就向它要数据），它需要一直活着；用 AI 工具的“后台任务”启动时，进程挂在这个工具会话下，会话结束、工具调用超时或被清理时，进程跟着被回收。

这个环境里所有“脱离会话”的办法都被沙箱拦住了：`nohup`、`setsid`、`launchctl bootstrap`（I/O error）、`osascript` 控制终端（权限违例）、`crontab`（operation not permitted）。所以**服务要长期活着，必须由你自己的终端来托管**——用上面的 `./scripts/run.sh`，或装成登录自启：

```bash
./scripts/install_launchagent.sh    # macOS 登录 / 开机自启（需在自己终端运行一次）
```

### 离线使用（不启动服务、不连原库）

平台是纯本地应用：前端没有 CDN 依赖，数据全在本地 SQLite。所谓“离线”有两种，都支持：

1. **不启动服务，直接看快照** —— `data/world_offline.db` 是一份完整的状态快照（世界对象、34 条事件、情景、影响推演与多主体推演结果、方案、335 条监测动态），用任意 SQLite 工具或自己的脚本直接打开即可，不需要跑服务。
2. **离线模式启动** —— 用快照起一个只读为主的本地服务，不读源文件、不调模型：

```bash
./scripts/offline.sh            # 生成 / 刷新离线快照（data/world_offline.db）
./scripts/run.sh --offline      # 用快照启动，不依赖 data/sources/
```

快照与运行时库分开：`--offline` 会把快照复制成 `data/world_offline_run.db` 再跑，原快照不被改动。刷新快照时先让服务停一下或先 `./scripts/offline.sh` 再启动。

### 服务常驻

在 AI 工具的后台任务里启动的服务会随会话 / 工具调用结束被回收，这就是服务反复断的原因；工具沙箱内 `launchctl bootstrap` 也会报 I/O error。要让服务长期可用，请在**自己的终端**里执行：

```bash
./scripts/start.sh --daemon                 # 后台常驻，进程退出自动拉起
./scripts/install_launchagent.sh           # macOS 开机 / 登录自启（推荐）
```

停止：`lsof -ti :8780 | xargs kill`；装过 LaunchAgent 的还要 `launchctl bootout gui/$(id -u)/com.wanglian.platform`。

`python -m wlp reset` 可随时恢复演示初始状态（清掉接入的事件、保存的方案、治理决定与结论，重新按时间窗纳入 34 条本体事件）；世界数据与对照不变。端到端测试每次运行前会自动调用它。

改了算法以后，跑这两项测试：
- `tests/test_platform.py`：单元测试和等价性测试，共 34 项（大模型部分用假模型测试）；`tests/test_monitor.py`：监测模块 17 项（stub 搜索与模型）。都不发网络请求。
- `tests/e2e.cjs`：浏览器端到端测试，共 38 项，需要先启动服务。

## 结构

```
data/     world_seed.db（事实区静态快照）· world.db（中枢）· orchestration.db（编排层）· sources/（重建世界与事件库的源文件）· samples/
scripts/  start.sh（常驻启动）· install_launchagent.sh（开机自启）
config/   world_schema.yaml（本体中枢模型：对象分区 · 关系 · 函数 · 行动 · 事件模型）· event_store.yaml（事件库分层）· event_types.yaml …
wlp/
  base/            数据底座：sources（原库只读连接、收件箱、访问审计）· live_sources（生产 Mongo / Neo4j 只读连接）· importer（本体构建：从源文件投射世界对象）
  hub/             本体中枢：store（分区存储、假设区写入保护、快照）· model（模型层：事件模型、参数、行动、函数登记）
                   events（事件准入 / 退出 / 引用保护 / 跨源查询）· scenario（event_to_scenario）· sim/（影响推演）· plan（项目策划）· ontology/（治理）
  agents/          群体智能编排层：orchestrator（任务、日志）· workflow（工作流）· llm（模型网关）· monitor/（AI 态势监测：检索、去重、归链、分类、因果链、简报、OAG / MCP）
                   event_agent/（产业事件智能体：识别、抽取、提案、扫描任务、监测预警）· swarm/（主体智能体群）· planner（策划）· brief（解读）
  platform.py      三层装配；api.py HTTP（标准库）
web/      index.html · app.css · app.js（只调 /api）· graph.js（推演图谱，原生 SVG）
```

## 与参考实现的等价性

| 部分 | 对照对象 | 结果 |
|---|---|---|
| 影响推演 | 推演侧 JS 引擎，10 个情景 | 逐字段一致 |
| 对象识别 | 态势感知 NodeLinker，100 条真实资讯 | 一致 |
| 项目策划 | `plan_engine.js`，104 条链 × 原清单 | 逐年评级、达标概率、2030 分布、敏感性、达标缺口都一致 |
| 身份对照 | world_bridge | 一致，只有一处是有意修正（平票时不再消歧） |
