"""sources.py —— 数据底座：原始资料的只读连接、访问审计、平台接入原文（收件箱）

底座只放原始资料，不放任何加工后的判断（类型、锚点、情景都不在这里）。
  SourceConnector   一个原库（资讯库 jsonl / 事件簇库 json）：records() / get(id) / digest()，没有任何写方法
  Base              全部原库 + 收件箱 + 访问审计。配置见 config/event_store.yaml#sources
  收件箱 inbox      平台新接入事件的原文（平台就是这类事件的生产侧），供中枢准入与重放

中枢只存证据引用（源 + 记录号 + 摘录），原文始终留在底座。
"""
from __future__ import annotations

import json
import threading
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
        self.path = SOURCES_ROOT / spec['path']
        self.spec, self.note, self._audit = spec, spec.get('note', ''), audit
        self._cache, self._lock = (None, None), threading.Lock()

    def available(self) -> bool:
        return self.path.is_file()

    def _load(self) -> list:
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
        return sha16_bytes(self.path.read_bytes()) if self.available() else None


class Base:
    """数据底座：原库连接、收件箱、访问审计"""

    def __init__(self, con, lock=None):
        self.con, self.lock = con, lock or threading.RLock()
        self.cfg = load_yaml('event_store.yaml')
        self.sources = {s['key']: SourceConnector(s, self.audit) for s in self.cfg['sources']}

    def audit(self, source: str, op: str, n: int):
        with self.lock:
            self.con.execute('INSERT INTO source_access(at, source, op, records) VALUES(?,?,?,?)', (datetime.now(timezone.utc).isoformat(timespec='seconds'), source, op, n))
            self.con.commit()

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
            out.append(dict(key=key, label=src.label, kind=src.kind, record=src.record, path=str(src.spec['path']), note=src.note, available=src.available(),
                            digest=src.digest(), total=len(rs), in_ontology=sum(1 for r in rs if r['id'] in in_hub)))
        return out

    def audit_summary(self) -> list:
        return [dict(r) for r in self.con.execute('SELECT source, op, COUNT(*) n, SUM(records) recs, MAX(at) last FROM source_access GROUP BY source, op ORDER BY source, op')]
