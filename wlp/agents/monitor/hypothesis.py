"""hypothesis.py —— 因果假设账本：把因果链变成带预测、可验证、可推翻的假设。"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone

from wlp.util import digest

SYS_BUILD = '''你是产业假设检验员。根据给定因果链，提出 2-3 个未来 7-120 天内可观察、可核查的预测。
只输出 JSON：
{"predictions":[{"signal":"可观察信号","keywords":["用于检索的关键词"],"within_days":30}],
 "counter_evidence":["什么情况会推翻这个假设"],
 "confidence":0.6}
要求：预测必须具体到“能被新闻/公告验证”，不要写成空泛判断；关键词 1-8 个。'''
SYS_CHECK = '''你是产业假设验证员。根据假设和给定动态，判断这些动态对假设是支持、反驳还是无关。
只输出 JSON：{"verdict":"support|refute|neutral","supporting":["D1"],"refuting":[],"note":"简短理由"}
只能引用给定编号；没有证据就 neutral。'''


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _llm(llm, con):
    if llm is not None and hasattr(llm, 'cfg'):
        from .gateway import Gateway
        if not isinstance(llm, Gateway):
            return Gateway(con, llm)
    return llm


def build(con, llm=None, max_items=10) -> dict:
    llm = _llm(llm, con)
    made = 0
    # 种子因果链（老师报告，r4_seed）与每日合成的因果链（platform）都要能进账本：
    # 演示库不跑每日采集，只留种子；只认 platform 会让「假设账本」在全新克隆里恒为空
    rows = con.execute('''SELECT * FROM monitor_causal WHERE source IN ('platform', 'r4_seed')
                          AND id NOT IN (SELECT source_causal_id FROM monitor_hypothesis WHERE source_causal_id IS NOT NULL)
                          ORDER BY created_at DESC LIMIT ?''', (int(max_items),)).fetchall()
    for r in rows:
        steps = json.loads(r['steps_json'] or '[]')
        preds, counter, conf = [], [], float(r['confidence'] or 0.5)
        if llm and getattr(llm, 'available', False):
            try:
                facts = '\n'.join(f"- {s.get('role')}：{s.get('text')}" for s in steps)
                res = llm.chat('monitor_hypothesis_build.v1', [
                    dict(role='system', content=SYS_BUILD),
                    dict(role='user', content=f"标题：{r['title']}\n论点：{r['thesis']}\n步骤：\n{facts}")],
                    tier='deep', json_mode=True, max_tokens=1200)
                d = res.get('data') if isinstance(res.get('data'), dict) else {}
                for p in (d.get('predictions') or [])[:3]:
                    kws = [str(x)[:30] for x in (p.get('keywords') or []) if str(x).strip()][:8]
                    if kws:
                        preds.append(dict(signal=str(p.get('signal') or '')[:160], keywords=kws,
                                          within_days=max(7, min(120, int(p.get('within_days') or 30)))))
                counter = [str(x)[:160] for x in (d.get('counter_evidence') or [])][:4]
                conf = max(0.05, min(0.95, float(d.get('confidence') or conf)))
            except Exception:
                pass
        if not preds:
            terms = [x.strip() for x in re.split(r'[、，,\s]+', r['title'] or '') if len(x.strip()) >= 2][:5]
            preds = [dict(signal='继续出现与假设相关的高影响动态', keywords=terms or ['AI'], within_days=30)]
        hid = 'HYP-' + datetime.now().strftime('%Y%m%d%H%M%S') + '-' + digest({'c': r['id']})[:4]
        doc = dict(id=hid, title=r['title'], thesis=r['thesis'], steps=steps, predictions=preds,
                   counter_evidence=counter, status='active', confidence=round(conf, 3),
                   source_causal_id=r['id'])
        con.execute('''INSERT OR REPLACE INTO monitor_hypothesis(id,title,thesis,steps_json,predictions_json,counter_json,
                         status,confidence,source_causal_id,created_at,updated_at,last_check_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (hid, doc['title'], doc['thesis'], json.dumps(steps, ensure_ascii=False),
                     json.dumps(preds, ensure_ascii=False), json.dumps(counter, ensure_ascii=False),
                     'active', doc['confidence'], r['id'], _now(), _now(), None))
        made += 1
    con.commit()
    return dict(hypotheses=made, candidates=len(rows))


def _items(con, preds, since, limit=20):
    kws = []
    for p in preds:
        kws += p.get('keywords') or []
    kws = [k for k in dict.fromkeys(kws) if len(k) >= 2][:8]
    if not kws:
        return []
    w = ' OR '.join(['(i.title LIKE ? OR COALESCE(c.summary,"") LIKE ? OR COALESCE(i.excerpt,"") LIKE ?)'] * len(kws))
    args = []
    for k in kws:
        args += [f'%{k}%'] * 3
    rows = con.execute(f'''SELECT i.id,i.title,i.published_date,c.impact,c.category,c.summary
                           FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                           WHERE i.published_date>=? AND ({w})
                           ORDER BY COALESCE(c.impact,0) DESC, i.published_date DESC LIMIT ?''',
                       [since] + args + [int(limit)]).fetchall()
    return [dict(r) for r in rows]


def check(con, llm=None, hid: str | None = None, days=7) -> dict:
    llm = _llm(llm, con)
    w = "status='active'" + (" AND id=?" if hid else "")
    args = [hid] if hid else []
    rows = [dict(r) for r in con.execute(f'SELECT * FROM monitor_hypothesis WHERE {w} ORDER BY updated_at LIMIT 20', args)]
    checked = 0
    for h in rows:
        preds = json.loads(h['predictions_json'] or '[]')
        since = h['last_check_at'][:10] if h['last_check_at'] else (date.today() - timedelta(days=int(days))).isoformat()
        items = _items(con, preds, since)
        mapping = {f'D{i}': x['id'] for i, x in enumerate(items, 1)}
        facts = '\n'.join(f"[D{i}] {x['published_date']}｜影响力{x['impact']}｜{x['title']}｜{(x['summary'] or '')[:260]}" for i, x in enumerate(items, 1))
        verdict, supporting, refuting, note = 'neutral', [], [], ''
        if items and llm and getattr(llm, 'available', False):
            try:
                res = llm.chat('monitor_hypothesis_check.v1', [
                    dict(role='system', content=SYS_CHECK),
                    dict(role='user', content=f"假设：{h['thesis']}\n预测：{json.dumps(preds, ensure_ascii=False)}\n动态：\n{facts}")],
                    tier='deep', json_mode=True, max_tokens=1000)
                d = res.get('data') if isinstance(res.get('data'), dict) else {}
                verdict = str(d.get('verdict') or 'neutral')
                supporting = [mapping[x] for x in (d.get('supporting') or []) if x in mapping]
                refuting = [mapping[x] for x in (d.get('refuting') or []) if x in mapping]
                note = str(d.get('note') or '')[:300]
            except Exception:
                pass
        before = float(h['confidence'] or 0.5)
        delta = {'support': 0.08, 'refute': -0.18, 'neutral': -0.01}.get(verdict, -0.01)
        after = round(max(0.05, min(0.95, before + delta)), 3)
        status = 'confirmed' if after >= 0.8 else ('refuted' if after <= 0.2 else 'active')
        cid = 'HCK-' + datetime.now().strftime('%Y%m%d%H%M%S') + '-' + digest({'h': h['id'], 'at': since})[:4]
        con.execute('''INSERT OR REPLACE INTO monitor_hypothesis_check(id,hypothesis_id,checked_at,verdict,supporting_json,
                         refuting_json,note,confidence_before,confidence_after)
                       VALUES(?,?,?,?,?,?,?,?,?)''',
                    (cid, h['id'], _now(), verdict, json.dumps(supporting, ensure_ascii=False),
                     json.dumps(refuting, ensure_ascii=False), note, before, after))
        con.execute('UPDATE monitor_hypothesis SET status=?, confidence=?, last_check_at=?, updated_at=? WHERE id=?',
                    (status, after, _now(), _now(), h['id']))
        checked += 1
    con.commit()
    return dict(checked=checked, items=sum(1 for _ in rows))


def list_all(con, limit=50) -> list[dict]:
    out = []
    for r in con.execute('SELECT * FROM monitor_hypothesis ORDER BY updated_at DESC LIMIT ?', (int(limit),)):
        d = dict(r)
        for k in ('steps_json', 'predictions_json', 'counter_json'):
            try:
                d[k.replace('_json', '')] = json.loads(d.pop(k) or '[]')
            except Exception:
                d[k.replace('_json', '')] = []
        out.append(d)
    rank = {'active': 0, 'confirmed': 1, 'refuted': 2}
    out.sort(key=lambda x: rank.get(x['status'], 3))
    return out


def detail(con, hid: str) -> dict:
    r = con.execute('SELECT * FROM monitor_hypothesis WHERE id=?', (hid,)).fetchone()
    if not r:
        raise KeyError(hid)
    d = dict(r)
    for k in ('steps_json', 'predictions_json', 'counter_json'):
        try:
            d[k.replace('_json', '')] = json.loads(d.pop(k) or '[]')
        except Exception:
            d[k.replace('_json', '')] = []
    d['checks'] = [dict(x) for x in con.execute('SELECT * FROM monitor_hypothesis_check WHERE hypothesis_id=? ORDER BY checked_at DESC LIMIT 20', (hid,))]
    return d
