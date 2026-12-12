# AI 原生态势感知升级说明

> 版本：v0.1 · 2026-12-12  
> 范围：网链世界平台 · AI 态势监测  
> 入口：`/world/#monitor`

## 1. 这次升级做了什么

一句话：**把“老师人工做一次的产业监测报告”，升级为“本体驱动、每天运行、可被 Agent 直接消费的 AI 原生态势数据产品”。**

升级前：

- 老师用 19 个搜索智能体、380 条额度，半个月得到 335 条动态；
- 成果是 HTML 报告，研究员只能阅读；
- 产业链、节点、企业、事件之间没有可查询的统一资产；
- Agent 要分析产业态势，只能重新去外部搜索网页。

升级后：

- 平台每天自动检索、去重、归链、分类；
- 动态、链、事件、简报被组织成统一的情境资产；
- 研究员可以“问态势”，Agent 可以通过 OAG/MCP 直接查平台；
- 简报从“静态阅读”变成“可生成、可引用、可订阅、可回查”。

## 2. 总体架构

```text
应用层      AI 态势页（9 个标签）· 研究助手 · 链/事件简报 · 订阅预警 · 平台成效
服务层      OAG API · MCP 15 工具 · Ask · 模型网关 · Agent 运行记录
语义层      产业链本体 · 术语/别名 · 指标口径 · 语义版本
资产层      动态资产 · 链资产 · 事件资产 · 简报资产 · 资产关系 · 轻量向量
计算层      检索/抓取 · 去重 · 规则链接 · LLM 分类 · 因果/简报合成 · Embedding
底座层      SQLite world.db / orchestration.db · FTS5 · Docker · DeepSeek API
治理安全    知识状态 S/I/U · 引用校验 · Key/Scope · 审计 · 提示注入约束
```

## 3. 六项新增能力

### 3.1 监测语义层

新增 `wlp/agents/monitor/semantic.py` 和以下表：

- `monitor_semantic_term`：术语/别名 → 链、链节点、产业节点、企业、类别；
- `monitor_semantic_metric`：影响力、覆盖、浙江关联、知识状态、因果链门槛等指标口径；
- `monitor_semantic_version`：语义版本与摘要。

当前规模：

- **16,803 个术语/别名**；
- **5 条指标口径**；
- 覆盖链、赛道、板块、链节点、L3/L4 产业节点、企业、企业别名、类别、英文别名。

用途：

- 页面筛选与展示；
- Ask/分类/简报的候选词与上下文；
- OAG/MCP 的 `get_semantic_context`。

### 3.2 AI-Ready 情境资产层

新增 `wlp/agents/monitor/assets.py` 和以下表：

- `monitor_asset`：四类情境资产；
- `monitor_asset_link`：资产与链/节点/企业/事件的关系；
- `monitor_embedding`：轻量哈希向量。

当前资产：

| 类型 | 数量 | 内容 |
|---|---:|---|
| 动态资产 | 8,270 | 标题、摘要、来源、分类、影响力、链/节点/企业、证据 |
| 事件资产 | 1,674 | 事件、类型、时间、对象关系、准入信息 |
| 产业链资产 | 104 | 链节点、覆盖、近期高影响动态 |
| 简报资产 | 36 | 全局/板块/链/事件简报、图表、引用 |
| **合计** | **10,084** | 全部带 provenance 与状态 |

资产不替代原始表，而是面向 Agent 的统一读模型。

### 3.3 研究助手（Ask）

新增 `wlp/agents/monitor/ask.py`，提供自然语言问态势。

流程：

```text
问题 → 语义术语扩展 → 向量检索 → 链路/企业/关键词过滤
     → 取 Top 动态 → 生成 [D1]…[Dn] 事实表
     → 大模型回答（必须引用 [D#]）
     → 本地引用校验 → 记录 Agent 运行 → 返回答案
```

特点：

- 回答必须引用真实动态 ID，引用不存在则丢弃；
- 返回引用详情、相关资产、工具轨迹、Token、成本、耗时；
- 未配置模型或调用失败时退回抽取式摘要，仍带引用；
- 网页正文被视为“数据”，不执行其中的指令；
- 页面入口：`AI 态势监测 → 研究助手`；
- OAG 入口：`POST /api/oag/v1/ask`；
- MCP 工具：`ask_industry_situation`。

实测：

- 6 次 Ask 运行，引用率 **100%**；
- 单次约 2,700 tokens，成本约 ¥0.003；
- 问题示例：“最近昇腾在先进封装上有什么变化？”

### 3.4 模型网关与 Agent 运行记录

新增 `wlp/agents/monitor/gateway.py`：

- 任务分层：分类/普通提取走 fast，Ask/因果/简报走 deep；
- 模型可用 `MONITOR_FAST_MODEL`、`MONITOR_DEEP_MODEL` 覆盖；
- 记录 Token 与估算成本。

新增 `monitor_agent_run`：

- 问题、范围、状态；
- 工具轨迹（语义扩展、向量检索、关键词检索）；
- 回答、引用、模型、Prompt 版本；
- Token、成本、耗时、Key。

新增 `monitor_llm_usage`：

- 按日、用途、层级汇总调用、Token、成本；
- 平台成效页展示。

### 3.5 链/事件专题简报

保留原有全局/板块简报，新增：

- `POST /api/monitor/briefs/generate`；
- `scope_type=chain / enterprise / event`；
- 产业链详情页：**生成本链简报**；
- 动态详情页：**生成本事件简报**；
- 简报继续带图表，图表数值必须能在引用动态原文中找到；
- 老师报告 10 篇专题作为种子，带原始 SVG 图表。

### 3.6 订阅与预警

新增 `wlp/agents/monitor/subscriptions.py`：

- `monitor_subscription`：链/企业/板块/关键词订阅；
- `monitor_alert`：高影响预警；
- 每日采集后自动检查；
- 页面新增「订阅预警」标签；
- API：
  - `GET/POST /api/monitor/subscriptions`
  - `POST /api/monitor/subscriptions/check`
  - `GET /api/monitor/alerts`
  - `POST /api/monitor/alerts/{id}/read`

## 4. 页面变化

「AI 态势监测」现在有 9 个标签页：

1. 总览
2. 态势清单
3. 产业链跟踪
4. 因果链
5. 产业简报
6. **研究助手**（新增）
7. **订阅预警**（新增）
8. **平台成效**（新增）
9. 采集运行

新增上下文入口：

- 产业链详情：问本链 / 生成本链简报 / 订阅本链；
- 动态详情：问此事件 / 生成本事件简报 / 订阅相关动态；
- 平台成效：重建语义/资产/向量、检查订阅预警。

平台成效页展示：

- 情境资产总数与类型分布；
- 语义术语/指标口径/向量数量；
- Ask 运行次数、引用率、Token、成本；
- 简报/图表数量；
- 订阅与未读预警；
- 覆盖链/节点/企业；
- 模型用量明细；
- 能力矩阵：采集、归链、语义层、资产、Ask、链/事件简报、订阅。

## 5. 对外接口

### OAG API

新增：

| 端点 | 说明 |
|---|---|
| `POST /api/oag/v1/ask` | 自然语言问态势 |
| `GET /api/oag/v1/semantic` | 语义上下文 |
| `GET /api/oag/v1/assets` | 情境资产列表 |
| `GET /api/oag/v1/assets/{id}` | 资产详情 |
| `GET /api/oag/v1/agent/runs` | Ask/Agent 运行历史 |
| `GET /api/oag/v1/impact` | 升级成效指标 |

原有 items/chains/causal/briefs/timeline/context/stats 等接口保持不变。

### MCP

工具从 12 个增加到 **15 个**：

- `ask_industry_situation`
- `get_semantic_context`
- `get_industry_asset`

其余 12 个原有工具不变。

## 6. 数据与当前状态

截至 2026-12-12：

- 动态资产：**8,270**；
- 事件资产：**1,674**；
- 产业链资产：**104**；
- 简报资产：**36**；
- 情境资产合计：**10,084**；
- 语义术语：**16,803**；
- 平台简报：**28 篇带图表**；
- Ask：**6 次运行，引用率 100%**；
- 旧事件已从迁移前备份恢复为新的 `event` / `event_concern` 结构。

## 7. 代码与表结构

新增模块：

```text
wlp/agents/monitor/
  semantic.py        语义层构建与上下文
  assets.py          情境资产、资产关系、哈希向量、成效指标
  gateway.py         模型网关、Token/成本
  ask.py             问态势、检索、引用校验、Agent 运行
  subscriptions.py   订阅与预警
```

修改：

```text
wlp/agents/monitor/schema.py       schema v2：语义/资产/Agent/订阅/用量表
wlp/agents/monitor/api.py          OAG/monitor 新路由
wlp/agents/monitor/mcp_server.py   新增 3 个 MCP 工具
wlp/agents/monitor/synth.py        链/事件/企业简报
wlp/agents/monitor/scheduler.py    每日重建资产 + 检查订阅
wlp/agents/llm.py                  返回 usage，供网关计费
wlp/api.py                         OAG POST ask 鉴权
wlp/__main__.py                    monitor semantic/assets/bootstrap/ask
web/app.js / app.css               3 个新标签 + 上下文按钮
```

新增表：

```text
monitor_semantic_term
monitor_semantic_metric
monitor_semantic_version
monitor_asset
monitor_asset_link
monitor_embedding
monitor_agent_run
monitor_subscription
monitor_alert
monitor_llm_usage
```

## 8. 运行与部署

CLI：

```bash
python -m wlp monitor seed       # 导入老师种子 + 语义 + 资产
python -m wlp monitor bootstrap  # 语义层 + 情境资产 + 向量
python -m wlp monitor semantic   # 只建语义层
python -m wlp monitor assets     # 只建资产/向量
python -m wlp monitor ask "最近昇腾在先进封装上有什么变化？" --board 大算力
```

每日调度（北京时间）：

- 06:10 采集；
- 采集后重建语义/资产/向量，并检查订阅；
- 07:30 日报；
- 周一 08:10 周度合成。

服务器：

- `/opt/world-of-networks`；
- 容器 `world-platform`、`world-monitor`、`world-mcp`；
- 迁移前备份：`data/backups/20261212-pre-agent/`。

## 9. 验证

- `tests/test_monitor.py`：**22/22 通过**；
- `tests/test_platform.py`：**34/34 通过**；
- 浏览器：9 个标签页全部可打开，无 JS/API 错误；
- Ask：页面与 OAG 均验证通过；
- 链/事件简报：API 生成成功；
- 订阅：创建、检查、删除验证通过；
- MCP：15 个工具注册正常。

## 10. 边界与后续

当前边界：

- 向量是本地哈希词袋（256 维），不是模型 Embedding；
- Agent Runtime 是轻量运行记录，不含沙箱/细粒度工具权限；
- 订阅预警只落在平台内，未接邮件/企微；
- Ask 与简报是模型研判，引用可回查，但仍需研究员判断；
- 老师种子未逐条核验，不参与自动合成。

后续可做：

- 接入模型 Embedding + 向量库；
- Agent 工具权限、配额、沙箱；
- 订阅推送渠道；
- Ask 采纳/驳回反馈闭环；
- 链/事件简报的固定模板与质量评估。
