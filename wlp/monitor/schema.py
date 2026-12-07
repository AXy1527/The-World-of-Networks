"""schema.py —— 监测库 DDL、迁移与 FTS。

所有表以 monitor_ 前缀命名；不碰平台内核表、identity、source。
FTS5 优先 trigram（支持中文子串），不可用时退 unicode61；再不可用退 LIKE。
"""
from __future__ import annotations

import sqlite3

DDL = """
-- ---------------- 监测目标（查询目标；链接目标直接查平台本体表）
CREATE TABLE IF NOT EXISTS monitor_target (
  kind TEXT NOT NULL, ref TEXT NOT NULL, label TEXT, parent_ref TEXT,
  priority REAL DEFAULT 0.5, cadence_hours INTEGER DEFAULT 24,
  query_template TEXT, enabled INTEGER DEFAULT 1,
  last_query_at TEXT, next_due_at TEXT, yield_7d REAL DEFAULT 0,
  meta_json TEXT,
  PRIMARY KEY (kind, ref)
);
CREATE INDEX IF NOT EXISTS ix_mtarget_due ON monitor_target(kind, enabled, next_due_at);

-- ---------------- 运行与逐查询审计
CREATE TABLE IF NOT EXISTS monitor_run (
  id TEXT PRIMARY KEY, kind TEXT, trigger TEXT, started_at TEXT, finished_at TEXT,
  status TEXT, stats_json TEXT, error TEXT, owner TEXT
);
CREATE INDEX IF NOT EXISTS ix_mrun_started ON monitor_run(started_at);

CREATE TABLE IF NOT EXISTS monitor_query (
  id TEXT PRIMARY KEY, run_id TEXT, target_id TEXT, query_text TEXT, provider TEXT,
  window_from TEXT, window_to TEXT, n_results INTEGER DEFAULT 0, n_new INTEGER DEFAULT 0,
  n_dup INTEGER DEFAULT 0, n_dropped INTEGER DEFAULT 0, status TEXT, error TEXT,
  ms INTEGER, cost_estimate REAL DEFAULT 0, query_hash TEXT
);
CREATE INDEX IF NOT EXISTS ix_mquery_run ON monitor_query(run_id);
CREATE INDEX IF NOT EXISTS ix_mquery_hash ON monitor_query(query_hash);

-- ---------------- 动态主表
CREATE TABLE IF NOT EXISTS monitor_item (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL, title_norm TEXT,
  url TEXT, canonical_url TEXT,
  source TEXT, source_domain TEXT,
  published_at TEXT, published_date TEXT, first_seen_at TEXT, date_estimated INTEGER DEFAULT 0,
  excerpt TEXT, content TEXT, content_sha TEXT,
  simhash INTEGER, simhash_b0 INTEGER, simhash_b1 INTEGER, simhash_b2 INTEGER, simhash_b3 INTEGER,
  origin TEXT DEFAULT 'web', provider TEXT, content_source TEXT, lang TEXT,
  seed_ref TEXT, duplicate_of TEXT, duplicate_count INTEGER DEFAULT 0,
  content_version INTEGER DEFAULT 1, created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_mitem_date ON monitor_item(published_date);
CREATE INDEX IF NOT EXISTS ix_mitem_domain ON monitor_item(source_domain, published_date);
CREATE INDEX IF NOT EXISTS ix_mitem_sha ON monitor_item(content_sha);
CREATE INDEX IF NOT EXISTS ix_mitem_simhash ON monitor_item(simhash);
CREATE INDEX IF NOT EXISTS ix_mitem_sh0 ON monitor_item(simhash_b0);
CREATE INDEX IF NOT EXISTS ix_mitem_sh1 ON monitor_item(simhash_b1);
CREATE INDEX IF NOT EXISTS ix_mitem_sh2 ON monitor_item(simhash_b2);
CREATE INDEX IF NOT EXISTS ix_mitem_sh3 ON monitor_item(simhash_b3);
CREATE INDEX IF NOT EXISTS ix_mitem_dup ON monitor_item(duplicate_of);
CREATE UNIQUE INDEX IF NOT EXISTS ux_mitem_canonical ON monitor_item(canonical_url)
  WHERE canonical_url IS NOT NULL AND canonical_url <> '';

CREATE TABLE IF NOT EXISTS monitor_item_alias (
  item_id TEXT NOT NULL, url TEXT NOT NULL, source TEXT, seen_at TEXT,
  PRIMARY KEY (item_id, url)
);

-- ---------------- 动态 → 链/赛道/节点/企业
CREATE TABLE IF NOT EXISTS monitor_link (
  item_id TEXT NOT NULL, target_type TEXT NOT NULL, target_id TEXT NOT NULL,
  score REAL DEFAULT 0, method TEXT, rank_no INTEGER DEFAULT 0,
  evidence_json TEXT, model TEXT, version TEXT,
  PRIMARY KEY (item_id, target_type, target_id)
);
CREATE INDEX IF NOT EXISTS ix_mlink_target ON monitor_link(target_type, target_id);
CREATE INDEX IF NOT EXISTS ix_mlink_item ON monitor_link(item_id);

-- ---------------- 分类/研判结果（每条动态一行，重跑覆盖）
CREATE TABLE IF NOT EXISTS monitor_classification (
  item_id TEXT PRIMARY KEY, version TEXT, content_sha TEXT,
  primary_chain_no INTEGER, chains_json TEXT,
  category TEXT, impact INTEGER, summary TEXT,
  industry_impact TEXT, zhejiang_impact TEXT,
  entities_json TEXT, quotes_json TEXT,
  method TEXT, model TEXT, confidence REAL,
  dropped_json TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_mclass_chain ON monitor_classification(primary_chain_no);
CREATE INDEX IF NOT EXISTS ix_mclass_impact ON monitor_classification(impact);

-- ---------------- 因果链与简报
CREATE TABLE IF NOT EXISTS monitor_causal (
  id TEXT PRIMARY KEY, title TEXT, window_from TEXT, window_to TEXT,
  thesis TEXT, steps_json TEXT, confidence REAL, evidence_kind TEXT,
  status TEXT, method TEXT, model TEXT, prompt_version TEXT, source TEXT,
  digest TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_mcausal_window ON monitor_causal(window_from, window_to);

CREATE TABLE IF NOT EXISTS monitor_brief (
  id TEXT PRIMARY KEY, kind TEXT, scope_type TEXT, scope_id TEXT,
  window_from TEXT, window_to TEXT, title TEXT,
  points_json TEXT, next_json TEXT, caveat TEXT,
  model TEXT, prompt_version TEXT, source TEXT, validation_json TEXT,
  digest TEXT, created_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_mbrief_scope ON monitor_brief(kind, scope_type, scope_id, window_from);

-- ---------------- 口径对照（老师 100 链 ↔ 平台 104 链；绝不写 identity）
CREATE TABLE IF NOT EXISTS monitor_crosswalk (
  source TEXT NOT NULL, source_id TEXT NOT NULL, target TEXT NOT NULL, target_id TEXT NOT NULL,
  score REAL DEFAULT 0, status TEXT, method TEXT, note TEXT, version TEXT,
  PRIMARY KEY (source, source_id, target, target_id)
);
CREATE INDEX IF NOT EXISTS ix_mcross_source ON monitor_crosswalk(source, source_id);

-- ---------------- 评测标签与评测结果（R4 标签只用于评，不进提示词）
CREATE TABLE IF NOT EXISTS monitor_eval_label (
  seed_ref TEXT NOT NULL, field TEXT NOT NULL, value TEXT,
  PRIMARY KEY (seed_ref, field)
);
CREATE TABLE IF NOT EXISTS monitor_eval (
  id TEXT PRIMARY KEY, prompt_version TEXT, model TEXT, kind TEXT,
  metrics_json TEXT, created_at TEXT
);

-- ---------------- API Key / 限流 / 审计
CREATE TABLE IF NOT EXISTS monitor_api_key (
  id TEXT PRIMARY KEY, name TEXT, key_hash TEXT UNIQUE, prefix TEXT, scopes TEXT,
  created_at TEXT, last_used_at TEXT, revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS monitor_api_usage (
  key_id TEXT NOT NULL, day TEXT NOT NULL, calls INTEGER DEFAULT 0, errors INTEGER DEFAULT 0,
  last_at TEXT, PRIMARY KEY (key_id, day)
);
CREATE TABLE IF NOT EXISTS monitor_api_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, key_id TEXT, at TEXT, path TEXT, query TEXT,
  status INTEGER, ms INTEGER
);

-- ---------------- 调度租约与日统计
CREATE TABLE IF NOT EXISTS monitor_lease (
  name TEXT PRIMARY KEY, owner TEXT, expires_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS monitor_daily (
  day TEXT PRIMARY KEY, searches INTEGER DEFAULT 0, fetches INTEGER DEFAULT 0,
  new_items INTEGER DEFAULT 0, total_items INTEGER DEFAULT 0, classified INTEGER DEFAULT 0,
  llm_calls INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0, est_cost REAL DEFAULT 0,
  status TEXT, stats_json TEXT
);
CREATE TABLE IF NOT EXISTS monitor_chain_daily (
  day TEXT NOT NULL, chain_no INTEGER NOT NULL, items INTEGER DEFAULT 0,
  high_impact INTEGER DEFAULT 0, PRIMARY KEY (day, chain_no)
);
CREATE TABLE IF NOT EXISTS monitor_meta (key TEXT PRIMARY KEY, value TEXT);
"""


def _columns(con: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in con.execute(f'PRAGMA table_info({table})')}


def add_column_if_missing(con: sqlite3.Connection, table: str, column: str, decl: str) -> None:
    if _columns(con, table) and column not in _columns(con, table):
        con.execute(f'ALTER TABLE {table} ADD COLUMN {column} {decl}')


def meta_get(con: sqlite3.Connection, key: str, default=None):
    import json
    r = con.execute('SELECT value FROM monitor_meta WHERE key=?', (key,)).fetchone()
    return json.loads(r['value']) if r and r['value'] is not None else default


def meta_set(con: sqlite3.Connection, key: str, value) -> None:
    import json
    con.execute('INSERT OR REPLACE INTO monitor_meta(key,value) VALUES(?,?)',
                (key, json.dumps(value, ensure_ascii=False)))


def _try_fts(con: sqlite3.Connection) -> str:
    for tokenizer in ('trigram', 'unicode61'):
        try:
            con.execute(f"CREATE VIRTUAL TABLE IF NOT EXISTS monitor_item_fts USING fts5(title, body, tokenize='{tokenizer}')")
            return tokenizer
        except sqlite3.OperationalError:
            continue
    return 'like'


def _triggers(con: sqlite3.Connection, mode: str) -> None:
    if mode == 'like':
        return
    con.executescript("""
CREATE TRIGGER IF NOT EXISTS monitor_item_ai AFTER INSERT ON monitor_item BEGIN
  INSERT INTO monitor_item_fts(rowid, title, body)
  VALUES (new.rowid, new.title, substr(coalesce(new.content, new.excerpt, ''), 1, 4000));
END;
CREATE TRIGGER IF NOT EXISTS monitor_item_ad AFTER DELETE ON monitor_item BEGIN
  DELETE FROM monitor_item_fts WHERE rowid = old.rowid;
END;
CREATE TRIGGER IF NOT EXISTS monitor_item_au AFTER UPDATE ON monitor_item BEGIN
  DELETE FROM monitor_item_fts WHERE rowid = old.rowid;
  INSERT INTO monitor_item_fts(rowid, title, body)
  VALUES (new.rowid, new.title, substr(coalesce(new.content, new.excerpt, ''), 1, 4000));
END;
""")


def ensure(con: sqlite3.Connection) -> str:
    """建表 + FTS；返回 FTS 模式（trigram|unicode61|like）。幂等。

    监测表已存在时只读返回，不再执行 DDL / 写 meta——否则多个进程
    （平台、采集器、MCP）同时 connect 会在 WAL 上抢写锁。
    """
    if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='monitor_item'").fetchone():
        return meta_get(con, 'monitor_fts', 'like') or 'like'
    con.executescript(DDL)
    add_column_if_missing(con, 'monitor_item', 'date_estimated', 'INTEGER DEFAULT 0')
    mode = _try_fts(con)
    _triggers(con, mode)
    meta_set(con, 'monitor_fts', mode)
    meta_set(con, 'monitor_schema_version', 1)
    con.commit()
    return mode


def rebuild_fts(con: sqlite3.Connection) -> int:
    mode = meta_get(con, 'monitor_fts', 'like')
    if mode == 'like':
        return 0
    con.execute('DELETE FROM monitor_item_fts')
    n = con.execute("""SELECT COUNT(*) c FROM monitor_item
                       WHERE canonical_url IS NULL OR canonical_url <> ''""").fetchone()['c']
    con.execute("""INSERT INTO monitor_item_fts(rowid,title,body)
                   SELECT rowid, title, substr(coalesce(content, excerpt, ''),1,4000)
                   FROM monitor_item""")
    con.commit()
    return n


def fts_mode(con: sqlite3.Connection) -> str:
    try:
        con.execute('SELECT 1 FROM monitor_item_fts LIMIT 1')
        return meta_get(con, 'monitor_fts', 'like') or 'like'
    except sqlite3.OperationalError:
        return 'like'
