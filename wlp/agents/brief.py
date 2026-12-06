"""brief.py —— 大模型研判：推演结果解读、态势简报

两者都只「解释给定的事实」：输入是结构化的推演结果 / 本体事件清单（带编号），
输出的每个要点必须引用事实编号（[F1]…），编号不存在的要点丢弃。数字由引擎给出，模型不重算。
"""
from __future__ import annotations

import json
import re

from wlp.agents.llm import parse_json

SYS_EXPLAIN = '''你是产业链风险研判员。根据给定的推演事实，用中文为产业主管部门写一段解读。
要求：只依据事实，每个要点末尾用 [F编号] 标注依据；不新增事实、不改数字；结论审慎，说明这是基于候选参数的推断。
输出 JSON：{"headline": "一句话结论", "points": [{"text": "...", "refs": ["F1"]}], "watch": ["接下来要盯住的信号"], "caveat": "口径说明"}'''

SYS_BRIEF = '''你是产业态势分析员。根据给定的事件清单与推演结论，写一份简短的产业态势简报。
要求：按产业链或主题归纳 3—5 条要点，每条用 [E编号] 或 [O编号] 标注依据；不新增事实；指出哪些事件值得推演或需要人工确认。
输出 JSON：{"title": "...", "points": [{"text": "...", "refs": ["E1"]}], "next": ["建议的下一步"]}'''


def _clean(points, valid: set):
    out = []
    for p in points or []:
        if not isinstance(p, dict):
            continue
        refs = [r for r in (p.get('refs') or []) if r in valid]
        refs += [r for r in re.findall(r'\[([EOF]\d+)\]', p.get('text') or '') if r in valid and r not in refs]
        if refs:
            out.append(dict(text=re.sub(r'\s*\[[EOF]\d+\]', '', p.get('text') or '').strip(), refs=refs))
    return out


def explain(client, o: dict, event_title: str | None = None) -> dict:
    r = o['result']
    facts = []
    add = lambda t: facts.append((f'F{len(facts) + 1}', t))
    if event_title:
        add(f'触发事件：{event_title}')
    q = o['request']
    add(f"情景：{r['engine_label']}，锚点产品 {(r['nodes'].get(q['concept']) or {}).get('name', q['concept'])}，强度 {q['magnitude']}，持续 {q['duration']} 个月")
    add(f"受影响产品 {r['impact_count']} 个，最大影响强度 {r['max_peak']}")
    for h in r['hits'][:6]:
        add(f"{h['name']} 在第 {h['first_period']} 个月受到影响，峰值 {h['peak']}，路径 {' → '.join((r['nodes'].get(x) or {}).get('name', x) for x in h['path'])}")
    for c in r['roadmap_chains']:
        add(f"{c['chain']}：{c['rating_now']} → {c['rating_after']}（得分 {c['score_before']} → {c['score_after']}，2030 目标 {c['target_2030']}）")
    for e in r['local_exposure'][:4]:
        add(f"省内暴露：{e['platform_l4_name']} 影响强度 {e['impact']}，浙江挂接企业 {e['firms_zj']} 家（挂接待复核）")
    for x in o['options']:
        add(f"应对措施「{x['label']}」：{'赶得上' if x['in_time'] else '赶不上'}，{x['reason']}")
    add(f"韧性 {r['resilience']['grade']}（{r['resilience']['score']}），恢复期约 {r['resilience']['recovery']} 个月")
    user = '推演事实：\n' + '\n'.join(f'[{k}] {t}' for k, t in facts)
    res = client.chat('explain.v1', [dict(role='system', content=SYS_EXPLAIN), dict(role='user', content=user)], json_mode=True)
    d = res['data'] if isinstance(res.get('data'), dict) else {}
    return dict(model=res['model'], cached=res['cached'], headline=str(d.get('headline') or '')[:200], points=_clean(d.get('points'), {k for k, _ in facts}),
                watch=[str(x)[:120] for x in (d.get('watch') or [])][:5], caveat=str(d.get('caveat') or '')[:200], facts=[dict(id=k, text=t) for k, t in facts])


def brief(client, rows: list, outcomes: list, scope: str = '') -> dict:
    facts = []
    for r in rows[:40]:
        facts.append((f'E{len([f for f in facts if f[0][0] == "E"]) + 1}', f"{str(r['reported_at'] or '')[:10]} {r['type']}：{r['title']}（对象：{'、'.join(n['name'] for n in r['nodes'][:2]) or '未识别'}；状态：{r['stop']}）", r['id']))
    for o in outcomes[:10]:
        facts.append((f'O{len([f for f in facts if f[0][0] == "O"]) + 1}', f"推演结论 {o['id']}：{o['event']['title'] if o.get('event') else '假设冲击'}，{o['engine_label']}，受影响 {o['impact_count']} 个产品，链降档：{'；'.join(o['drops']) or '无'}", o['id']))
    user = (f'范围：{scope}\n' if scope else '') + '事件与推演结论：\n' + '\n'.join(f'[{k}] {t}' for k, t, _ in facts)
    res = client.chat('brief.v1', [dict(role='system', content=SYS_BRIEF), dict(role='user', content=user)], json_mode=True)   # 输出上限用 config/llm.yaml（推理模型需留足思考余量）
    d = res['data'] if isinstance(res.get('data'), dict) else {}
    ref = {k: rid for k, _, rid in facts}
    pts = _clean(d.get('points'), set(ref))
    for p in pts:
        p['targets'] = [ref[r] for r in p['refs']]
    return dict(model=res['model'], cached=res['cached'], title=str(d.get('title') or '产业态势简报')[:80], points=pts, next=[str(x)[:120] for x in (d.get('next') or [])][:5],
                facts=len(facts))
