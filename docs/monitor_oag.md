# AI 产业态势监测：部署、回补、OAG 与 MCP

## 1. 它是什么

以平台本体为关注点的每日全球检索能力：

- **关注点**：104 条路线图产业链、1,756 个链节点、114 个重点 L3、6,831 家企业（重点池 900）、5,190 个产业节点。老师报告的 100 链只做种子、口径对照与演示，不是主口径。
- **每日查询**：默认 300 次（104 链 + 23 赛道 + 20 宏观 + 57 重点 L3 + 50 链节点 + 25 重点企业 + 12 英文 + 9 备用），按 least-recently-queried 轮转。
- **动态库**：SQLite `monitor_*` 表，全量动态、URL/标题/内容 SHA/SimHash 去重，可追溯来源。
- **组织**：动态自动挂到链、链节点、产业节点、企业；分类为 8 类，影响力 1-10，生成摘要/产业影响/对浙江影响。
- **因果链**：从高影响动态合成“触发—传导—兑现”链，引用动态 ID，标为假设。
- **简报**：日报（全局 + 板块）；老师报告的 10 篇专题以 seed 展示。
- **研究员访问**：OAG HTTP API（Bearer Key）+ MCP 工具，只读；新增自然语言 Ask、语义上下文与情境资产读取。
- **语义/资产层**：术语/别名、指标口径、动态/链/事件/简报资产、轻量哈希向量；支持 Ask 混合召回。
- **订阅预警**：按链/企业/板块/关键词订阅，每日采集后生成高影响预警。
- **链/事件简报**：在全局/板块简报之外，可从链或动态详情直接生成专题简报。

监测库与推演事件库分层：监测动态**不会**自动写入 `onto_event`，避免淹没推演链路。

## 2. 一次性初始化

```bash
cd /opt/world-of-networks
python -m wlp monitor init --db data/world.db     # 建表、FTS、WAL；确认 journal_mode=wal
python -m wlp monitor seed --db data/world.db     # 导入老师 335 条 / 8 因果链 / 10 简报 + 口径对照
python -m wlp monitor bootstrap --db data/world.db # 语义层 + 情境资产 + 哈希向量（约数十秒）
python -m wlp monitor status --db data/world.db
```

`monitor seed` 是幂等的；重复执行会覆盖 seed 行，但不会动 live 动态。

部署时用 `rsync --exclude '.env'`（以及 `config/llm.env`、`config/monitor.env`）；`--delete` 会删掉服务器上不在仓库里的密钥文件。

**部署前必须验证 WAL**：`monitor init` 会打印 `journal_mode`。如果 bind mount 上不是 `wal`，改用 named volume，或把 monitor 循环并入主容器；不要以 delete 模式运行采集器。

## 3. 每日运行

```bash
python -m wlp monitor plan --mode daily --budget 300        # 只生成计划，不发请求
python -m wlp monitor collect --mode daily --budget 300    # 采集一轮
python -m wlp monitor classify --limit 3000                # 批量分类（可 --shards 3 --shard 0/1/2 并行）
python -m wlp monitor synth                                # 因果链 + 日报
python -m wlp monitor loop                                 # 常驻：06:10 采集、07:30 日报、周一周报
```

容器：`world-monitor` 执行 `loop`；页面/API 也可手动触发，SQLite `monitor_lease` 防止并发。

### 回补 2026-11-17 ~ 2026-12-03

```bash
python -m wlp monitor backfill --rounds 3 --budget 300
```

每轮 300 次，最多 3 轮；连续两轮边际新增率 < 5% 自动停止。计划目标是约 700～900 次、1,000～2,500 条唯一动态。**不要**直接打 17×300；DeepSeek 只保证 `after:`，日切片会重复计费。若 preflight 确认支持 `before:`，再改用日切片。

### 检索密钥

二选一：

- 进程环境：`DEEPSEEK_SEARCH_API_KEY`、`LLM_API_KEY`；
- `config/monitor.env`（gitignored）：见 `config/monitor.env.example`。

DeepSeek Search/Fetch 与 LLM 可以共用同一个 DeepSeek key。搜索按成功调用计费（¥5/1000），预算与用量记录在 `monitor_daily` 和 `monitor_query`。

## 4. OAG HTTP API（研究员）

前缀：`/api/oag/v1`，只读，JSON 信封：

```json
{"data": ..., "meta": {"as_of": "...", "count": 20, "next_cursor": "..."}, "error": null}
```

鉴权：`Authorization: Bearer mo_...`。Key 用 CLI 创建，明文只显示一次：

```bash
python -m wlp monitor key add researcher-a
python -m wlp monitor key list
python -m wlp monitor key revoke KEY-xxxx
```

主要端点：

| 端点 | 说明 |
|---|---|
| `GET /items?q=&from=&to=&chain=&board=&track=&category=&min_impact=&origin=&limit=&cursor=&fields=content` | 动态检索；默认只返回摘要，`fields=content` 才带正文 |
| `GET /items/{id}` | 动态详情 |
| `GET /chains` | 104 条链 + 窗口内动态/高影响数 |
| `GET /chains/{no}/items` / `GET /chains/{no}/daily` | 链内动态 / 每日统计 |
| `GET /causal` / `GET /causal/{id}` | 因果链（假设性，引用动态 ID） |
| `GET /briefs` / `GET /briefs/{id}` | 产业简报 |
| `GET /timeline?entity=&days=` | 企业/实体的动态时间线 |
| `GET /context?chain=&node=&enterprise=&days=` | 本体上下文 + 相关动态 |
| `GET /stats` / `GET /runs` / `GET /crosswalk` | 统计、运行历史、口径对照 |
| `GET /openapi.json` | 端点与 MCP 工具清单 |

示例：

```bash
# 服务器本机
curl -H "Authorization: Bearer $OAG_KEY" \
  "http://127.0.0.1:8781/api/oag/v1/items?q=HBM&chain=25&min_impact=7&limit=10"
# 经旧前端 /world/ 对外
curl -H "Authorization: Bearer $OAG_KEY" \
  "http://<server>:10497/world/api/oag/v1/items?q=HBM&chain=25&min_impact=7&limit=10"
```

限流：默认 60 次/分钟、5,000 次/天/Key；审计在 `monitor_api_audit`。`WLP_OAG_ALLOW_ANONYMOUS=1` 只用于本地调试。

## 5. MCP

```bash
python -m wlp monitor mcp --transport stdio
python -m wlp monitor mcp --transport sse --host 127.0.0.1 --port 8790
```

Claude Desktop / Cursor 配置示例（服务器上直接走容器，无需在宿主 venv 装 mcp）：

```json
{
  "mcpServers": {
    "incore-ai-monitor": {
      "command": "docker",
      "args": ["exec", "-i", "world-mcp", "python", "-m", "wlp", "monitor", "mcp", "--transport", "stdio"]
    }
  }
}
```

如果本机 Python 环境已安装 `mcp>=1.9,<2`，也可以直接：

```json
{"command": "python", "args": ["-m", "wlp", "monitor", "mcp", "--transport", "stdio"]}
```

工具：`search_industry_dynamics`、`get_industry_dynamic`、`list_industry_chains`、`get_industry_chain_dynamics`、`get_industry_chain_daily`、`list_causal_chains`、`get_causal_chain`、`list_industry_briefs`、`get_industry_brief`、`get_monitor_stats`、`get_platform_chain`、`get_platform_node`、`ask_industry_situation`、`get_semantic_context`、`get_industry_asset`。

容器 `world-mcp` 暴露 `127.0.0.1:8782`（容器内 8790）。默认只绑本机；外部接入请走 SSH 隧道或加鉴权反代。`WLP_MCP_TOKEN` 预留给部署层，MCP 本身不实现 OAuth。

## 6. 质量与边界

- 规则链接是“证据”，不是标签；LLM 只能从候选链中选，支撑链选择的 quote 必须在原文出现，摘要数字必须能在原文找到，否则丢弃或回退标题。
- 因果链与简报是**假设性研判**（知识状态 I），不是事实；每条引用都能回查动态。
- 老师报告种子（`origin=seed`）不参与自动因果合成，不计入质量指标；报告内引用标签（HG-05 等）未映射到动态库。
- 监测库不写平台 `identity`、`source`，不改 `world_version` / `crosswalk_version`；平台导入更新后可用 `python -m wlp monitor relink` 重建口径对照。
- 留存：正文保留 90 天（`monitor maintain`），之后只留摘要/元数据；`llm_call` 与 API 审计保留 30 天。
- 预算：每日 300 次搜索 + 220 次抓取 + 180 次 LLM 调用；超出部分留待下次，不会静默超支。

## 7. 测试

```bash
python tests/test_monitor.py          # 临时库、stub 搜索、stub LLM，不发网络请求
NODE_PATH=<playwright-core> node tests/e2e.cjs http://127.0.0.1:8780
```

真实 preflight（手动，不计入 CI）：

```bash
python -m wlp monitor plan --mode daily --budget 10 --json
python -m wlp monitor collect --mode daily --budget 10 --fetch-limit 5
```

检查返回条目的日期、相关性、链归属、分类与成本，再放开每日预算。
