"""subscriptions.py —— 链/企业/主题订阅与高影响预警。"""
from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta, timezone


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def create(con, owner='researcher', scope_type='chain', scope_id=None, keyword='',
           min_impact=8, frequency='daily', channel='page') -> dict:
    sid = 'SUB-' + secrets.token_hex(6)
    con.execute('''INSERT INTO monitor_subscription(id,owner,scope_type,scope_id,keyword,min_impact,frequency,channel,active,created_at)
                   VALUES(?,?,?,?,?,?,?,?,1,?)''',
                (sid, owner[:80], scope_type, str(scope_id or ''), keyword[:120], int(min_impact), frequency, channel, _now()))
    con.commit()
    return dict(id=sid, owner=owner, scope_type=scope_type, scope_id=str(scope_id or ''), keyword=keyword,
                min_impact=int(min_impact), frequency=frequency, channel=channel, active=1)


def list_all(con, owner=None, limit=100) -> list[dict]:
    w, args = [], []
    if owner:
        w.append('owner=?'); args.append(owner)
    return [dict(r) for r in con.execute(
        f"SELECT * FROM monitor_subscription {'WHERE ' + ' AND '.join(w) if w else ''} ORDER BY created_at DESC LIMIT ?",
        args + [int(limit)])]


def remove(con, sid: str) -> bool:
    cur = con.execute('DELETE FROM monitor_subscription WHERE id=?', (sid,))
    con.commit()
    return cur.rowcount > 0


def mark_read(con, aid: str) -> bool:
    cur = con.execute('UPDATE monitor_alert SET read_at=? WHERE id=? AND read_at IS NULL', (_now(), aid))
    con.commit()
    return cur.rowcount > 0


def alerts(con, limit=50, unread=False) -> list[dict]:
    w = 'WHERE read_at IS NULL' if unread else ''
    return [dict(r) for r in con.execute(f'SELECT * FROM monitor_alert {w} ORDER BY created_at DESC LIMIT ?', (int(limit),))]


def check(con, now=None) -> dict:
    now = now or date.today().isoformat()
    made = 0
    for s in con.execute('SELECT * FROM monitor_subscription WHERE active=1'):
        since = (s['last_run_at'] or '')[:10] or (date.fromisoformat(now) - timedelta(days=3)).isoformat()
        w, args = ['i.published_date>=?', 'i.published_date<=?', 'COALESCE(c.impact,0)>=?'], [since, now, int(s['min_impact'] or 8)]
        if s['scope_type'] == 'chain' and s['scope_id']:
            w.append("EXISTS(SELECT 1 FROM monitor_link l WHERE l.item_id=i.id AND l.target_type='chain' AND l.target_id=?)")
            args.append(str(s['scope_id']))
        elif s['scope_type'] == 'board' and s['scope_id']:
            w.append("""EXISTS(SELECT 1 FROM monitor_link l JOIN roadmap_chain r ON CAST(l.target_id AS INTEGER)=r.no
                         WHERE l.item_id=i.id AND l.target_type='chain' AND r.board=?)""")
            args.append(s['scope_id'])
        elif s['scope_type'] == 'enterprise' and s['scope_id']:
            w.append("EXISTS(SELECT 1 FROM monitor_link l WHERE l.item_id=i.id AND l.target_type='enterprise' AND l.target_id=?)")
            args.append(str(s['scope_id']))
        if s['keyword']:
            w.append('(i.title LIKE ? OR i.summary LIKE ? OR i.excerpt LIKE ?)')
            args += [f"%{s['keyword']}%"] * 3
        rows = con.execute(f'''SELECT i.id,i.title,c.impact FROM monitor_item i
                               LEFT JOIN monitor_classification c ON c.item_id=i.id
                               WHERE {' AND '.join(w)} ORDER BY i.published_date DESC LIMIT 30''', args).fetchall()
        for r in rows:
            if con.execute('SELECT 1 FROM monitor_alert WHERE subscription_id=? AND item_id=?', (s['id'], r['id'])).fetchone():
                continue
            aid = 'ALERT-' + secrets.token_hex(6)
            con.execute('INSERT INTO monitor_alert(id,subscription_id,item_id,title,impact,created_at) VALUES(?,?,?,?,?,?)',
                        (aid, s['id'], r['id'], r['title'], r['impact'], _now()))
            made += 1
        con.execute('UPDATE monitor_subscription SET last_run_at=? WHERE id=?', (_now(), s['id']))
    con.commit()
    return dict(alerts=made, subscriptions=con.execute('SELECT COUNT(*) c FROM monitor_subscription WHERE active=1').fetchone()['c'])
