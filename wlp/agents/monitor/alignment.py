"""alignment.py —— 路线图/项目与资讯对齐。

把 1,006 个项目与动态做匹配：哪些项目在资讯上有进展，哪些完全没有声音。
不是本体演化；它是“路线图 - 资讯”的对照层。
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from collections import Counter, defaultdict

GENERIC = {'项目', '建设', '产业', '平台', '系统', '技术', '产品', '制造', '研发', '中心', '基地', '浙江', '杭州', '宁波', '绍兴'}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _tokens(name: str) -> list[str]:
    parts = re.findall(r'[一-鿿]{2,8}|[A-Za-z][A-Za-z0-9._-]{3,}', str(name or ''))
    out = []
    for p in parts:
        if len(p) >= 4 and p not in GENERIC and p not in out:
            out.append(p)
    return out[:5]


def build(con, days=90) -> dict:
    since = (date.today() - timedelta(days=int(days))).isoformat()
    items = [dict(r) for r in con.execute('''SELECT i.id,i.title,i.excerpt,c.summary,c.impact,i.published_date
                                             FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                                             WHERE i.published_date>=?''', (since,))]
    texts = [(x, f"{x['title']} {x['summary'] or ''} {x['excerpt'] or ''}") for x in items]
    con.execute('DELETE FROM monitor_project_alignment')
    n = 0
    for p in con.execute('SELECT * FROM project ORDER BY id'):
        name = p['name'] or ''
        toks = _tokens(name)
        full = len(name) >= 6
        hits = []
        for x, text in texts:
            # 全名命中（C 速度）最稳；否则要求至少 2 个项目名词 token 命中
            if full and name in text:
                hits.append(x)
                continue
            score = 0
            for t in toks:
                if t in text:
                    score += 1
                    if score >= 2:
                        break
            if score >= 2:
                hits.append(x)
        hits.sort(key=lambda x: (-(x.get('impact') or 0), x.get('published_date') or ''))
        high = sum(1 for x in hits if (x.get('impact') or 0) >= 8)
        last = max((x.get('published_date') or '' for x in hits), default=None)
        status = 'active' if (high >= 1 or len(hits) >= 3) else ('quiet' if hits else 'no_news')
        con.execute('''INSERT OR REPLACE INTO monitor_project_alignment(project_id,chain,name,city,items,high_impact,
                         last_seen,status,updated_at,detail_json) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                    (p['id'], p['chain'], p['name'], p['city'], len(hits), high, last, status, _now(),
                     json.dumps([dict(id=x['id'], title=x['title'], date=x['published_date'], impact=x.get('impact')) for x in hits[:5]],
                                ensure_ascii=False)))
        n += 1
    con.commit()
    return dict(projects=n, summary=summary(con))


def summary(con) -> dict:
    rows = [dict(r) for r in con.execute('SELECT status,COUNT(*) n FROM monitor_project_alignment GROUP BY status')]
    by_chain = [dict(r) for r in con.execute('''SELECT chain,COUNT(*) total,
                                                 SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) active,
                                                 SUM(CASE WHEN status='no_news' THEN 1 ELSE 0 END) no_news
                                              FROM monitor_project_alignment GROUP BY chain ORDER BY active DESC LIMIT 20''')]
    total = con.execute('SELECT COUNT(*) c FROM monitor_project_alignment').fetchone()['c']
    return dict(total=total, rows=rows, by_chain=by_chain)


def list_all(con, status=None, chain=None, limit=200) -> list[dict]:
    w, args = [], []
    if status:
        w.append('status=?'); args.append(status)
    if chain:
        w.append('chain=?'); args.append(chain)
    where = 'WHERE ' + ' AND '.join(w) if w else ''
    rows = []
    for r in con.execute(f'SELECT * FROM monitor_project_alignment {where} ORDER BY items DESC, high_impact DESC LIMIT ?', args + [int(limit)]):
        d = dict(r)
        try:
            d['detail'] = json.loads(d.pop('detail_json') or '[]')
        except Exception:
            d['detail'] = []
        rows.append(d)
    return rows
