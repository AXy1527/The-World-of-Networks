"""stats.py —— 每日与按链统计重算（幂等）。"""
from __future__ import annotations

import json
from datetime import date, timedelta

from . import config


def _days(con, since: str | None, until: str | None) -> list[str]:
    today = date.today().isoformat()
    if since and until:
        try:
            a, b = date.fromisoformat(since), date.fromisoformat(until)
            days = [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]
            if today not in days:
                days.append(today)
            return days
        except ValueError:
            pass
    rows = con.execute("SELECT DISTINCT published_date FROM monitor_item WHERE published_date IS NOT NULL ORDER BY published_date DESC LIMIT 60").fetchall()
    days = [r['published_date'] for r in rows if r['published_date']]
    if today not in days:
        days.insert(0, today)
    return days


def refresh_daily(con, since: str | None = None, until: str | None = None) -> dict:
    days = _days(con, since, until)
    cfg = config()
    search_cost = float((cfg.get('budget') or {}).get('search_cost_per_call') or 0.005)
    fetch_cost = float((cfg.get('budget') or {}).get('fetch_cost_per_call') or 0.005)
    for day in days:
        total = con.execute('SELECT COUNT(*) c FROM monitor_item WHERE published_date=?', (day,)).fetchone()['c']
        new = con.execute("SELECT COUNT(*) c FROM monitor_item WHERE origin='web' AND substr(created_at,1,10)=?", (day,)).fetchone()['c']
        classified = con.execute("SELECT COUNT(*) c FROM monitor_classification WHERE method='llm' AND substr(created_at,1,10)=?", (day,)).fetchone()['c']
        searches = con.execute("""SELECT COUNT(*) c FROM monitor_query q JOIN monitor_run r ON r.id=q.run_id
                                  WHERE substr(r.started_at,1,10)=?""", (day,)).fetchone()['c']
        fetches, llm_calls, tokens = 0, 0, 0
        for r in con.execute("SELECT stats_json FROM monitor_run WHERE substr(started_at,1,10)=?", (day,)):
            try:
                fetches += int((json.loads(r['stats_json'] or '{}').get('fetches') or 0))
            except Exception:
                pass
        try:
            for r in con.execute("SELECT usage FROM llm_call WHERE substr(at,1,10)=?", (day,)):
                try:
                    u = json.loads(r['usage'] or '{}')
                    llm_calls += 1
                    tokens += int(u.get('prompt_tokens') or 0) + int(u.get('completion_tokens') or 0) + int(u.get('total_tokens') or 0)
                except Exception:
                    pass
        except Exception:
            pass
        est = round(searches * search_cost + fetches * fetch_cost, 4)
        con.execute("""INSERT INTO monitor_daily(day,searches,fetches,new_items,total_items,classified,
                         llm_calls,tokens,est_cost,status,stats_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(day) DO UPDATE SET searches=excluded.searches, fetches=excluded.fetches,
                         new_items=excluded.new_items, total_items=excluded.total_items, classified=excluded.classified,
                         llm_calls=excluded.llm_calls, tokens=excluded.tokens, est_cost=excluded.est_cost,
                         status=excluded.status, stats_json=excluded.stats_json""",
                    (day, searches, fetches, new, total, classified, llm_calls, tokens, est, 'ok', '{}'))
        con.execute('DELETE FROM monitor_chain_daily WHERE day=?', (day,))
        con.execute("""INSERT INTO monitor_chain_daily(day,chain_no,items,high_impact)
                       SELECT i.published_date, CAST(l.target_id AS INTEGER), COUNT(DISTINCT l.item_id),
                              COALESCE(SUM(CASE WHEN c.impact >= 8 THEN 1 ELSE 0 END), 0)
                       FROM monitor_item i
                       JOIN monitor_link l ON l.item_id=i.id AND l.target_type='chain'
                       LEFT JOIN monitor_classification c ON c.item_id=i.id
                       WHERE i.published_date=? AND l.target_id NOT GLOB '*[^0-9]*'
                       GROUP BY l.target_id""", (day,))
    con.commit()
    return dict(days=len(days))


def overview(con, days: int = 30) -> dict:
    cutoff = (date.today() - timedelta(days=days)).isoformat()
    total = con.execute('SELECT COUNT(*) c FROM monitor_item').fetchone()['c']
    live = con.execute("SELECT COUNT(*) c FROM monitor_item WHERE origin='web'").fetchone()['c']
    seed = con.execute("SELECT COUNT(*) c FROM monitor_item WHERE origin='seed'").fetchone()['c']
    window = con.execute('SELECT COUNT(*) c FROM monitor_item WHERE published_date>=?', (cutoff,)).fetchone()['c']
    high = con.execute("""SELECT COUNT(*) c FROM monitor_item i JOIN monitor_classification c ON c.item_id=i.id
                          WHERE i.published_date>=? AND c.impact>=8""", (cutoff,)).fetchone()['c']
    pending = con.execute("""SELECT COUNT(*) c FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                             WHERE c.item_id IS NULL""").fetchone()['c']
    chains = con.execute("SELECT COUNT(*) c FROM roadmap_chain").fetchone()['c']
    covered = con.execute("""SELECT COUNT(DISTINCT l.target_id) c FROM monitor_link l
                             JOIN monitor_item i ON i.id=l.item_id
                             WHERE l.target_type='chain' AND i.published_date>=?""", (cutoff,)).fetchone()['c']
    nodes = con.execute("SELECT COUNT(*) c FROM chain_node").fetchone()['c']
    covered_nodes = con.execute("""SELECT COUNT(DISTINCT l.target_id) c FROM monitor_link l
                                   JOIN monitor_item i ON i.id=l.item_id
                                   WHERE l.target_type='chain_node' AND i.published_date>=?""", (cutoff,)).fetchone()['c']
    ents = con.execute("SELECT COUNT(*) c FROM enterprise").fetchone()['c']
    covered_ents = con.execute("""SELECT COUNT(DISTINCT l.target_id) c FROM monitor_link l
                                  JOIN monitor_item i ON i.id=l.item_id
                                  WHERE l.target_type='enterprise' AND i.published_date>=?""", (cutoff,)).fetchone()['c']
    by_board = [dict(r) for r in con.execute("""SELECT r.board, COUNT(DISTINCT i.id) items
                                                FROM monitor_item i JOIN monitor_link l ON l.item_id=i.id AND l.target_type='chain'
                                                JOIN roadmap_chain r ON CAST(l.target_id AS INTEGER)=r.no
                                                WHERE i.published_date>=? GROUP BY r.board ORDER BY items DESC""", (cutoff,))]
    trend = [dict(r) for r in con.execute("""SELECT published_date day, COUNT(*) items,
                                              SUM(CASE WHEN c.impact>=8 THEN 1 ELSE 0 END) high
                                              FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                                              WHERE published_date>=? GROUP BY published_date ORDER BY published_date""", (cutoff,))]
    recent = con.execute("""SELECT COUNT(*) c FROM monitor_item WHERE origin='web' AND substr(created_at,1,10)=?""", (date.today().isoformat(),)).fetchone()['c']
    last_run = con.execute("SELECT * FROM monitor_run ORDER BY started_at DESC LIMIT 1").fetchone()
    return dict(total=total, live=live, seed=seed, window=window, high_impact=high, pending=pending,
                recent=recent, chains=chains, covered_chains=covered, nodes=nodes, covered_nodes=covered_nodes,
                enterprises=ents, covered_enterprises=covered_ents, by_board=by_board, trend=trend,
                last_run=dict(last_run) if last_run else None)
