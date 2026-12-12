"""synth.py —— 因果链合成与产业简报。

所有输出只引用给定的真实动态编号；编号无效的要点/步骤丢弃；因果链标为假设（I）。
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import date, datetime, timedelta, timezone

from wlp.util import digest
from . import config, prompt_version

SYS_CAUSAL = '''你是 AI 产业因果链分析员。只根据给定的动态编号，归纳“触发—传导—兑现”的因果链。
硬约束：
1. 每条链 3-6 步；每步必须引用至少一个给定编号（I1、I2…），不得发明编号或事实。
2. 角色用：触发、传导一、传导二、兑现、生态（或同样简洁的中文角色）。
3. 这是假设性研判，不是已证实因果；措辞要审慎。
4. 最多输出 3 条链，按影响力排序。
输出 JSON：{"chains":[{"title":"...","thesis":"...","steps":[{"role":"触发","text":"...","refs":["I1"]}],"confidence":0.6,"evidence_kind":"narrative"}]}
不要输出 JSON 以外的内容。'''

SYS_BRIEF = '''你是 AI 产业态势分析员。根据给定的动态编号，写一份中文产业简报。
硬约束：
1. 只能引用给定编号（I1、I2…）；不得发明编号、事实或数字。
2. 输出：标题、导语、3-5 条要点（每条引用编号）、趋势研判、风险、对浙江启示、建议下一步。
3. 没有浙江关联时写“无直接浙江关联”，不要编。
4. 如果动态中有 2-6 个可直接对比的数字（同一指标的不同主体、方案或时间），额外输出 1-2 个图表；没有就输出空数组。
   图表结构：{"title":"...","type":"bar|pie","unit":"%|亿元|万台|ms|...","categories":["..."],"values":[数字],"refs":["I1"],"note":"口径"}
   - bar 用于横向对比，pie 用于构成/份额；
   - 每个数值必须逐字出现在所引用的动态中，不得计算、换算或补全；
   - categories 与 values 等长，2-8 项；refs 指向支撑这些数值的动态。
输出 JSON：{"title":"...","lead":"...","points":[{"text":"...","refs":["I1"]}],"charts":[{"title":"...","type":"bar","unit":"%","categories":["..."],"values":[1,2],"refs":["I1"],"note":"..."}],"trend":"...","risks":["..."],"zhejiang":"...","next":["..."]}
不要输出 JSON 以外的内容。'''


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _items(con, since: str, until: str, min_impact: int, limit: int) -> list[dict]:
    rows = con.execute("""SELECT i.id,i.title,i.published_date,i.source,i.origin,i.excerpt,i.content,
                                 c.impact,c.category,c.summary,c.primary_chain_no,c.zhejiang_impact
                          FROM monitor_item i JOIN monitor_classification c ON c.item_id=i.id
                          WHERE i.origin='web' AND i.published_date BETWEEN ? AND ?
                            AND COALESCE(c.impact,0) >= ?
                          ORDER BY c.impact DESC, i.published_date DESC LIMIT ?""",
                       (since, until, int(min_impact), int(limit))).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d['chains'] = [dict(x) for x in con.execute(
            """SELECT l.target_id no,r.name,r.track,r.board FROM monitor_link l
               JOIN roadmap_chain r ON CAST(l.target_id AS INTEGER)=r.no
               WHERE l.item_id=? AND l.target_type='chain' ORDER BY l.score DESC LIMIT 3""", (r['id'],))]
        out.append(d)
    return out


def _facts(items: list[dict]) -> tuple[str, dict]:
    local, mapping = [], {}
    for i, x in enumerate(items, 1):
        key = f'I{i}'
        mapping[key] = x['id']
        chains = '、'.join(re.sub(r'产业链$', '', c['name']) for c in x.get('chains') or []) or '未归类'
        local.append(f"[{key}] {x['published_date']}｜{x['category']}｜影响力{x['impact']}｜{x['title']}｜链：{chains}｜{x.get('summary') or (x.get('excerpt') or '')[:120]}")
    return '\n'.join(local), mapping


def _refs(refs, mapping: dict) -> list[str]:
    return [mapping[r] for r in refs or [] if r in mapping]


def _num_in(v, src: str) -> bool:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return False
    if f != f or f in (float('inf'), float('-inf')):
        return False
    text = str(src or '').replace(',', '').replace('，', '')
    variants = {str(v).strip(), f'{f:g}', f'{f:.1f}', f'{f:.2f}'}
    if f.is_integer():
        variants.add(str(int(f)))
    return any(x and x in text for x in variants)


def _validate_charts(raw, mapping: dict, sources: dict) -> tuple[list, list]:
    """图表只接受 2-8 项、数值能在引用原文中找到的 bar/pie；不做任何换算。"""
    valid, dropped = [], []
    for c in raw or []:
        if not isinstance(c, dict):
            continue
        typ = str(c.get('type') or '').lower()
        cats = [str(x)[:40] for x in (c.get('categories') or [])]
        vals = c.get('values') or []
        refs = [r for r in (c.get('refs') or []) if r in mapping]
        if typ not in ('bar', 'pie') or not (2 <= len(cats) <= 8) or len(cats) != len(vals) or not refs:
            dropped.append(f'chart_shape:{c.get("title", "")[:40]}')
            continue
        src = ' '.join(str(sources.get(r, '')) for r in refs)
        try:
            nums = [float(v) for v in vals]
        except (TypeError, ValueError):
            dropped.append(f'chart_values:{c.get("title", "")[:40]}')
            continue
        if not all(_num_in(v, src) for v in vals):
            dropped.append(f'chart_numbers:{c.get("title", "")[:40]}')
            continue
        valid.append(dict(title=str(c.get('title') or '数据对比')[:60], type=typ,
                          unit=str(c.get('unit') or '')[:16], categories=cats, values=nums,
                          refs=_refs(refs, mapping), note=str(c.get('note') or '')[:160]))
    return valid[:2], dropped


def synthesize_causal(con, llm, days: int | None = None, max_chains: int | None = None) -> dict:
    if llm is not None and hasattr(llm, 'cfg'):
        from .gateway import Gateway
        if not isinstance(llm, Gateway):
            llm = Gateway(con, llm)
    cfg = config().get('synthesis') or {}
    days = int(days or (config().get('windows') or {}).get('causal_window_days') or 14)
    max_chains = int(max_chains or cfg.get('causal_per_day') or 3)
    until = date.today().isoformat()
    since = (date.today() - timedelta(days=days)).isoformat()
    items = _items(con, since, until, int(cfg.get('causal_min_impact') or 7), 80)
    if len(items) < int(cfg.get('causal_min_items') or 2):
        return dict(chains=0, reason='not_enough_items', items=len(items))
    if not (llm and getattr(llm, 'available', False)):
        return dict(chains=0, reason='llm_unavailable', items=len(items))
    facts, mapping = _facts(items)
    user = f'窗口：{since} ~ {until}\n动态（编号｜日期｜类别｜影响力｜标题｜链｜摘要）：\n{facts}\n\n请输出最多 {max_chains} 条因果链。'
    res = llm.chat('monitor_causal.v1', [dict(role='system', content=SYS_CAUSAL), dict(role='user', content=user)],
                   json_mode=True, max_tokens=8000)
    data = res.get('data') if isinstance(res.get('data'), dict) else {}
    stored = []
    for c in (data.get('chains') or [])[:max_chains]:
        steps, dropped = [], []
        for s in c.get('steps') or []:
            refs = _refs(s.get('refs'), mapping)
            if not refs:
                dropped.append(s.get('text', '')[:60])
                continue
            steps.append(dict(role=str(s.get('role') or '')[:20], text=str(s.get('text') or '')[:500], refs=refs))
        if len(steps) < 2:
            continue
        doc = dict(id='CAU-' + datetime.now().strftime('%Y%m%d%H%M%S') + '-' + secrets.token_hex(2),
                   title=str(c.get('title') or '')[:160], window_from=since, window_to=until,
                   thesis=str(c.get('thesis') or '')[:800], steps=steps,
                   confidence=float(c.get('confidence') or 0.5), evidence_kind=str(c.get('evidence_kind') or 'narrative'),
                   status='generated', method='llm', model=res.get('model') or '', prompt_version=prompt_version(), source='platform')
        con.execute("""INSERT INTO monitor_causal(id,title,window_from,window_to,thesis,steps_json,confidence,
                         evidence_kind,status,method,model,prompt_version,source,digest,created_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (doc['id'], doc['title'], since, until, doc['thesis'], json.dumps(steps, ensure_ascii=False),
                     doc['confidence'], doc['evidence_kind'], 'generated', 'llm', doc['model'],
                     prompt_version(), 'platform', digest(doc), _now()))
        stored.append(dict(doc, dropped_steps=dropped))
    con.commit()
    return dict(chains=len(stored), items=len(items), dropped_refs=sum(len(x['dropped_steps']) for x in stored),
                results=stored)


def _brief_doc(con, llm, kind: str, scope_type: str, scope_id, items: list[dict]) -> dict:
    since = min(x['published_date'] for x in items) if items else date.today().isoformat()
    until = max(x['published_date'] for x in items) if items else since
    facts, mapping = _facts(items[:40])
    sources = {f'I{i}': ' '.join(str(x.get(k) or '') for k in ('title', 'summary', 'excerpt', 'content'))
               for i, x in enumerate(items[:40], 1)}
    charts, chart_dropped = [], []
    dropped = []
    if llm and getattr(llm, 'available', False):
        user = f'范围：{scope_type} {scope_id or ""}｜{since} ~ {until}\n动态：\n{facts}'
        res = llm.chat('monitor_brief.v1', [dict(role='system', content=SYS_BRIEF), dict(role='user', content=user)],
                       json_mode=True, max_tokens=8000)
        data = res.get('data') if isinstance(res.get('data'), dict) else {}
        valid_points = []
        for p in data.get('points') or []:
            refs = _refs(p.get('refs'), mapping)
            if not refs:
                dropped.append(str(p.get('text') or '')[:60])
                continue
            valid_points.append(dict(text=str(p.get('text') or '')[:400], refs=refs))
        if not valid_points:
            return dict(ok=False, reason='no_valid_points', dropped=dropped)
        charts, chart_dropped = _validate_charts(data.get('charts'), mapping, sources)
        lead = str(data.get('lead') or '')[:800]
        title = str(data.get('title') or 'AI 产业态势简报')[:160]
        sections = [dict(heading='要点', text='；'.join(p['text'] for p in valid_points),
                         refs=[r for p in valid_points for r in p['refs']])]
        if data.get('trend'):
            sections.append(dict(heading='趋势研判', text=str(data['trend'])[:800]))
        if data.get('risks'):
            sections.append(dict(heading='风险', text='；'.join(str(x) for x in data['risks'])[:800]))
        if data.get('zhejiang'):
            sections.append(dict(heading='对浙江启示', text=str(data['zhejiang'])[:800]))
        nexts = [str(x)[:160] for x in (data.get('next') or [])][:6]
        model, method = res.get('model') or '', 'llm'
    else:
        title = f'AI 产业态势简报（{until}）'
        lead = f'窗口内新增动态 {len(items)} 条，其中高影响 {sum(1 for x in items if (x.get("impact") or 0) >= 8)} 条。以下按影响力列出。'
        valid_points = [dict(text=x['title'], refs=[mapping[f'I{i}']] if f'I{i}' in mapping else []) for i, x in enumerate(items[:5], 1)]
        sections = [dict(heading='要点', text='；'.join(x['title'] for x in items[:5]))]
        nexts = []
        model, method = 'rule', 'rule'
    events = []
    for i, x in enumerate(items[:8], 1):
        local = f'I{i}'
        events.append(dict(date=x['published_date'], text=x['title'],
                           refs=[mapping[local]] if local in mapping else []))
    doc = dict(id='BRIEF-' + datetime.now().strftime('%Y%m%d%H%M%S') + '-' + secrets.token_hex(2),
               kind=kind, scope_type=scope_type, scope_id=str(scope_id or ''), window_from=since, window_to=until,
               title=title, points=dict(lead=lead, events=events, sections=sections, citations=mapping, charts=charts),
               next=nexts, caveat='基于平台检索动态的自动研判；影响力为模型判断，非事实；图表数值均取自所引动态原文。',
               model=model, prompt_version=prompt_version(), source='platform')
    return dict(ok=True, doc=doc, method=method, dropped=dropped + chart_dropped)


def synthesize_brief(con, llm, kind='daily', scope_type='global', scope_id=None, items=None, days=2) -> dict:
    until = date.today().isoformat()
    since = (date.today() - timedelta(days=days)).isoformat()
    items = items if items is not None else _items(con, since, until, 1, 60)
    if scope_type == 'chain' and scope_id:
        items = [x for x in items if any(str(c['no']) == str(scope_id) for c in x.get('chains') or [])]
    elif scope_type == 'board' and scope_id:
        items = [x for x in items if any(c['board'] == scope_id for c in x.get('chains') or [])]
    if not items:
        return dict(ok=False, reason='no_items')
    r = _brief_doc(con, llm, kind, scope_type, scope_id, items)
    if not r.get('ok'):
        return r
    doc = r['doc']
    con.execute("""INSERT INTO monitor_brief(id,kind,scope_type,scope_id,window_from,window_to,title,points_json,
                     next_json,caveat,model,prompt_version,source,validation_json,digest,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (doc['id'], doc['kind'], doc['scope_type'], doc['scope_id'], doc['window_from'], doc['window_to'],
                 doc['title'], json.dumps(doc['points'], ensure_ascii=False), json.dumps(doc['next'], ensure_ascii=False),
                 doc['caveat'], doc['model'], prompt_version(), 'platform',
                 json.dumps(dict(dropped=r.get('dropped') or [], method=r.get('method'),
                                 charts=len(doc['points'].get('charts') or [])), ensure_ascii=False),
                 digest(doc), _now()))
    con.commit()
    return dict(ok=True, id=doc['id'], title=doc['title'], items=len(items), method=r.get('method'))


def brief_for_scope(con, llm, scope_type: str, scope_id: str, days: int = 7) -> dict:
    """按链/企业/事件生成简报。事件 scope_id 传动态 ID；关联同链动态一起写。"""
    until = date.today().isoformat()
    since = (date.today() - timedelta(days=int(days))).isoformat()
    items = _items(con, since, until, 1, 200)
    if scope_type == 'chain':
        items = [x for x in items if any(str(c['no']) == str(scope_id) for c in x.get('chains') or [])]
    elif scope_type == 'enterprise':
        ids = [r['item_id'] for r in con.execute(
            "SELECT item_id FROM monitor_link WHERE target_type='enterprise' AND target_id=?", (str(scope_id),))]
        items = [x for x in items if x['id'] in set(ids)]
    elif scope_type == 'event':
        row = con.execute('''SELECT i.*,c.impact,c.category,c.summary,c.industry_impact,c.zhejiang_impact,c.method,c.confidence
                             FROM monitor_item i LEFT JOIN monitor_classification c ON c.item_id=i.id
                             WHERE i.id=?''', (str(scope_id),)).fetchone()
        if not row:
            return dict(ok=False, reason='event_not_found')
        chains = {l['target_id'] for l in con.execute(
            "SELECT target_id FROM monitor_link WHERE item_id=? AND target_type='chain'", (str(scope_id),))}
        related = [x for x in items if x['id'] == str(scope_id) or any(str(c['no']) in chains for c in x.get('chains') or [])]
        if not related:
            x = dict(row)
            x['chains'] = [dict(no=l['target_id'], name=l['target_id'], board='', track='')
                           for l in con.execute("SELECT target_id FROM monitor_link WHERE item_id=? AND target_type='chain'", (str(scope_id),))]
            items = [x]
        else:
            items = related
    elif scope_type == 'board':
        items = [x for x in items if any(c['board'] == scope_id for c in x.get('chains') or [])]
    else:
        return dict(ok=False, reason='bad_scope')
    if not items:
        return dict(ok=False, reason='no_items')
    return synthesize_brief(con, llm, kind='scope', scope_type=scope_type, scope_id=scope_id,
                            items=items, days=days)


def daily_briefs(con, llm=None) -> dict:
    if llm is not None and hasattr(llm, 'cfg'):
        from .gateway import Gateway
        if not isinstance(llm, Gateway):
            llm = Gateway(con, llm)
    cfg = config().get('synthesis') or {}
    until = date.today().isoformat()
    since = (date.today() - timedelta(days=int((config().get('windows') or {}).get('daily_lookback_days') or 2))).isoformat()
    items = _items(con, since, until, 1, 200)
    if not items:
        return dict(briefs=0, reason='no_items')
    out = []
    r = synthesize_brief(con, llm, 'daily', 'global', None, items=items, days=3)
    out.append(r)
    for board in ('大算力', '大数据', '大模型', '智能终端', '宏观专项'):
        bi = [x for x in items if any(c['board'] == board or (board == '宏观专项' and not x.get('chains')) for c in x.get('chains') or [])]
        if bi:
            out.append(synthesize_brief(con, llm, 'daily', 'board', board, items=bi, days=3))
    return dict(briefs=len([x for x in out if x.get('ok')]), results=out)


def run_all(con, llm=None, weekly: bool = False) -> dict:
    c = synthesize_causal(con, llm)
    b = daily_briefs(con, llm)
    return dict(causal=c, briefs=b)
