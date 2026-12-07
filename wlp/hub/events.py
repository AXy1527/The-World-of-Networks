"""events.py —— 本体中枢 · 产业事件：准入、退出、引用保护、跨源查询（参照 OntoFlow / OntoQL「该留的留，该进的进」）

三层分工：
  数据底座      原库只读连接、收件箱、访问审计（wlp/base/sources.py）
  产业事件智能体 扫描原库、识别对象、提出事件提案（wlp/agents/event_agent/）
  本体中枢      决定准入 / 退出：只有这里能把事件写进事实区（event + event_concern）

准入条件（config/event_store.yaml）：recent（时间窗内）· ingest（平台新接入）· promoted（人工纳入）；
被推演结果引用的事件（pinned）不随时间退出，结论要能追溯。
跨源查询：同一个对象上，中枢里的事件与原库里的历史事件一起返回（原库事件即时识别，不落库）。
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from wlp.base.sources import INBOX
from wlp.util import digest

EV = 'EV-'
EVENT_COLS = ('id', 'type', 'title', 'subject', 'object', 'participants', 'event_status', 'occurred_at', 'reported_at', 'admitted_at', 'admission', 'source_key',
              'record_id', 'record_kind', 'corpus', 'review_status', 'evidence', 'context', 'binding_status', 'is_digest', 'knowledge_status', 'digest')
JSON_COLS = ('participants', 'evidence')


def _date(s) -> str:
    return str(s or '')[:10]


def row_event(r) -> dict:
    d = dict(r)
    for k in JSON_COLS:
        d[k] = json.loads(d[k]) if d.get(k) else []
    d['is_digest'] = bool(d['is_digest'])
    return d


class EventHub:
    def __init__(self, platform):
        self.p = platform
        self.base = platform.base
        self.cfg = self.base.cfg
        self.sources = self.base.sources

    # ------------------------------------------------------------ 时间窗
    @property
    def as_of(self) -> str:
        """当前时点：WLP_AS_OF 环境变量优先；配置为 now（生产实时库）时取当前时间"""
        import os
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

    # ------------------------------------------------------------ 中枢里的事件（事实区）
    def members(self) -> dict:
        """已准入事件：id → {source_key, record_id, reason, entered_at, reported_at}（旧字段名保持，供调用方与前端）"""
        return {r['id']: dict(id=r['id'], source_key=r['source_key'], record_id=r['record_id'], reason=r['admission'], entered_at=r['admitted_at'], reported_at=r['reported_at'])
                for r in self.p.con.execute('SELECT id, source_key, record_id, admission, admitted_at, reported_at FROM event')}

    def get(self, eid: str) -> dict | None:
        r = self.p.con.execute('SELECT * FROM event WHERE id=?', (eid,)).fetchone()
        return row_event(r) if r else None

    def all(self) -> list:
        return [row_event(r) for r in self.p.con.execute('SELECT * FROM event ORDER BY admitted_at, id')]

    def concerns(self, eid: str) -> list:
        return [dict(r) for r in self.p.con.execute('SELECT * FROM event_concern WHERE event_id=? ORDER BY ord', (eid,))]

    def pinned(self, eid: str) -> bool:
        """被推演结果引用（结论要能追溯，不随时间退出）"""
        return self.p.con.execute("SELECT 1 FROM sim_run WHERE json_extract(doc,'$.signal_ref.id')=? LIMIT 1", (eid,)).fetchone() is not None

    # ------------------------------------------------------------ 准入 / 退出（只有这里写事实区的事件）
    def admit(self, proposal: dict, admission: str) -> dict:
        """接受产业事件智能体的提案：写入 event + event_concern；识别过程写入智能体记忆 ag_perception。返回事件对象"""
        ev, concerns, perception = proposal['event'], proposal['concerns'], proposal['perception']
        row = dict(ev, admission=admission)
        row['digest'] = digest({k: row[k] for k in EVENT_COLS if k != 'digest'} | dict(concerns=concerns))
        con = self.p.con
        con.execute(f'INSERT OR REPLACE INTO event({",".join(EVENT_COLS)}) VALUES({",".join("?" * len(EVENT_COLS))})',
                    tuple(json.dumps(row[k], ensure_ascii=False) if k in JSON_COLS else row[k] for k in EVENT_COLS))
        con.execute('DELETE FROM event_concern WHERE event_id=?', (ev['id'],))
        con.executemany('INSERT INTO event_concern(event_id, ord, target, target_type, name, level, role, via) VALUES(?,?,?,?,?,?,?,?)',
                        [(ev['id'], c['ord'], c['target'], c['target_type'], c['name'], c['level'], c['role'], c['via']) for c in concerns])
        con.execute('INSERT OR REPLACE INTO ag_perception(event_id, doc, at) VALUES(?,?,?)', (ev['id'], json.dumps(perception, ensure_ascii=False), ev['admitted_at']))
        return row

    def set_admission(self, eid: str, admission: str):
        self.p.con.execute('UPDATE event SET admission=? WHERE id=?', (admission, eid))

    def _exit(self, eid: str):
        c = self.p.con
        c.execute('DELETE FROM scenario WHERE event_id=?', (eid,))
        c.execute('DELETE FROM event_concern WHERE event_id=?', (eid,))
        c.execute('DELETE FROM ag_perception WHERE event_id=?', (eid,))
        c.execute('DELETE FROM event WHERE id=?', (eid,))

    def sweep(self, as_of: str | None = None, at: str | None = None, process: bool = True) -> dict:
        """按时间窗刷新：新近的由事件智能体提案、中枢准入；过窗的退出（被纳入、被引用、平台接入的不退出）"""
        at = at or self.as_of
        P, agent, entered, left, kept = self.p, self.p.event_agent, [], [], 0
        with P.lock:
            mem = self.members()
            for key, src in self.sources.items():
                for rec in src.records('sweep'):
                    eid = EV + rec['id']
                    if self.recent(rec, as_of):
                        if eid not in mem:
                            entered.append(self.admit(agent.propose(key, rec, at), 'recent')['id'])
                        else:
                            kept += 1
            for eid, m in mem.items():
                if m['reason'] != 'recent' or m['source_key'] == INBOX:
                    continue
                rec = self.base.get(m['source_key'], m['record_id'])
                if (rec is None or not self.recent(rec, as_of)) and not self.pinned(eid):
                    self._exit(eid)
                    left.append(eid)
            P.con.commit()
            if process:
                for eid in entered:
                    P.process(eid, at)
        return dict(as_of=as_of or self.as_of, window_from=self.window_start(as_of), entered=len(entered), left=len(left), kept=kept, members=len(self.members()))

    def promote(self, src_key: str, rid: str, at: str | None = None) -> dict:
        """人工把一条原库事件纳入中枢（例如要对它做推演）。原库记录不动。"""
        rec = self.base.get(src_key, rid)
        if not rec:
            raise KeyError(f'{src_key}:{rid}')
        eid = EV + rid
        with self.p.lock:
            if eid in self.members():
                self.set_admission(eid, 'promoted')
            else:
                self.admit(self.p.event_agent.propose(src_key, rec, at or datetime.now(timezone.utc).isoformat(timespec='seconds')), 'promoted')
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
        """平台新接入（手工 / 推送）：原文存底座收件箱，事件智能体提案，中枢准入（ingest）"""
        at = at or datetime.now(timezone.utc).isoformat(timespec='seconds')
        with self.p.lock:
            rec = self.base.inbox_put(a, at)
            row = self.admit(self.p.event_agent.propose(INBOX, rec, at), 'ingest')
            self.p.con.commit()
        return self.p.signal(row['id'])

    # ------------------------------------------------------------ 跨源查询
    def query(self, tier: str = 'all', node: str | None = None, q: str | None = None, etype: str | None = None) -> list:
        """统一查询：tier = all / ontology / source；node = 平台节点编码（含上下级）"""
        rows = []
        if tier in ('all', 'ontology'):
            rows += self.p.ontology_rows()
        if tier in ('all', 'source'):
            mem = self.members()
            for key, src in self.sources.items():
                for rec in src.records('query'):
                    if EV + rec['id'] not in mem:
                        rows.append(self.p.event_agent.history_row(key, rec))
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
        h = self.p.event_agent.history(key, rec)
        return dict(tier='source', store=key, store_label=src.label, record=dict({k: v for k, v in rec.items() if k != 'raw'}, content=(rec.get('content') or '')[:3000]),
                    type=h['type'], binding=h['binding'], recent=self.recent(rec),
                    note='留在原库：平台只读，即时识别的对象不落库；要推演请先纳入本体（原库记录不动）')

    def stats(self) -> dict:
        mem = self.members()
        reasons = {}
        for m in mem.values():
            reasons[m['reason']] = reasons.get(m['reason'], 0) + 1
        inbox = self.p.con.execute('SELECT COUNT(*) c FROM inbox').fetchone()['c']
        return dict(as_of=self.as_of, window_days=self.cfg['hot_window_days'], window_from=self.window_start(), ontology=len(mem), reasons=reasons,
                    pinned=sum(1 for e in mem if self.pinned(e)), sources=self.base.stats({m['record_id'] for m in mem.values()}), inbox=inbox, audit=self.base.audit_summary())
