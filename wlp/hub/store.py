"""store.py —— 世界库（SQLite）：按三层分区存储，两个库文件

  data/world.db          本体中枢（事实区 + 假设区）与数据底座登记
  data/orchestration.db  群体智能编排层（ATTACH AS orch）：表名不带前缀也能查到，SQLite 按 main → orch 顺序解析

  本体中枢 · 事实区   世界对象、关系、身份对照与治理决定、已准入的产业事件与其涉及的对象
  本体中枢 · 假设区   情景、推演结果（影响 / 多主体）、方案 —— 只引用事实区，写入经 guard_hypothesis 校验
  数据底座           来源登记、收件箱、原库访问审计
  编排层             智能体工作记忆（识别过程、发现预警、多主体环境与日志）、任务、日志、模型调用缓存
表的归属见 ZONES。
所有 JSON 字段以文本存，读出时解析。World 是只读内存视图，按世界版本缓存。
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from functools import cached_property

from wlp.util import DB_PATH, SEED_PATH, canon, orch_path, sha16_bytes

DDL = """
-- ======================== 本体中枢 · 事实区（fact）：世界对象与关系。只有「本体构建（import）」「事件准入」「治理确认」能写
CREATE TABLE IF NOT EXISTS industry_node (code TEXT PRIMARY KEY, level INTEGER, name TEXT, parent TEXT, node_type TEXT, definition TEXT, seq INTEGER);
CREATE TABLE IF NOT EXISTS enterprise (code TEXT PRIMARY KEY, name TEXT, province TEXT, city TEXT, features TEXT, uscc TEXT, seq INTEGER);
CREATE TABLE IF NOT EXISTS product (product_code TEXT, enterprise_code TEXT, node_code TEXT, product_name TEXT, category TEXT, attach_status TEXT, seq INTEGER);
CREATE TABLE IF NOT EXISTS concept (id TEXT PRIMARY KEY, name TEXT, grp TEXT, group_name TEXT, lianjian_anchor TEXT, seq INTEGER);
CREATE TABLE IF NOT EXISTS dependency (edge_id TEXT PRIMARY KEY, upstream TEXT, downstream TEXT, relation_type TEXT, dependency REAL, substitutability REAL,
                                       lead_time INTEGER, criticality TEXT, status TEXT, label TEXT, seq INTEGER);
CREATE TABLE IF NOT EXISTS roadmap_chain (no INTEGER PRIMARY KEY, name TEXT, board TEXT, track TEXT, tier TEXT, rating TEXT, target TEXT, score REAL, direction TEXT);
CREATE TABLE IF NOT EXISTS chain_node (key TEXT PRIMARY KEY, chain_no INTEGER, idx INTEGER, name TEXT, short TEXT, category TEXT, share REAL, rating TEXT, firms TEXT, firm_list TEXT);
CREATE TABLE IF NOT EXISTS project (id TEXT PRIMARY KEY, name TEXT, chain TEXT, city TEXT, nature TEXT, cat TEXT, gen TEXT, flagship INTEGER, node INTEGER, node_conf TEXT, milestones TEXT);
CREATE TABLE IF NOT EXISTS action_type (key TEXT PRIMARY KEY, label TEXT, command TEXT, scope TEXT, deliverable TEXT, seq INTEGER);
-- 身份对照（治理对象）与治理决定
CREATE TABLE IF NOT EXISTS identity (relation TEXT, from_id TEXT, to_id TEXT, score REAL, status TEXT, via TEXT, rank INTEGER, note TEXT, ord INTEGER,
                                     PRIMARY KEY (relation, from_id, to_id));
CREATE TABLE IF NOT EXISTS decision (relation TEXT, from_id TEXT, to_id TEXT, decision TEXT, by_whom TEXT, at TEXT, note TEXT, PRIMARY KEY (relation, from_id, to_id));
-- 产业事件（经中枢准入）：事件属性是一等字段；证据留在底座原库，这里只存引用；concerns 为事件涉及的对象
CREATE TABLE IF NOT EXISTS event (id TEXT PRIMARY KEY, type TEXT, title TEXT, subject TEXT, object TEXT, participants TEXT, event_status TEXT,
                                  occurred_at TEXT, reported_at TEXT, admitted_at TEXT, admission TEXT, source_key TEXT, record_id TEXT, record_kind TEXT,
                                  corpus TEXT, review_status TEXT, evidence TEXT, context TEXT, binding_status TEXT, is_digest INTEGER, knowledge_status TEXT, digest TEXT);
CREATE TABLE IF NOT EXISTS event_concern (event_id TEXT, ord INTEGER, target TEXT, target_type TEXT, name TEXT, level INTEGER, role TEXT, via TEXT,
                                          PRIMARY KEY (event_id, ord));
CREATE INDEX IF NOT EXISTS ix_event_concern_target ON event_concern(target);
-- ======================== 本体中枢 · 假设区（hypothesis）：只引用事实区，不修改事实区
CREATE TABLE IF NOT EXISTS scenario (id TEXT PRIMARY KEY, event_id TEXT, doc TEXT, digest TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS sim_run (id TEXT PRIMARY KEY, kind TEXT, scenario_id TEXT, parent_id TEXT, origin TEXT, doc TEXT, digest TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS plan_record (id TEXT PRIMARY KEY, chain_no INTEGER, doc TEXT, digest TEXT, created_at TEXT);
-- ======================== 数据底座（base）：来源登记、收件箱（平台接入的原文）、原库访问审计
CREATE TABLE IF NOT EXISTS source (name TEXT PRIMARY KEY, path TEXT, sha16 TEXT, rows INTEGER, imported_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS inbox (id TEXT PRIMARY KEY, doc TEXT, at TEXT);
CREATE TABLE IF NOT EXISTS source_access (at TEXT, source TEXT, op TEXT, records INTEGER);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE INDEX IF NOT EXISTS ix_product_node ON product(node_code);
CREATE INDEX IF NOT EXISTS ix_product_firm ON product(enterprise_code);
CREATE INDEX IF NOT EXISTS ix_identity_from ON identity(relation, from_id);
"""


# 编排层（orch 库）：智能体工作记忆、任务、日志、模型网关缓存
DDL_ORCH = """
-- ======================== 群体智能编排层（agents）：智能体工作记忆、任务、日志、模型网关缓存
CREATE TABLE IF NOT EXISTS orch.ag_perception (event_id TEXT PRIMARY KEY, doc TEXT, at TEXT);          -- 产业事件智能体：识别过程（候选打分、命中词、企业角色）
CREATE TABLE IF NOT EXISTS orch.ag_finding (id TEXT PRIMARY KEY, kind TEXT, doc TEXT);                 -- 产业事件智能体：监测发现与预警（可重算）
CREATE TABLE IF NOT EXISTS orch.ag_swarm (id TEXT PRIMARY KEY, sim_run_id TEXT, status TEXT, report_status TEXT, policy TEXT, doc TEXT, created_at TEXT, updated_at TEXT);   -- 主体智能体群：环境、逐期记录、报告、对话
CREATE TABLE IF NOT EXISTS orch.ag_task (id TEXT PRIMARY KEY, agent TEXT, ref TEXT, kind TEXT, status TEXT, progress INTEGER, message TEXT, error TEXT, result TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS orch.ag_log (ref TEXT, seq INTEGER, at TEXT, agent TEXT, stage TEXT, action TEXT, details TEXT);
CREATE INDEX IF NOT EXISTS orch.ix_ag_log ON ag_log(ref, seq);
CREATE TABLE IF NOT EXISTS orch.llm_call (key TEXT, purpose TEXT, model TEXT, at TEXT, ms INTEGER, ok INTEGER, usage TEXT, request TEXT, response TEXT);
CREATE INDEX IF NOT EXISTS orch.ix_llm_key ON llm_call(key);
"""

ORCH_TABLES = ('ag_perception', 'ag_finding', 'ag_swarm', 'ag_task', 'ag_log', 'llm_call')


def connect(path=None) -> sqlite3.Connection:
    p = path or DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists() and SEED_PATH.exists():
        # clone 下来直接可用：以仓库自带的静态世界快照初始化运行时库
        import shutil
        shutil.copy(SEED_PATH, p)
    con = sqlite3.connect(p, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    # 监测采集器与 Web 服务会同时读写：WAL + busy_timeout 是必需品（来自监测模块）。
    # journal_mode 若因独占锁设置失败，由 monitor init 显式报错；这里不降级。
    con.execute('PRAGMA busy_timeout=10000')
    try:
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('PRAGMA synchronous=NORMAL')
    except sqlite3.OperationalError:
        pass
    con.execute('ATTACH DATABASE ? AS orch', (str(orch_path(p)),))
    try:
        con.execute('PRAGMA orch.journal_mode=WAL')
    except sqlite3.OperationalError:
        pass
    cols = [r[1] for r in con.execute("PRAGMA table_info(identity)")]
    if cols and 'ord' not in cols:      # 迁移：v0.1 早期库没有 ord 列；对照表可由 import / rebuild 重建
        con.execute('DROP TABLE identity')
    for t in ('article', 'event_cluster'):      # 迁移：v0.1 把语料复制进库；v0.2 起原库只读连接，不再复制
        con.execute(f'DROP TABLE IF EXISTS {t}')
    # 迁移：三层架构前的运行时表（信号 / 结论 / 发现 / 多主体）。都是运行时数据，丢弃后由 `python -m wlp reset` 重建
    legacy = ('signal', 'outcome', 'finding', 'onto_event', 'swarm_sim', 'swarm_task', 'swarm_log')
    have = {r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
    if have & set(legacy):
        for t in legacy:
            con.execute(f'DROP TABLE IF EXISTS {t}')
        if 'scenario' in have and 'event_id' not in [r[1] for r in con.execute('PRAGMA table_info(scenario)')]:
            con.execute('DROP TABLE scenario')
        meta_set(con, 'needs_reset', True)
    con.executescript(DDL)
    con.executescript(DDL_ORCH)
    # 迁移：拆库前编排层表在中枢库里 → 搬到 orch 库后删除（中枢库里只剩事实区、假设区与底座）
    main_has = {r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type='table'")}
    for t in ORCH_TABLES:
        if t in main_has:
            if not con.execute(f'SELECT 1 FROM orch.{t} LIMIT 1').fetchone():
                con.execute(f'INSERT INTO orch.{t} SELECT * FROM main.{t}')
            con.execute(f'DROP TABLE main.{t}')
    con.commit()
    # 监测动态库（数据底座 · monitor_* 表与 FTS，幂等）：与中枢同库，便于研究员只读接口直接打开 world.db
    from wlp.agents.monitor import schema as monitor_schema
    monitor_schema.ensure(con)
    return con


# 每张表属于哪一层 / 哪一区（测试校验 DDL 中的表全部登记）
ZONES = {
    'fact': ('industry_node', 'enterprise', 'product', 'concept', 'dependency', 'roadmap_chain', 'chain_node', 'project', 'action_type', 'identity', 'decision', 'event', 'event_concern'),
    'hypothesis': ('scenario', 'sim_run', 'plan_record'),
    'base': ('source', 'inbox', 'source_access', 'meta'),
    'agents': ('ag_perception', 'ag_finding', 'ag_swarm', 'ag_task', 'ag_log', 'llm_call'),
    # 数据底座 · 监测动态库（AI 产业态势监测，wlp/agents/monitor）：全网检索得到的动态全量留存、可追溯，
    # 以及监测智能体对它们的分类、因果链、简报；默认不进入中枢事件（不进 event），避免淹没推演链路
    'monitor': (),
}
TABLE_ZONE = {t: z for z, ts in ZONES.items() for t in ts}


def zone_of(table: str) -> str | None:
    """表所属分区；monitor_* 前缀（含 FTS 影子表）一律归监测动态库"""
    return TABLE_ZONE.get(table) or ('monitor' if table.startswith('monitor_') else None)
# 快照（data/world_seed.db）只含事实区的世界数据与底座的来源登记；事件、假设区与编排层都是运行时数据
SEED_TABLES = tuple(t for t in ZONES['fact'] if t not in ('event', 'event_concern', 'decision')) + ('source', 'meta')
# reset 清理：假设区 + 编排层 + 事件与治理决定 + 收件箱与审计（世界数据、对照基线保持）
# 离线快照：世界数据 + 已准入事件 + 假设区 + 方案 + 监测动态库（不含编排层任务 / 日志 / 模型缓存）
OFFLINE_TABLES = SEED_TABLES + ('event', 'event_concern', 'decision') + ZONES['hypothesis']
RUNTIME_TABLES = ZONES['hypothesis'] + ZONES['agents'][:-1] + ('event', 'event_concern', 'decision', 'inbox', 'source_access')


class ZoneViolation(Exception):
    """假设区 / 编排层的写入试图修改事实区"""


def guard_hypothesis(con, *, writer: str):
    """返回一个只允许写假设区与编排层的执行器：推演、策划、多主体推演通过它落库，写事实区会被拒绝。
    用法：w = guard_hypothesis(con, writer='impact'); w('INSERT INTO sim_run ...', args)"""
    import re as _re
    pat = _re.compile(r'^\s*(INSERT(?:\s+OR\s+\w+)?\s+INTO|UPDATE|DELETE\s+FROM|REPLACE\s+INTO)\s+(\w+)', _re.I)

    def run(sql: str, args=()):
        m = pat.match(sql)
        if m and zone_of(m.group(2)) not in ('hypothesis', 'agents'):
            raise ZoneViolation(f'{writer} 不能写 {m.group(2)}（{zone_of(m.group(2)) or "未登记"}）：假设区只能引用事实区，不能修改')
        return con.execute(sql, args)
    return run


def write_seed(con, out, tables=None) -> dict:
    """静态快照：新库按当前 DDL 建表，复制给定的表（缺省 SEED_TABLES = 事实区世界数据 + 来源登记），
    VACUUM 清掉空闲页里的旧字符串。

    tables 传 OFFLINE_TABLES 时得到「离线快照」：世界数据 + 事件 + 情景 + 推演结果 + 方案 + 监测动态库，
    复制成 world.db 后不连原库、不调模型也能打开全部页面（推演结果标为过期也没关系，只作展示）。"""
    from pathlib import Path
    out = Path(out)
    if out.exists():
        out.unlink()
    c2 = sqlite3.connect(out)
    c2.execute('PRAGMA journal_mode=OFF')       # 新建的单文件库，不必马上写 WAL，便于直接复制
    c2.executescript(DDL)
    if tables is None:
        from wlp.util import orch_path
        c2.execute('ATTACH DATABASE ? AS orch', (str(orch_path(out)),))
        c2.executescript(DDL_ORCH)
    n = {}
    want = list(tables or SEED_TABLES)
    if tables:                                  # 离线快照：监测库按前缀整片带上（含 FTS 影子表）
        from wlp.agents.monitor import schema as ms
        ms.ensure(c2)                           # 先建好监测表与 FTS（幂等），再复制数据
        # FTS 影子表（_fts / _fts_data / _fts_idx / _fts_content / _fts_docsize / _fts_config）由 ensure 建好，
        # 数据靠 rebuild_fts 重建，不手工复制（config 表已有默认行，会撞唯一约束）
        want += sorted(r[0] for r in con.execute("SELECT name FROM main.sqlite_master WHERE type='table' AND name LIKE 'monitor_%'")
                       if r[0] not in want and '_fts' not in r[0])
    for t in want:
        if not con.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name=?", (t,)).fetchone():
            continue
        cols = [r[1] for r in con.execute(f'PRAGMA table_info({t})')]
        rows = con.execute(f'SELECT {",".join(cols)} FROM {t}').fetchall()
        c2.executemany(f'INSERT OR REPLACE INTO {t}({",".join(cols)}) VALUES({",".join("?" * len(cols))})', [tuple(r) for r in rows])
        n[t] = len(rows)
    c2.execute("DELETE FROM meta WHERE key='needs_reset'")
    # 来源路径只保留仓库内相对路径（旧库可能记着本机绝对路径）
    rel = {'platform.chain_table': 'data/sources/chain_table-official-v1-r1.xlsx', 'platform.enterprise_products': 'data/sources/enterprise_products-official-v1-r1.xlsx',
           'lianjian': 'data/sources/lianjian.json', 'roadmap': 'data/sources/data_plan.json', 'lianjian.actions+bridge': 'data/sources/wse.json'}
    for name, path in c2.execute('SELECT name, path FROM source').fetchall():
        if path.startswith('/') and name in rel:
            c2.execute('UPDATE source SET path=? WHERE name=?', (rel[name], name))
    if tables:                                  # 离线快照带上监测元数据与已发布的口径对照，方舟/演示不依赖原库
        c2.execute("INSERT OR REPLACE INTO meta(key,value) SELECT key,value FROM main.meta WHERE key NOT IN ('needs_reset')")
        try:
            from wlp.agents.monitor import schema as ms
            ms.rebuild_fts(c2)                  # FTS 影子表随主表复制；重建索引保证可检索
        except Exception:  # noqa: BLE001  FTS 不可用时退 LIKE，不影响页面
            pass
    c2.commit()
    c2.execute('VACUUM')
    c2.close()
    return n


def meta_get(con, key, default=None):
    r = con.execute('SELECT value FROM meta WHERE key=?', (key,)).fetchone()
    return json.loads(r['value']) if r else default


def meta_set(con, key, value):
    con.execute('INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)', (key, json.dumps(value, ensure_ascii=False)))


def world_version(con) -> str:
    """世界版本 = 全部来源摘要（导入的数据变了，版本就变）"""
    rows = con.execute('SELECT name, sha16 FROM source ORDER BY name').fetchall()
    return sha16_bytes(canon([[r['name'], r['sha16']] for r in rows]).encode())


def crosswalk_version(con) -> str:
    """对照版本 = 身份对照表内容摘要（治理决定、算法或数据一变，版本就变；引用旧对照的推演结论随之过期）"""
    rows = con.execute('SELECT relation, from_id, to_id, score, status, rank FROM identity ORDER BY relation, from_id, to_id').fetchall()
    return sha16_bytes(canon([list(r) for r in rows]).encode())


class World:
    """内核的只读内存视图。推演与感知都从这里取数，不直接查库。"""

    def __init__(self, con: sqlite3.Connection):
        self.con = con
        self.version = world_version(con)
        self.crosswalk_version = crosswalk_version(con)

    # ---------------- 产业节点
    @cached_property
    def nodes(self) -> dict:
        return {r['code']: dict(r) for r in self.con.execute('SELECT * FROM industry_node ORDER BY seq')}

    @cached_property
    def children(self) -> dict:
        ch = defaultdict(list)
        for c, n in self.nodes.items():
            if n['parent']:
                ch[n['parent']].append(c)
        return ch

    def ancestor_at_level(self, code: str, level: int):
        n = self.nodes.get(code)
        guard = 0
        while n and n['level'] > level and guard < 10:
            n = self.nodes.get(n['parent'])
            guard += 1
        return n if n and n['level'] == level else None

    def descendants(self, code: str) -> list:
        """与参考实现同一遍历顺序（栈：后进先出），订阅词去重依赖这个顺序"""
        out, stack = [], list(self.children.get(code, []))
        while stack:
            cur = stack.pop()
            n = self.nodes.get(cur)
            if n is None:
                continue
            out.append(n)
            stack.extend(self.children.get(cur, []))
        return out

    # ---------------- 企业与挂接
    @cached_property
    def enterprises(self) -> dict:
        out = {r['code']: dict(r, features=json.loads(r['features'] or '[]'), node_codes=[]) for r in self.con.execute('SELECT * FROM enterprise ORDER BY seq')}
        for r in self.con.execute('SELECT enterprise_code, node_code FROM product ORDER BY seq'):
            f = out.get(r['enterprise_code'])
            if f is not None and r['node_code'] and r['node_code'] not in f['node_codes']:
                f['node_codes'].append(r['node_code'])
        return out

    @cached_property
    def firms_by_node(self) -> dict:
        """node_code -> {enterprise_code: 产品数}"""
        by = defaultdict(lambda: defaultdict(int))
        for r in self.con.execute('SELECT enterprise_code, node_code FROM product WHERE node_code IS NOT NULL AND node_code != ""'):
            by[r['node_code']][r['enterprise_code']] += 1
        return by

    def enterprises_under(self, code: str) -> list:
        codes = {code, *(n['code'] for n in self.descendants(code))}
        seen = set()
        for c in codes:
            seen.update(self.firms_by_node.get(c, {}).keys())
        return sorted((self.enterprises[f] for f in seen if f in self.enterprises), key=lambda f: f['code'])

    @cached_property
    def firms_by_l4(self) -> dict:
        by = defaultdict(lambda: defaultdict(int))
        for node, firms in self.firms_by_node.items():
            l4 = self.ancestor_at_level(node, 4)
            if l4:
                for f, k in firms.items():
                    by[l4['code']][f] += k
        return by

    # ---------------- 产品概念与依赖
    @cached_property
    def concepts(self) -> dict:
        return {r['id']: dict(r, lianjian_anchor=json.loads(r['lianjian_anchor'] or '{}')) for r in self.con.execute('SELECT * FROM concept ORDER BY seq')}

    @cached_property
    def dependencies(self) -> list:
        return [dict(r) for r in self.con.execute('SELECT * FROM dependency ORDER BY seq')]

    # ---------------- 路线图
    @cached_property
    def chains(self) -> dict:
        out = {r['no']: dict(r, nodes=[]) for r in self.con.execute('SELECT * FROM roadmap_chain ORDER BY no')}
        for r in self.con.execute('SELECT * FROM chain_node ORDER BY chain_no, idx'):
            out[r['chain_no']]['nodes'].append(dict(r, firm_list=json.loads(r['firm_list'] or '[]')))
        return out

    @cached_property
    def actions(self) -> dict:
        return {r['key']: dict(r) for r in self.con.execute('SELECT * FROM action_type ORDER BY seq')}

    # ---------------- 身份对照（只取生效的：rank 0 且未被驳回）
    @cached_property
    def identity(self) -> dict:
        out = defaultdict(lambda: defaultdict(list))
        for r in self.con.execute('SELECT * FROM identity ORDER BY relation, from_id, rank'):
            out[r['relation']][r['from_id']].append(dict(r))
        return out

    def active(self, relation: str, from_id: str) -> list:
        return [x for x in self.identity[relation].get(from_id, []) if x['rank'] == 0 and x['status'] != 'rejected']

    @cached_property
    def concept_anchor(self) -> dict:
        """concept_id -> 生效的平台节点对照（含 L4）"""
        out = {}
        for cid in self.concepts:
            a = self.active('concept_anchor', 'C:' + cid)
            if a:
                code = a[0]['to_id'][2:]
                n = self.nodes[code]
                l4 = code if n['level'] == 4 else n['parent']
                out[cid] = dict(node=code, node_name=n['name'], l4=l4, l4_name=self.nodes[l4]['name'], status=a[0]['status'], score=a[0]['score'], note=a[0]['note'])
        return out

    @cached_property
    def l4_concepts(self) -> dict:
        out = defaultdict(list)
        for cid, a in self.concept_anchor.items():
            out[a['l4']].append(cid)
        return out

    @cached_property
    def concept_roadmap(self) -> dict:
        """concept_id -> [[链内节点 key, 链名, 节点简称]]"""
        out = defaultdict(list)
        for r in self.con.execute("SELECT * FROM identity WHERE relation='node_concept' AND status != 'rejected' ORDER BY from_id, to_id"):
            key = r['from_id'][2:]
            ch = self.chains[int(key[1:4])]
            out[r['to_id'][2:]].append([key, ch['name'], ch['nodes'][int(key[6:])]['short']])
        return {k: sorted(v) for k, v in out.items()}
