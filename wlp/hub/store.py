"""store.py —— 世界库（SQLite）：内核对象与关系、身份对照与治理、外围记录（信号 · 情景 · 结论 · 情景空间）

内核表按 config/world_schema.yaml 的对象类型建；外围表单独放，推演结果不写回内核表（1127：推演在外围，结果存情景空间）。
所有 JSON 字段以文本存，读出时解析。World 是只读内存视图，按世界版本缓存。
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from functools import cached_property

from wlp.util import DB_PATH, SEED_PATH, canon, sha16_bytes

DDL = """
-- ---------------- 内核：对象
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
-- ---------------- 产业事件本体（事件库分层：原库只读连接，新近事件进入本体；见 config/event_store.yaml 与 wlp/hub/events.py）
CREATE TABLE IF NOT EXISTS onto_event (id TEXT PRIMARY KEY, source_key TEXT, record_id TEXT, reason TEXT, entered_at TEXT, reported_at TEXT);
CREATE TABLE IF NOT EXISTS inbox (id TEXT PRIMARY KEY, doc TEXT, at TEXT);           -- 平台新接入事件的原文（平台即其生产侧）
CREATE TABLE IF NOT EXISTS source_access (at TEXT, source TEXT, op TEXT, records INTEGER);   -- 原库只读访问审计
-- ---------------- 内核：身份对照（治理对象）与治理决定
CREATE TABLE IF NOT EXISTS identity (relation TEXT, from_id TEXT, to_id TEXT, score REAL, status TEXT, via TEXT, rank INTEGER, note TEXT, ord INTEGER,
                                     PRIMARY KEY (relation, from_id, to_id));
CREATE TABLE IF NOT EXISTS decision (relation TEXT, from_id TEXT, to_id TEXT, decision TEXT, by_whom TEXT, at TEXT, note TEXT, PRIMARY KEY (relation, from_id, to_id));
-- ---------------- 连接：来源登记
CREATE TABLE IF NOT EXISTS source (name TEXT PRIMARY KEY, path TEXT, sha16 TEXT, rows INTEGER, imported_at TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
-- ---------------- 外围（不进内核）
CREATE TABLE IF NOT EXISTS signal (id TEXT PRIMARY KEY, doc TEXT, digest TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS scenario (id TEXT PRIMARY KEY, signal_id TEXT, doc TEXT, digest TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS outcome (id TEXT PRIMARY KEY, scenario_id TEXT, origin TEXT, doc TEXT, digest TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS finding (id TEXT PRIMARY KEY, kind TEXT, doc TEXT);
-- 多主体推演（wlp/agents/swarm/manager.py；参考 MiroFish 的模拟 / 任务 / 日志三类状态）
CREATE TABLE IF NOT EXISTS swarm_sim (id TEXT PRIMARY KEY, outcome_id TEXT, status TEXT, report_status TEXT, policy TEXT, doc TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS swarm_task (id TEXT PRIMARY KEY, sim_id TEXT, kind TEXT, status TEXT, progress INTEGER, message TEXT, error TEXT, created_at TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS swarm_log (sim_id TEXT, seq INTEGER, at TEXT, stage TEXT, action TEXT, details TEXT);
CREATE INDEX IF NOT EXISTS ix_swarm_log ON swarm_log(sim_id, seq);
CREATE TABLE IF NOT EXISTS plan_record (id TEXT PRIMARY KEY, chain_no INTEGER, doc TEXT, digest TEXT, created_at TEXT);   -- 项目策划方案（情景空间）
CREATE INDEX IF NOT EXISTS ix_product_node ON product(node_code);
CREATE INDEX IF NOT EXISTS ix_product_firm ON product(enterprise_code);
CREATE INDEX IF NOT EXISTS ix_identity_from ON identity(relation, from_id);
"""


def connect(path=None) -> sqlite3.Connection:
    p = path or DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists() and SEED_PATH.exists():
        # clone 下来直接可用：以仓库自带的静态世界快照初始化运行时库
        import shutil
        shutil.copy(SEED_PATH, p)
    con = sqlite3.connect(p, check_same_thread=False)
    con.row_factory = sqlite3.Row
    cols = [r[1] for r in con.execute("PRAGMA table_info(identity)")]
    if cols and 'ord' not in cols:      # 迁移：v0.1 早期库没有 ord 列；对照表可由 import / rebuild 重建
        con.execute('DROP TABLE identity')
    for t in ('article', 'event_cluster'):      # 迁移：v0.1 把语料复制进库；v0.2 起原库只读连接，不再复制
        con.execute(f'DROP TABLE IF EXISTS {t}')
    con.executescript(DDL)
    return con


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
