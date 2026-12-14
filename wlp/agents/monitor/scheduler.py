"""scheduler.py —— 监测任务触发、租约与每日循环（先实现手动/异步触发，loop 供容器使用）。"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone

from . import config

_BUSY = threading.Lock()
CST = timezone(timedelta(hours=8))   # 北京时间；中国无夏令时，固定 +8，避免 slim 镜像缺 tzdata


def _minutes(hhmm: str) -> int:
    h, m = str(hhmm or '00:00').split(':')[:2]
    return int(h) * 60 + int(m)


def _last_slot(now, at: str):
    h, m = [int(x) for x in str(at).split(':')[:2]]
    slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if now < slot:
        slot -= timedelta(days=1)
    return slot


def _now():
    return datetime.now(timezone.utc)


def acquire(con, name: str, owner: str, ttl_s: int = 7200) -> bool:
    from datetime import timedelta
    now = _now()
    exp = (now + timedelta(seconds=ttl_s)).isoformat(timespec='seconds')
    cur = con.execute("""INSERT INTO monitor_lease(name,owner,expires_at,updated_at) VALUES(?,?,?,?)
                         ON CONFLICT(name) DO UPDATE SET owner=excluded.owner, expires_at=excluded.expires_at,
                           updated_at=excluded.updated_at
                         WHERE monitor_lease.expires_at < ? OR monitor_lease.owner = ?""",
                      (name, owner, exp, now.isoformat(timespec='seconds'),
                       now.isoformat(timespec='seconds'), owner))
    con.commit()
    return cur.rowcount > 0


def release(con, name: str, owner: str) -> None:
    con.execute('DELETE FROM monitor_lease WHERE name=? AND owner=?', (name, owner))
    con.commit()


def trigger(mode: str = 'daily', budget: int | None = None, kind: str = 'collect',
            trigger_name: str = 'manual') -> dict:
    if not _BUSY.acquire(blocking=False):
        return dict(started=False, reason='busy')
    from wlp.hub.store import connect
    con = connect()
    owner = f'api-{threading.get_ident()}'
    if not acquire(con, 'monitor', owner, int((config().get('schedule') or {}).get('lease_ttl_seconds') or 7200)):
        con.close(); _BUSY.release()
        return dict(started=False, reason='lease_held')
    def work():
        try:
            from wlp.agents.llm import Client
            llm = Client(con)
            if kind == 'collect':
                from . import collect, semantic, assets, subscriptions, coverage, evidence, evolution, hypothesis, ontology_evolution, ontology_agent, alignment
                collect.run(mode=mode, budget=budget, trigger=trigger_name, llm=llm)
                semantic.build(con)
                assets.build(con)
                coverage.build(con)
                evidence.build(con)
                evolution.build(con)
                ontology_evolution.build(con)
                try:
                    ontology_agent.run(con, llm)
                except Exception:
                    import traceback
                    traceback.print_exc()
                alignment.build(con)
                hypothesis.check(con, llm)
                subscriptions.check(con)
            elif kind == 'synth':
                from . import synth
                synth.run_all(con, llm)
            elif kind == 'brief':
                from . import synth
                synth.daily_briefs(con, llm)
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            try:
                release(con, 'monitor', owner)
            finally:
                con.close()
                _BUSY.release()
    threading.Thread(target=work, daemon=True, name=f'monitor-{kind}').start()
    return dict(started=True, kind=kind, mode=mode)


def loop():   # pragma: no cover —— 由 compose 的 world-monitor 调用
    from . import collect, synth
    from wlp.agents.llm import Client
    from wlp.hub.store import connect
    sched = config().get('schedule') or {}
    last_collect = last_brief = last_week = last_classify = 0.0
    owner = 'monitor-loop'
    first = True
    while True:
        now = datetime.now(CST)
        con = None
        try:
            con = connect()
            if first:
                # 重启后按已有运行记录续上，避免同一目标重复触发
                r = con.execute("SELECT started_at FROM monitor_run WHERE kind='daily' AND status IN ('done','partial') ORDER BY started_at DESC LIMIT 1").fetchone()
                if r:
                    try: last_collect = datetime.fromisoformat(r['started_at'].replace('Z', '+00:00')).timestamp()
                    except Exception: pass
                r = con.execute("SELECT created_at FROM monitor_brief WHERE source='platform' AND kind='daily' ORDER BY created_at DESC LIMIT 1").fetchone()
                if r:
                    try: last_brief = datetime.fromisoformat(r['created_at'].replace('Z', '+00:00')).timestamp()
                    except Exception: pass
                r = con.execute("SELECT created_at FROM monitor_causal WHERE source='platform' ORDER BY created_at DESC LIMIT 1").fetchone()
                if r:
                    try: last_week = datetime.fromisoformat(r['created_at'].replace('Z', '+00:00')).timestamp()
                    except Exception: pass
                first = False
            if not acquire(con, 'monitor', owner, int(sched.get('lease_ttl_seconds') or 7200)):
                time.sleep(120)
                continue
            llm = Client(con)
            if last_collect < _last_slot(now, str(sched.get('collect_at') or '06:10')).timestamp():
                collect.run(mode='daily', trigger='schedule', llm=llm)
                from . import semantic, assets, subscriptions, coverage, evidence, evolution, hypothesis, ontology_evolution, alignment
                semantic.build(con)
                assets.build(con)
                coverage.build(con)
                evidence.build(con)
                evolution.build(con)
                ontology_evolution.build(con)
                alignment.build(con)
                hypothesis.check(con, llm)
                subscriptions.check(con)
                last_collect = time.time()
            if last_brief < _last_slot(now, str(sched.get('daily_brief_at') or '07:30')).timestamp():
                synth.daily_briefs(con, llm)
                from . import hypothesis
                hypothesis.build(con, llm)
                hypothesis.check(con, llm)
                last_brief = time.time()
            if now.weekday() == int(sched.get('weekly_day') or 1) and now.hour * 60 + now.minute >= _minutes(str(sched.get('weekly_synthesis_at') or '08:10')) and last_week < now.replace(hour=8, minute=10, second=0, microsecond=0).timestamp():
                synth.run_all(con, llm, weekly=True)
                last_week = time.time()
            # 每小时补一批未分类条目；重启/手工采集留下的积压会自动消化
            if time.time() - last_classify > 3600:
                from .enrich import classify_pending
                classify_pending(con, llm, limit=100)
                last_classify = time.time()
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            if con is not None:
                try:
                    release(con, 'monitor', owner)
                except Exception:
                    pass
                con.close()
        time.sleep(300)
