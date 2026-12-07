#!/usr/bin/env python3
"""build_monitor_seed.py —— 把老师的两份 HTML 报告抽成监测种子（开发期工具，运行时不依赖旧仓库）。

输入（默认指向本机旧仓库）：
  - 十大高影响力AI产业发展态势简报.html  → 335 条动态、8 条因果链、10 篇专题简报
  - 百链产业发展态势（五省市对比版）.html → 100 条链的机器可读 DATA

输出（提交到本仓库，供 import 使用）：
  - data/seeds/r4_dynamics.json
  - data/seeds/r4_causal.json
  - data/seeds/r4_briefs.json
  - data/seeds/r3_chains.json

用法：
  python scripts/build_monitor_seed.py \
    --r4 ../zhilian-news-graph/十大高影响力AI产业发展态势简报.html \
    --r3 ../zhilian-news-graph/百链产业发展态势（五省市对比版）.html
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

DEFAULT_ROOT = Path('/Users/caixudong/Desktop/zhilian-news-graph')
DEFAULT_R4 = DEFAULT_ROOT / '十大高影响力AI产业发展态势简报.html'
DEFAULT_R3 = DEFAULT_ROOT / '百链产业发展态势（五省市对比版）.html'
OUT = Path(__file__).resolve().parent.parent / 'data' / 'seeds'


def clean(s: str) -> str:
    s = re.sub(r'<[^>]+>', '', s or '')
    for a, b in (('&nbsp;', ' '), ('&amp;', '&'), ('&lt;', '<'), ('&gt;', '>'), ('&quot;', '"'), ('&#39;', "'")):
        s = s.replace(a, b)
    return re.sub(r'\s+', ' ', s).strip()


def first(block: str, cls: str) -> str:
    m = re.search(rf'<div class="{cls}"[^>]*>(.*?)</div>', block, re.S)
    return clean(m.group(1)) if m else ''


def parse_r4(html: str) -> tuple[list, list, list, str, str]:
    items = []
    pat = re.compile(r'<div class="dyn" data-board="([^"]+)">(.*?)(?=<div class="dyn"|<h2 class="sec")', re.S)
    for board, block in pat.findall(html):
        date = clean((re.search(r'<span class="dyn-date">(.*?)</span>', block, re.S) or [None, ''])[1])
        category = clean((re.search(r'<span class="cat-chip"[^>]*>(.*?)</span>', block, re.S) or [None, ''])[1])
        impact_m = re.search(r'影响力\s*(\d+)\s*分', block)
        title = first(block, 'dyn-title')
        chains_raw = first(block, 'dyn-chains')
        chains = [x.strip() for x in re.sub(r'^产业链[:：]\s*', '', chains_raw).split('、') if x.strip()]
        body = first(block, 'dyn-body')
        zj = [clean(x) for x in re.findall(r'<div class="dyn-zj">(.*?)</div>', block, re.S)]
        industry = ''
        zhejiang = ''
        for z in zj:
            if z.startswith('产业影响'):
                industry = re.sub(r'^产业影响[:：]\s*', '', z)
            elif z.startswith('对浙江'):
                zhejiang = re.sub(r'^对浙江[:：]\s*', '', z)
        src_m = re.findall(r'<span class="imp">(.*?)</span>', block, re.S)
        sources = ''
        for s in src_m:
            s = clean(s)
            if s.startswith('来源'):
                sources = re.sub(r'^来源[:：]\s*', '', s)
        if not title:
            continue
        items.append(dict(
            id=f'R4-{len(items) + 1:04d}', date=date, board=board, category=category,
            impact=int(impact_m.group(1)) if impact_m else None,
            title=title, chains=chains, body=body,
            industry_impact=industry, zhejiang_impact=zhejiang, sources=sources,
        ))

    causal = []
    cpat = re.compile(r'<div class="chain" id="(L\d+)">(.*?)(?=<div class="chain"|<h2 class="sec")', re.S)
    for cid, block in cpat.findall(html):
        title = clean((re.search(r'<span class="chain-title">(.*?)</span>', block, re.S) or [None, ''])[1])
        thesis = first(block, 'chain-thesis')
        steps = []
        spat = re.compile(r'<div class="step">\s*<div class="step-role"[^>]*>(.*?)</div>\s*<div class="step-text">(.*?)</div>\s*</div>', re.S)
        for role, text_html in spat.findall(block):
            refs = [clean(x) for x in re.findall(r'<span class="ref">(.*?)</span>', text_html, re.S)]
            steps.append(dict(role=clean(role), text=clean(text_html), refs=refs))
        causal.append(dict(id=cid, title=title, thesis=thesis, steps=steps))

    briefs = []
    bpat = re.compile(r'<div class="brief" id="brief-([^"]+)">(.*?)(?=<div class="brief"|<footer|<script)', re.S)
    for num, block in bpat.findall(html):
        title = first(block, 'brief-title')
        tag = clean((re.search(r'<span class="brief-tag">(.*?)</span>', block, re.S) or [None, ''])[1])
        lead = first(block, 'brief-lead')
        events = []
        for date, text_html in re.findall(r'<div class="ev"><span class="ev-date">(.*?)</span><span class="ev-text">(.*?)</span></div>', block, re.S):
            refs = [clean(x) for x in re.findall(r'<span class="ref">(.*?)</span>', text_html, re.S)]
            events.append(dict(date=clean(date), text=clean(text_html), refs=refs))
        chart_svg = ''
        sm = re.search(r'<svg\b.*?</svg>', block, re.S)
        if sm:
            chart_svg = sm.group(0)
        sections = []
        heading = ''
        for m in re.finditer(r'<h4>(.*?)</h4>|<p class="brief-p[^"]*">(.*?)</p>', block, re.S):
            if m.group(1) is not None:
                heading = clean(m.group(1))
            elif m.group(2) is not None and heading:
                sections.append(dict(heading=heading, text=clean(m.group(2))))
        briefs.append(dict(id=f'BRIEF-{num}', num=num, title=title, tag=tag, lead=lead,
                           events=events, sections=sections, chart_svg=chart_svg))

    period = ''
    m = re.search(r'自\s*(\d{4}年\d{1,2}月\d{1,2}日)\s*至\s*(\d{4}年\d{1,2}月\d{1,2}日)', html)
    if m:
        period = f'{m.group(1)} 至 {m.group(2)}'
    return items, causal, briefs, period, clean((re.search(r'<title>(.*?)</title>', html, re.S) or [None, ''])[1])


def parse_r3(html: str) -> list:
    m = re.search(r'const DATA = (\{.*?\});\s*\n', html, re.S)
    if not m:
        raise SystemExit('R3 DATA blob not found')
    data = json.loads(m.group(1))
    return data['chains']


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument('--r4', default=str(DEFAULT_R4))
    ap.add_argument('--r3', default=str(DEFAULT_R3))
    ap.add_argument('--out', default=str(OUT))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    r4_html = Path(args.r4).read_text(encoding='utf-8')
    items, causal, briefs, period, title = parse_r4(r4_html)
    (out / 'r4_dynamics.json').write_text(json.dumps(
        dict(source='R4', title=title, period=period, count=len(items), items=items),
        ensure_ascii=False, indent=1), encoding='utf-8')
    (out / 'r4_causal.json').write_text(json.dumps(
        dict(source='R4', count=len(causal), chains=causal), ensure_ascii=False, indent=1), encoding='utf-8')
    (out / 'r4_briefs.json').write_text(json.dumps(
        dict(source='R4', count=len(briefs), briefs=briefs), ensure_ascii=False, indent=1), encoding='utf-8')

    r3_html = Path(args.r3).read_text(encoding='utf-8')
    chains = parse_r3(r3_html)
    (out / 'r3_chains.json').write_text(json.dumps(
        dict(source='R3', count=len(chains), chains=chains), ensure_ascii=False, separators=(',', ':')), encoding='utf-8')

    print(json.dumps(dict(out=str(out), dynamics=len(items), causal=len(causal), briefs=len(briefs),
                          r3_chains=len(chains), period=period), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
