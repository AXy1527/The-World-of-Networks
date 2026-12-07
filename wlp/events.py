"""events.py —— 产业事件库：该留的留，该进的进（参照 OntoFlow / OntoQL）

产业事件本体是大本体世界里的一个子本体。事件库分两层，配置见 config/event_store.yaml：

  留在原库   历史事件留在生产侧（态势感知资讯库 / 事件簇库）。平台只读连接：不搬、不改、不复制，
             每次读取记一条审计（source_access）。查询时即时识别对象，结果只在内存里，不落库。
  进入本体   新近事件进入本体，成为 IndustryEvent 对象（onto_event + signal 文档），落到节点 / 企业 / 产品概念上，
             参与分析与推演。进入原因：recent（时间窗内）· ingest（平台新接入）· promoted（人工纳入）· pinned（有推演结论引用）
  跨源查询   query / object_view：同一个对象上，本体里的实时事件与原库里的历史事件一起返回，调用方式不变

sweep(as_of) 让事件按时间窗进出本体：过窗且未被纳入、未被结论引用的事件退出本体（原库记录不受影响）。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .sense import signal as SG
from .util import SOURCES_ROOT, digest, load_yaml, sha16_bytes

SRC_ROOT = SOURCES_ROOT
INBOX = 'platform.inbox'


def _get(d: dict, path: str):
    for k in path.split('.'):
        d = (d or {}).get(k) if isinstance(d, dict) else None
    return d


def _date(s) -> str:
    return str(s or '')[:10]


class SourceConnector:
    """原库只读连接。records() 按文件摘要缓存解析结果；不提供任何写方法。"""

    def __init__(self, spec: dict, audit):
        self.key, self.label, self.kind, self.record = spec['key'], spec['label'], spec['kind'], spec['record']
        self.path = SRC_ROOT / spec['path'] if spec.get('path') else None
        self.spec, self.note, self._audit = spec, spec.get('note', ''), audit
        self._cache, self._lock = (None, []), threading.RLock()
        self._cache_at = 0.0

    @property
    def is_live(self) -> bool:
        return self.kind in ('mongo_articles', 'neo4j_clusters')

    def available(self) -> bool:
        if self.kind == 'mongo_articles':
            return bool(os.getenv(str(self.spec.get('uri_env') or 'CRAWLER_MONGODB_URI'), '') or self.spec.get('uri'))
        if self.kind == 'neo4j_clusters':
            return bool(
                os.getenv(str(self.spec.get('uri_env') or 'NEWS_GRAPH_NEO4J_URI'), '')
                or os.getenv('GRAPHITI_NEWS_NEO4J_URI', '')
                or os.getenv('NEO4J_URI', '')
            )
        return bool(self.path and self.path.is_file())

    def _load(self) -> list:
        if self.is_live:
            with self._lock:
                if self._cache[0] is not None and time.monotonic() - self._cache_at < 60:
                    return self._cache[1]
            from .live_sources import load_live

            out = load_live(self.kind, self.spec)
            with self._lock:
                self._cache = (f'live:{len(out)}', out)
                self._cache_at = time.monotonic()
            return out
        if not self.path:
            return []
        b = self.path.read_bytes()
        sig = sha16_bytes(b)
        if self._cache[0] == sig:
            return self._cache[1]
        out = []
        if self.kind == 'jsonl':
            F, seen = self.spec['fields'], set()
            for line in b.decode('utf-8').splitlines():
                if not line.strip():
                    continue
                r = json.loads(line)
                rec = {k: _get(r, p) for k, p in F.items()}
                if rec['id'] and rec['id'] not in seen:
                    seen.add(rec['id'])
                    out.append(dict(rec, record='article', raw=None))
        elif self.kind == 'cluster_json':
            for c in json.loads(b.decode('utf-8')):
                ms = c.get('mentions') or []
                rep = next((m for m in ms if m.get('mention_id') == c.get('representative_mention_id')), ms[0] if ms else {})
                out.append(dict(id=c['cluster_id'], title=c.get('title') or rep.get('title') or '', content='\n'.join(m.get('content_excerpt') or '' for m in ms[:3]),
                                publish_time=rep.get('publish_time') or c.get('event_time_start'), url=rep.get('url'), source=rep.get('source'), record='EventCluster', raw=c))
        self._cache = (sig, out)
        self._cache_at = time.monotonic()
        return out

    def records(self, op: str = 'scan', n_hint: int | None = None) -> list:
        with self._lock:
            rs = self._load() if self.available() else []
        self._audit(self.key, op, n_hint if n_hint is not None else len(rs))
        return rs

    def get(self, rid: str) -> dict | None:
        with self._lock:
            rs = self._load() if self.available() else []
        r = next((x for x in rs if x['id'] == rid), None)
        self._audit(self.key, 'get', 1 if r else 0)
        return r

    def digest(self) -> str | None:
        if self.is_live:
            records = self._load() if self.available() else []
            return sha16_bytes(','.join(str(r.get('id') or '') for r in records).encode()) if records else None
        return sha16_bytes(self.path.read_bytes()) if self.path and self.available() else None


class EventLibrary:
    def __init__(self, platform):
        self.p = platform
        config_name = os.getenv('WLP_EVENT_STORE_CONFIG') or 'event_store.yaml'
        self.cfg = load_yaml(config_name)
        self.sources = {s['key']: SourceConnector(s, self._audit) for s in self.cfg['sources']}
        self._hist = {}          # 原库事件即时识别结果（内存，不落库）：(source, id, world) -> 摘要

    # ------------------------------------------------------------ 审计与时间窗
    def _audit(self, source: str, op: str, n: int):
        # 审计是尽力而为：监测采集高峰时不能因为写锁让事件库只读查询失败
        try:
            self.p.con.execute('INSERT INTO source_access(at, source, op, records) VALUES(?,?,?,?)', (datetime.now(timezone.utc).isoformat(timespec='seconds'), source, op, n))
            self.p.con.commit()
        except sqlite3.OperationalError:
            pass

    @property
    def as_of(self) -> str:
        raw = os.getenv('WLP_AS_OF') or self.cfg.get('as_of')
        if not raw or str(raw).strip().lower() == 'now':
            return datetime.now(timezone.utc).isoformat(timespec='seconds')
        return str(raw)

    def window_start(self, as_of: str | None = None) -> str:
        d = datetime.fromisoformat(as_of or self.as_of) - timedelta(days=int(self.cfg['hot_window_days']))
        return d.date().isoformat()

    def recent(self, rec: dict, as_of: str | None = None) -> bool:
        t = _date(rec.get('publish_time'))
        return bool(t) and self.window_start(as_of) <= t <= _date(as_of or self.as_of)

    # ------------------------------------------------------------ 进 / 出本体
    def members(self) -> dict:
        return {r['id']: dict(r) for r in self.p.con.execute('SELECT * FROM onto_event')}

    def pinned(self, eid: str) -> bool:
        return self.p.con.execute("SELECT 1 FROM outcome WHERE json_extract(doc,'$.signal_ref.id')=? LIMIT 1", (eid,)).fetchone() is not None

    def _enter(self, src_key: str, rec: dict, reason: str, at: str) -> dict:
        P = self.p
        if rec['record'] == 'EventCluster':
            s = SG.from_cluster(P.W, P.linker, rec['raw'], at)
        else:
            s = SG.from_article(P.W, P.linker, dict(rec, corpus=src_key), at)
        s['source']['store'] = src_key
        s['digest'] = digest(s)          # 来源库标记也是信号内容的一部分，重算摘要
        P._save('signal', s)
        P.con.execute('INSERT OR REPLACE INTO onto_event(id, source_key, record_id, reason, entered_at, reported_at) VALUES(?,?,?,?,?,?)',
                      (s['id'], src_key, rec['id'], reason, at, rec.get('publish_time')))
        return s

    def _exit(self, eid: str):
        c = self.p.con
        c.execute('DELETE FROM scenario WHERE signal_id=?', (eid,))
        c.execute('DELETE FROM signal WHERE id=?', (eid,))
        c.execute('DELETE FROM onto_event WHERE id=?', (eid,))

    def sweep(self, as_of: str | None = None, at: str | None = None, process: bool = True) -> dict:
        """按时间窗刷新本体事件：新近的进入，过窗的退出（被人工纳入、被结论引用、平台接入的不退出）。"""
        at = at or self.as_of
        P, entered, left, kept = self.p, [], [], 0
        with P.lock:
            mem = self.members()
            for key, src in self.sources.items():
                for rec in src.records('sweep'):
                    eid = 'SIG-' + rec['id']
                    if self.recent(rec, as_of):
                        if eid not in mem:
                            entered.append(self._enter(key, rec, 'recent', at)['id'])
                        else:
                            kept += 1
            for eid, m in mem.items():
                if m['reason'] != 'recent' or m['source_key'] == INBOX:
                    continue
                src = self.sources.get(m['source_key'])
                rec = src.get(m['record_id']) if src else None
                if (rec is None or not self.recent(rec, as_of)) and not self.pinned(eid):
                    self._exit(eid)
                    left.append(eid)
            P.con.commit()
            if process:
                for eid in entered:
                    P.process(eid, at)
        return dict(as_of=as_of or self.as_of, window_from=self.window_start(as_of), entered=len(entered), left=len(left), kept=kept, members=len(self.members()))

    def promote(self, src_key: str, rid: str, at: str | None = None) -> dict:
        """人工把一条原库事件纳入本体（例如要对它做推演）。原库记录不动。"""
        src = self.sources.get(src_key)
        rec = src.get(rid) if src else None
        if not rec:
            raise KeyError(f'{src_key}:{rid}')
        with self.p.lock:
            eid = 'SIG-' + rid
            if eid in self.members():
                self.p.con.execute("UPDATE onto_event SET reason='promoted' WHERE id=?", (eid,))
            else:
                self._enter(src_key, rec, 'promoted', at or datetime.now(timezone.utc).isoformat(timespec='seconds'))
            self.p.con.commit()
            self.p.process(eid, at)
        return dict(id=eid)

    def demote(self, eid: str) -> dict:
        with self.p.lock:
            m = self.members().get(eid)
            if not m:
                raise KeyError(eid)
            if self.pinned(eid):
                raise ValueError('已有推演结论引用这条事件，不能退出本体（结论要能追溯）')
            if m['source_key'] == INBOX:
                raise ValueError('平台接入的事件没有原库，不能退出本体')
            self._exit(eid)
            self.p.con.commit()
        return dict(id=eid, left=True)

    def ingest(self, a: dict, at: str | None = None) -> dict:
        """平台新接入（手工 / 推送）：平台就是它的生产侧，原文存 inbox，事件直接进入本体。"""
        at = at or datetime.now(timezone.utc).isoformat(timespec='seconds')
        rid = a['id']
        self.p.con.execute('INSERT OR REPLACE INTO inbox(id, doc, at) VALUES(?,?,?)', (rid, json.dumps(a, ensure_ascii=False), at))
        rec = dict(id=rid, title=a['title'], content=a.get('content') or '', publish_time=a.get('publish_time') or at, url=a.get('url'), source=a.get('source'),
                   record='EventCluster' if a.get('cluster_id') else 'manual', raw=a if a.get('cluster_id') else None)
        if not rec['raw']:
            rec.update({k: a.get(k) for k in ('event_type', 'subject', 'object')})
        with self.p.lock:
            s = self._enter(INBOX, rec, 'ingest', at)
            self.p.con.commit()
        return s

    # ------------------------------------------------------------ 跨源查询
    def _history(self, key: str, rec: dict) -> dict:
        """原库事件：即时归一类型与识别对象（不落库，不生成信号）"""
        k = (key, rec['id'], self.p.W.crosswalk_version)
        if k not in self._hist:
            title, text = rec['title'], rec.get('content') or ''
            raw = rec.get('raw') or {}
            b = SG.bind(self.p.W, self.p.linker, title, text, raw.get('subject'), raw.get('object'))
            self._hist[k] = dict(type=SG.normalize_type(raw.get('event_type'), title + '\n' + text, title), binding=b)
        return self._hist[k]

    def _row_source(self, key: str, rec: dict) -> dict:
        h = self._history(key, rec)
        b = h['binding']
        return dict(id='SRC:' + key + ':' + rec['id'], tier='source', store=key, store_label=self.sources[key].label, record_id=rec['id'], title=rec['title'],
                    type=h['type'], reported_at=rec.get('publish_time'), source=rec.get('source'), record=rec['record'], binding=b['status'],
                    nodes=[dict(code=n['code'], name=n['name'], level=n['level']) for n in b['platform_nodes']],
                    subject=next((e['name'] for e in b['enterprises'] if e['role'] == 'subject'), None), stop=None, outcome=None, reason=None)

    def query(self, tier: str = 'all', node: str | None = None, q: str | None = None, etype: str | None = None) -> list:
        """统一查询：tier = all / ontology / source；node = 平台节点编码（含上下级）"""
        rows = []
        if tier in ('all', 'ontology'):
            rows += self.p.ontology_rows()
        if tier in ('all', 'source'):
            mem = self.members()
            for key, src in self.sources.items():
                for rec in src.records('query'):
                    if 'SIG-' + rec['id'] not in mem:
                        rows.append(self._row_source(key, rec))
        if node:
            rows = [r for r in rows if any(self._near(node, n['code']) for n in r['nodes'])]
        if etype:
            rows = [r for r in rows if r['type'] == etype]
        if q:
            rows = [r for r in rows if q in (r['title'] or '') or q in (r['subject'] or '')]
        rows.sort(key=lambda r: (str(r['reported_at'] or ''), r['id']), reverse=True)
        return rows

    @staticmethod
    def _near(code: str, other: str) -> bool:
        """同一对象或上下级：查 L3 时带出 L4 / L5 上的事件；查 L4 时带出挂在其 L5 上的事件"""
        return other == code or other.startswith(code + '.') or (code.startswith(other + '.') and other.count('.') >= 3)

    def detail_source(self, key: str, rid: str) -> dict:
        src = self.sources.get(key)
        rec = src.get(rid) if src else None
        if not rec:
            raise KeyError(f'{key}:{rid}')
        h = self._history(key, rec)
        return dict(tier='source', store=key, store_label=src.label, record=dict({k: v for k, v in rec.items() if k != 'raw'}, content=(rec.get('content') or '')[:3000]),
                    type=h['type'], binding=h['binding'], recent=self.recent(rec),
                    note='留在原库：平台只读，即时识别的对象不落库；要推演请先纳入本体（原库记录不动）')

    def stats(self) -> dict:
        mem = self.members()
        reasons = {}
        for m in mem.values():
            reasons[m['reason']] = reasons.get(m['reason'], 0) + 1
        srcs = []
        for key, src in self.sources.items():
            rs = src.records('stats')
            srcs.append(dict(key=key, label=src.label, kind=src.kind, record=src.record,
                             path=str(src.spec.get('path') or f"live:{src.kind}"), note=src.note, available=src.available(),
                             digest=src.digest(), total=len(rs), in_ontology=sum(1 for r in rs if 'SIG-' + r['id'] in mem)))
        inbox = self.p.con.execute('SELECT COUNT(*) c FROM inbox').fetchone()['c']
        audit = [dict(r) for r in self.p.con.execute('SELECT source, op, COUNT(*) n, SUM(records) recs, MAX(at) last FROM source_access GROUP BY source, op ORDER BY source, op')]
        return dict(as_of=self.as_of, window_days=self.cfg['hot_window_days'], window_from=self.window_start(), ontology=len(mem), reasons=reasons,
                    pinned=sum(1 for e in mem if self.pinned(e)), sources=srcs, inbox=inbox, audit=audit)
