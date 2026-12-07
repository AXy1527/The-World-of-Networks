"""sources.py —— 数据底座：原始资料的只读连接、访问审计、平台接入原文（收件箱）

底座只放原始资料，不放任何加工后的判断（类型、锚点、情景都不在这里）。
  SourceConnector   一个原库：records() / get(id) / digest()，没有任何写方法
                      仓库样例：资讯库 jsonl / 事件簇库 json（config/event_store.yaml）
                      生产实时：Mongo crawler_articles / Neo4j EventCluster（config/event_store.live.yaml，live_sources.py）
  Base              全部原库 + 收件箱 + 访问审计。配置文件由 WLP_EVENT_STORE_CONFIG 选择，缺省 event_store.yaml
  收件箱 inbox      平台新接入事件的原文（平台就是这类事件的生产侧），供中枢准入与重放

中枢只存证据引用（源 + 记录号 + 摘录），原文始终留在底座。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone

from wlp.util import SOURCES_ROOT, load_yaml, sha16_bytes

INBOX = 'platform.inbox'


def _get(d: dict, path: str):
    for k in path.split('.'):
        d = (d or {}).get(k) if isinstance(d, dict) else None
    return d


class SourceConnector:
    """原库只读连接。records() 按文件摘要缓存解析结果；不提供任何写方法。"""

    def __init__(self, spec: dict, audit):
        self.key, self.label, self.kind, self.record = spec['key'], spec['label'], spec['kind'], spec['record']
        self.path = SOURCES_ROOT / spec['path'] if spec.get('path') else None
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
            return bool(os.getenv(str(self.spec.get('uri_env') or 'NEWS_GRAPH_NEO4J_URI'), '')
                        or os.getenv('GRAPHITI_NEWS_NEO4J_URI', '') or os.getenv('NEO4J_URI', ''))
        return bool(self.path and self.path.is_file())

    def _load(self) -> list:
        if self.is_live:                       # 生产实时库：60 秒内复用上次读取
            with self._lock:
                if self._cache[0] is not None and time.monotonic() - self._cache_at < 60:
                    return self._cache[1]
            from wlp.base.live_sources import load_live
            out = load_live(self.kind, self.spec)
            with self._lock:
                self._cache, self._cache_at = (f'live:{len(out)}', out), time.monotonic()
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
        self._cache, self._cache_at = (sig, out), time.monotonic()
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
            rs = self._load() if self.available() else []
            return sha16_bytes(','.join(str(r.get('id') or '') for r in rs).encode()) if rs else None
        return sha16_bytes(self.path.read_bytes()) if self.path and self.available() else None


class Base:
    """数据底座：原库连接、收件箱、访问审计"""

    def __init__(self, con, lock=None):
        self.con, self.lock = con, lock or threading.RLock()
        self.cfg = load_yaml(os.getenv('WLP_EVENT_STORE_CONFIG') or 'event_store.yaml')
        self.sources = {s['key']: SourceConnector(s, self.audit) for s in self.cfg['sources']}

    def audit(self, source: str, op: str, n: int):
        # 审计是尽力而为：监测采集高峰时不能因为写锁让事件库只读查询失败
        with self.lock:
            try:
                self.con.execute('INSERT INTO source_access(at, source, op, records) VALUES(?,?,?,?)', (datetime.now(timezone.utc).isoformat(timespec='seconds'), source, op, n))
                self.con.commit()
            except sqlite3.OperationalError:
                pass

    def get(self, key: str, rid: str) -> dict | None:
        if key == INBOX:
            return self.inbox_get(rid)
        src = self.sources.get(key)
        return src.get(rid) if src else None

    # ------------------------------------------------------------ 收件箱（平台接入的原文）
    def inbox_put(self, a: dict, at: str) -> dict:
        self.con.execute('INSERT OR REPLACE INTO inbox(id, doc, at) VALUES(?,?,?)', (a['id'], json.dumps(a, ensure_ascii=False), at))
        return self.inbox_record(a, at)

    @staticmethod
    def inbox_record(a: dict, at: str) -> dict:
        """收件箱原文 → 与原库记录同一结构"""
        rec = dict(id=a['id'], title=a['title'], content=a.get('content') or '', publish_time=a.get('publish_time') or at, url=a.get('url'), source=a.get('source'),
                   record='EventCluster' if a.get('cluster_id') else 'manual', raw=a if a.get('cluster_id') else None)
        if not rec['raw']:
            rec.update({k: a.get(k) for k in ('event_type', 'subject', 'object')})
        return rec

    def inbox_get(self, rid: str) -> dict | None:
        r = self.con.execute('SELECT doc, at FROM inbox WHERE id=?', (rid,)).fetchone()
        return self.inbox_record(json.loads(r['doc']), r['at']) if r else None

    def inbox_all(self) -> list:
        return [(json.loads(r['doc']), r['at']) for r in self.con.execute('SELECT doc, at FROM inbox ORDER BY at, id')]

    def stats(self, in_hub: set) -> list:
        out = []
        for key, src in self.sources.items():
            rs = src.records('stats')
            out.append(dict(key=key, label=src.label, kind=src.kind, record=src.record, path=str(src.spec.get('path') or f'live:{src.kind}'), note=src.note, available=src.available(),
                            digest=src.digest(), total=len(rs), in_ontology=sum(1 for r in rs if r['id'] in in_hub)))
        return out

    def audit_summary(self) -> list:
        return [dict(r) for r in self.con.execute('SELECT source, op, COUNT(*) n, SUM(records) recs, MAX(at) last FROM source_access GROUP BY source, op ORDER BY source, op')]
