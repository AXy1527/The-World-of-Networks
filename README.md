# 网链世界平台（wanglian_platform）v0.2

态势感知与推演的独立平台。参照态势感知（zhilian-news-graph）与推演（industrial_agentic_rag_web）的代码重写，运行时不加载两边的任何代码。

平台**不重建完整本体**。大本体世界（产业节点、企业、产品概念、路线图链与项目）只导入推演要用的部分；在它上面建一个**产业事件本体**，作为感知和推演的打通点。

> **设计文档**：[docs/态势感知与推演结合设计说明.html](./docs/态势感知与推演结合设计说明.html) —— 以《网链世界模型设计（1127）》为基准，讲清态势感知与推演在哪里结合，并详细展开**产业事件本体**（事件库分层、24 类事件 → 12 个情景小类、三段契约与过期判定、完整案例、口径边界）。文档自带样式与图示，用浏览器打开即可。

> **数据已随仓库提供**：`data/world_seed.db` 是静态世界快照（9.5 MB，产业节点 5190、企业 6831、产品概念 224、路线图链 104、项目 1006 与身份对照）；`data/sources/` 是重建世界与事件库所需的源文件（两张 xlsx、链见 / 路线图 / 桥接的纯 JSON、100 条资讯语料）。没有密钥、模型调用缓存和运行时状态。
> 运行时库 `data/world.db` 不提交（`.gitignore`）：服务第一次连接时自动从快照复制生成。

## 两条主线

| 主线 | 用户路径 |
|---|---|
| 事件 → 影响 | 事件库浏览 → 选一个事件 → 推演影响（缺参数时补上）→ 调参数做假设分析 → 波及的产业链 →「测试方案」带着冲击进入项目策划 |
| 项目 → 方案 | 项目策划 → 选链 → 看原清单项目 → 关掉、替换或新增项目 → 与「不行动」「原清单」对比 2030 达标概率 → 可叠加事件冲击 → 保存方案 |

## 大模型（DeepSeek，可选）

默认配置沿用推演项目的设定：`deepseek-chat`，接口 `https://api.deepseek.com/v1`（`config/llm.yaml`）。任何 OpenAI 兼容的接口都可以用，在 `config/llm.env` 里覆盖 `LLM_BASE_URL` 和 `LLM_MODEL` 即可。**如果用推理型模型**（先输出思考再作答），不要在调用方传入较小的 `max_tokens`，否则答案可能为空；`config/llm.yaml` 里的 `max_tokens` 已按这种情况给足。
**启用方法**：在 `config/llm.env` 中写入 `LLM_API_KEY=你的密钥`，然后重启服务。`config/llm.env` 已加入 `.gitignore`。没有配置密钥时，平台按规则正常运行，所有 AI 区块会提示如何配置。

| 位置 | 大模型做什么 | 怎么防止编造 |
|---|---|---|
| 感知 · 事件抽取 | 抽取事件类型、主体、客体、方向、强度、持续时间；在候选产品概念中选出锚点 | 每一项都要附原文引用，引用在原文里找不到就丢弃；锚点只能从候选里选。结果的知识状态记为 I（推断）。规则能确定的动作词方向优先于模型 |
| 推演 · 研判解读 | 用一段话解读推演结果，列出接下来需要关注的点 | 每个要点必须引用事实编号 [F…]，编号不存在的要点丢弃 |
| 分析 · 态势简报 | 归纳本体事件和推演结论 | 每条必须引用 [E…] / [O…]，并可以跳回对应的事件或结论 |
| 策划 · 智能体 | 通过工具调用读取链图、达标缺口、冲击和项目清单，提出 2—3 套方案 | 每套方案都必须调用策划引擎评估，数字以引擎结果为准；没评估过的方案、对不上的百分数会被标出来 |

大模型的调用记录存在 `llm_call` 表里，也作为缓存：同样的输入不会重复调用、不会重复计费，结果可以复现。人工复核按约定暂时不做。

## 事件库：该留的留，该进的进

参照 OntoFlow / OntoQL 的做法，配置在 `config/event_store.yaml`，实现在 `wlp/events.py`。

- **留在原库**：历史事件留在态势感知的资讯库和事件簇库。平台只读连接，不搬、不改、不复制，每次读取都记审计（`source_access` 表）。查询时临时识别对象，结果不落库。
- **进入本体**：满足以下任一条件的事件成为 IndustryEvent 对象，挂到节点、企业和产品概念上，可以推演：
  - 新近：在时间窗内，默认 120 天。
  - 平台接入：从平台新接入的事件。
  - 人工纳入：用户手动把原库事件纳入。
- **退出本体**：过了时间窗、没有被人工纳入、也没有被推演结论引用的事件，会退出本体。原库记录不受影响。
- **跨源查询**：事件库和对象画像用同一个查询，同时返回本体事件和原库事件。

## AI 产业态势监测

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
python -m wlp run        # 从快照初始化 world.db，并按时间窗把原库新近事件纳入本体、完成推演
python -m wlp serve      # http://127.0.0.1:8780/
```

`python -m wlp import` 是可选的：需要**从源文件重建世界**时才跑（约 35 秒），数据源已随仓库放在 `data/sources/`。也可用 `WLP_SOURCES_ROOT` 指向另一套源文件。

### 服务常驻

在 AI 工具的后台任务里启动的服务会随会话 / 工具调用结束被回收，这就是服务反复断的原因；工具沙箱内 `launchctl bootstrap` 也会报 I/O error。要让服务长期可用，请在**自己的终端**里执行：

```bash
./scripts/start.sh --daemon                 # 后台常驻，进程退出自动拉起
./scripts/install_launchagent.sh           # macOS 开机 / 登录自启（推荐）
```

停止：`lsof -ti :8780 | xargs kill`；装过 LaunchAgent 的还要 `launchctl bootout gui/$(id -u)/com.wanglian.platform`。

`python -m wlp reset` 可随时恢复演示初始状态（清掉接入的事件、保存的方案、治理决定与结论，重新按时间窗纳入 34 条本体事件）；世界数据与对照不变。端到端测试每次运行前会自动调用它。

改了算法以后，跑这两项测试：
- `tests/test_platform.py`：单元测试和等价性测试，共 21 项（大模型部分用假模型测试，不发网络请求）。
- `tests/e2e.cjs`：浏览器端到端测试，共 26 项，需要先启动服务。

## 结构

```
data/     world_seed.db（静态世界快照）· sources/（重建世界与事件库的源文件）· samples/
scripts/  start.sh（常驻启动）· install_launchagent.sh（开机自启）
config/   event_store.yaml（事件库分层）· industry_event_ontology.yaml（事件 → 情景）· event_types.yaml · world_schema.yaml …
wlp/
  importer.py      世界数据导入（只读数据文件，不执行外部代码；事件不导入）
  events.py        产业事件库：原库只读连接、进入 / 退出本体、跨源查询、审计
  sense/           对象识别（重写 NodeLinker / 订阅词）与信号
  scenario.py      事件 → 情景（产业事件本体）
  sim/             影响推演（重写 simulation.js / sim_theory / wse_core）
  plan.py          项目策划（重写 plan_engine.js）+ 事件冲击叠加
  llm.py           大模型接入（OpenAI 兼容、JSON 模式、工具调用、缓存与审计、未配置时降级）
  reason/          extract（事件抽取）· planner_agent（策划智能体）· brief（解读与简报）
  platform.py      服务编排；api.py HTTP（标准库）
web/      index.html · app.css · app.js（只调 /api）
```

## 与参考实现的等价性

| 部分 | 对照对象 | 结果 |
|---|---|---|
| 影响推演 | 推演侧 JS 引擎，10 个情景 | 逐字段一致 |
| 对象识别 | 态势感知 NodeLinker，100 条真实资讯 | 一致 |
| 项目策划 | `plan_engine.js`，104 条链 × 原清单 | 逐年评级、达标概率、2030 分布、敏感性、达标缺口都一致 |
| 身份对照 | world_bridge | 一致，只有一处是有意修正（平票时不再消歧） |
