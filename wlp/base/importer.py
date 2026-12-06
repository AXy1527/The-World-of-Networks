"""importer.py —— 连接层：把外部数据一次性导入世界库（只读外部文件，不执行外部代码）

来源（路径可用环境变量 WLP_SOURCES_ROOT 改，默认项目根，即仓库自带的 data/sources/）：
  平台本体   data/sources/chain_table-official-v1-r1.xlsx · enterprise_products-official-v1-r1.xlsx
  链见本体   data/sources/lianjian.json       —— 从 data_lianjian.js 提取的纯 JSON（不执行脚本）
  路线图     data/sources/data_plan.json      —— 从 data_plan.js 提取的纯 JSON
  行动与桥接 data/sources/wse.json           —— 链见 12 类行动；推演侧桥接表
每个来源记录路径、摘要与行数；导入后平台运行不再依赖这些文件。
事件（资讯语料、事件簇）不在这里导入：历史事件留在原库，由 wlp/hub/events.py 只读连接，新近事件进入本体（config/event_store.yaml）。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from wlp.hub.store import connect, meta_set
from wlp.util import SOURCES_ROOT, sha16_bytes

SRC_ROOT = SOURCES_ROOT
SOURCES = dict(
    chain_table='data/sources/chain_table-official-v1-r1.xlsx',
    enterprise_products='data/sources/enterprise_products-official-v1-r1.xlsx',
    lianjian='data/sources/lianjian.json',
    roadmap='data/sources/data_plan.json',
    wse='data/sources/wse.json',
)


def js_json(p: Path) -> dict:
    """数据源是纯 JSON；也兼容 `const X = {...};` 形式的 data_*.js（只取其中的 JSON，不执行脚本）"""
    t = p.read_text(encoding='utf-8').rstrip()
    end = t.rindex(';') if t.endswith(';') else len(t)
    return json.loads(t[t.index('{'):end])


def xlsx_rows(p: Path):
    import openpyxl
    wb = openpyxl.load_workbook(p, read_only=True, data_only=True)
    ws = wb['导出数据'] if '导出数据' in wb.sheetnames else wb.worksheets[0]
    it = ws.iter_rows(values_only=True)
    h = [str(x or '').strip() for x in next(it)]
    for r in it:
        if any(c is not None for c in r):
            yield dict(zip(h, r))
    wb.close()


def s(v) -> str:
    return '' if v is None else str(v).strip()


def run(db=None, log=print) -> dict:
    con = connect(db)
    now = datetime.now(timezone.utc).isoformat(timespec='seconds')
    counts = {}

    def reg(name, path, rows, note=''):
        con.execute('INSERT OR REPLACE INTO source VALUES(?,?,?,?,?,?)', (name, rel(path), sha16_bytes(Path(path).read_bytes()), rows, now, note))
        counts[name] = rows
        log(f'  {name:22s} {rows:>7,} 行  {path}')

    p = lambda k: SRC_ROOT / SOURCES[k]
    rel = lambda path: str(Path(path).resolve().relative_to(SRC_ROOT.resolve())) if Path(path).resolve().is_relative_to(SRC_ROOT.resolve()) else Path(path).name   # 只记相对路径，不暴露本机目录
    for t in ('industry_node', 'enterprise', 'product', 'concept', 'dependency', 'roadmap_chain', 'chain_node', 'project', 'action_type', 'source'):
        con.execute(f'DELETE FROM {t}')

    # ---- 平台本体：产业节点
    rows = []
    for i, d in enumerate(xlsx_rows(p('chain_table'))):
        code = s(d.get('节点编码'))
        try:
            lv = int(s(d.get('层级')) or -1)
        except ValueError:
            continue
        if code:
            rows.append((code, lv, s(d.get('节点名称')), s(d.get('上级编码')), s(d.get('节点类型')), s(d.get('定义')), i))
    con.executemany('INSERT INTO industry_node VALUES(?,?,?,?,?,?,?)', rows)
    reg('platform.chain_table', p('chain_table'), len(rows))

    # ---- 平台本体：企业与产品挂接
    firms, prods = {}, []
    for i, d in enumerate(xlsx_rows(p('enterprise_products'))):
        fc = s(d.get('企业编码'))
        if not fc:
            continue
        if fc not in firms:
            feats = s(d.get('企业特征'))
            try:
                fl = json.loads(feats) if feats else []
                fl = fl if isinstance(fl, list) else [feats]
            except ValueError:
                fl = [feats]
            firms[fc] = (fc, s(d.get('企业名称')), s(d.get('省份')), s(d.get('地市')), json.dumps(fl, ensure_ascii=False), s(d.get('统一社会信用代码')), len(firms))
        prods.append((s(d.get('产品编码')), fc, s(d.get('节点编码')), s(d.get('产品名称')), s(d.get('产品类别')), s(d.get('挂接状态')), i))
    con.executemany('INSERT INTO enterprise VALUES(?,?,?,?,?,?,?)', firms.values())
    con.executemany('INSERT INTO product VALUES(?,?,?,?,?,?,?)', prods)
    reg('platform.enterprise_products', p('enterprise_products'), len(prods), f'{len(firms)} 家企业')

    # ---- 链见：产品概念与依赖边
    L = js_json(p('lianjian'))
    con.executemany('INSERT INTO concept VALUES(?,?,?,?,?,?)', [(c['id'], c['name'], c['group'], c['groupName'], json.dumps(c['anchor'], ensure_ascii=False), i) for i, c in enumerate(L['concepts'])])
    con.executemany('INSERT INTO dependency VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    [(e['edge_id'], e['upstream'], e['downstream'], e['relation_type'], e['dependency'], e['substitutability'], e['leadTime'], e['criticality'], e['status'], e.get('label') or '', i)
                     for i, e in enumerate(L['edges'])])
    reg('lianjian', p('lianjian'), len(L['concepts']) + len(L['edges']), f"链见 {L['meta']['version']}：{len(L['concepts'])} 概念 · {len(L['edges'])} 依赖边")
    meta_set(con, 'lianjian_version', L['meta']['version'])

    # ---- 路线图：链、链内节点、项目
    R = js_json(p('roadmap'))
    con.executemany('INSERT INTO roadmap_chain VALUES(?,?,?,?,?,?,?,?,?)', [(c['no'], c['name'], c['board'], c['track'], c['tier'], c['rating'], c['target'], c['score'], c.get('direction')) for c in R['chains']])
    con.executemany('INSERT INTO chain_node VALUES(?,?,?,?,?,?,?,?,?,?)',
                    [(f"C{c['no']:03d}-N{i:02d}", c['no'], i, n['name'], n['short'], n['category'], n.get('share'), n.get('rating'), n.get('firms') or '', json.dumps(n.get('firmList') or [], ensure_ascii=False))
                     for c in R['chains'] for i, n in enumerate(c['nodes'])])
    con.executemany('INSERT INTO project VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                    [(x['id'], x['name'], x.get('chain'), x.get('city'), x.get('nature'), x.get('cat'), x.get('gen'), int(bool(x.get('flagship'))), x.get('node'), x.get('nodeConf'),
                      json.dumps(x.get('milestones') or {}, ensure_ascii=False)) for x in R['projects']])
    reg('roadmap', p('roadmap'), len(R['chains']) + len(R['projects']), f"{len(R['chains'])} 链 · {sum(len(c['nodes']) for c in R['chains'])} 链内节点 · {len(R['projects'])} 项目")

    # ---- 行动类型与推演侧桥接表（桥接表作为身份对照的一路证据，存 meta）
    W = js_json(p('wse'))
    con.executemany('INSERT INTO action_type VALUES(?,?,?,?,?,?)', [(a['key'], a['label'], a['command'], a['scope'], a.get('deliverable') or '', i) for i, a in enumerate(W['lianjian_actions'])])
    meta_set(con, 'roadmap_bridge', W['bridge']['byConcept'])
    reg('lianjian.actions+bridge', p('wse'), len(W['lianjian_actions']), '12 类行动；路线图节点 ↔ 概念桥接表（候选）')

    # ---- 资讯语料与事件簇：不导入。它们留在原库，由 wlp/hub/events.py 只读连接（该留的留，该进的进）
    con.commit()
    return counts
