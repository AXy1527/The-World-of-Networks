"""命令行：
  python -m wlp import     导入数据并构建身份对照（约 50 秒；之后不再依赖来源文件）
  python -m wlp run        跑演示事件簇 + 全部真实资讯：感知 → 情景 → 推演 → 分析
  python -m wlp serve [--port 8780]   启动平台（API + 前端）
  python -m wlp status     世界版本、计数、对照状态
  python -m wlp reset      恢复演示初始状态（清运行时数据，重建本体事件）
  python -m wlp seed       由当前世界库重建静态快照 data/world_seed.db（只含事实区世界数据与来源登记）
"""
from __future__ import annotations

import argparse
import json
import time


def main():
    ap = argparse.ArgumentParser(prog='wlp')
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('import')
    pf = sub.add_parser('platform', help='iChainWorld 平台：数据源状态 / 同步世界 / 对齐报告 / 概念映射')
    psub = pf.add_subparsers(dest='sub')
    for name, help_ in (('status', '平台数据源状态'), ('sync', '把平台世界同步进本地事实区（节点 · 供应链 · 企业 · 产品挂接 · 对照）'),
                        ('align', '数据对齐报告：平台世界与我方路线图 / 项目的覆盖'), ('map', '平台产品概念 → 产业节点（concept_maps_node）'),
                        ('snapshot', '把本地世界导出成平台形状的快照（没有密钥时兜底）')):
        q = psub.add_parser(name, help=help_)
        q.add_argument('--db', default=None)
        if name == 'map':
            q.add_argument('--limit', type=int, default=None)
        if name == 'snapshot':
            q.add_argument('--out', default=None)
    sub.add_parser('run')
    sv = sub.add_parser('serve')
    sv.add_argument('--host', default='127.0.0.1')
    sv.add_argument('--port', type=int, default=8780)
    sv.add_argument('--db', default=None, help='世界库路径（默认 data/world.db）')
    sub.add_parser('status')
    p = sub.add_parser('offline', help='导出离线快照（含事件、推演结果、监测动态库）')
    p.add_argument('--db', default=None); p.add_argument('--out', default='data/world_offline.db')
    sub.add_parser('reset')
    sub.add_parser('seed')

    mon = sub.add_parser('monitor', help='AI 态势监测')
    msub = mon.add_subparsers(dest='mcmd', required=True)
    for name in ('init', 'seed', 'status', 'relink', 'maintain'):
        p = msub.add_parser(name)
        p.add_argument('--db', default=None)
    p = msub.add_parser('plan')
    p.add_argument('--db', default=None); p.add_argument('--mode', default='daily'); p.add_argument('--budget', type=int, default=None); p.add_argument('--json', action='store_true')
    p = msub.add_parser('collect')
    p.add_argument('--db', default=None); p.add_argument('--mode', default='daily'); p.add_argument('--budget', type=int, default=None)
    p.add_argument('--fetch-limit', type=int, default=None); p.add_argument('--no-llm', action='store_true')
    p = msub.add_parser('backfill')
    p.add_argument('--db', default=None); p.add_argument('--budget', type=int, default=None); p.add_argument('--rounds', type=int, default=3)
    p.add_argument('--no-llm', action='store_true')
    p = msub.add_parser('synth')
    p.add_argument('--db', default=None); p.add_argument('--weekly', action='store_true'); p.add_argument('--brief', action='store_true'); p.add_argument('--no-llm', action='store_true')
    p = msub.add_parser('loop')
    p.add_argument('--db', default=None)
    p = msub.add_parser('mcp')
    p.add_argument('--transport', default='stdio'); p.add_argument('--host', default='127.0.0.1'); p.add_argument('--port', type=int, default=8790)
    p = msub.add_parser('key')
    p.add_argument('action', choices=['add', 'list', 'revoke']); p.add_argument('value', nargs='?'); p.add_argument('--db', default=None)
    p = msub.add_parser('eval')
    p.add_argument('--db', default=None); p.add_argument('--no-llm', action='store_true')
    p = msub.add_parser('classify')
    p.add_argument('--db', default=None); p.add_argument('--limit', type=int, default=500); p.add_argument('--batch-size', type=int, default=15); p.add_argument('--shard', type=int, default=0); p.add_argument('--shards', type=int, default=1)
    p = msub.add_parser('semantic')
    p.add_argument('--db', default=None)
    p = msub.add_parser('assets')
    p.add_argument('--db', default=None); p.add_argument('--no-embed', action='store_true')
    p = msub.add_parser('bootstrap')
    p.add_argument('--db', default=None)
    p = msub.add_parser('ask')
    p.add_argument('question'); p.add_argument('--db', default=None); p.add_argument('--chain', type=int, default=None)
    p.add_argument('--board', default=None); p.add_argument('--from', dest='from_date', default=None); p.add_argument('--to', dest='to_date', default=None)
    p.add_argument('--no-llm', action='store_true')
    p = msub.add_parser('coverage')
    p.add_argument('--db', default=None)
    p = msub.add_parser('evidence')
    p.add_argument('--db', default=None)
    p = msub.add_parser('ontology')
    p.add_argument('--db', default=None)
    p = msub.add_parser('hypotheses')
    p.add_argument('--db', default=None); p.add_argument('--build', action='store_true'); p.add_argument('--check', action='store_true'); p.add_argument('--no-llm', action='store_true')
    p = msub.add_parser('cognition')
    p.add_argument('--db', default=None); p.add_argument('--no-llm', action='store_true')
    p = msub.add_parser('evolution')
    p.add_argument('--db', default=None)
    p = msub.add_parser('alignment')
    p.add_argument('--db', default=None)
    p = msub.add_parser('ontology-agent')
    p.add_argument('--db', default=None); p.add_argument('--max-nodes', type=int, default=None)
    p.add_argument('--max-relations', type=int, default=None); p.add_argument('--max-entities', type=int, default=None)
    p.add_argument('--auto-accept', type=float, default=None); p.add_argument('--force', action='store_true')

    a = ap.parse_args()
    if a.cmd == 'monitor':
        from pathlib import Path
        db = Path(a.db) if getattr(a, 'db', None) else None
        if a.mcmd == 'init':
            from wlp.hub.store import connect
            from wlp.agents.monitor import schema
            con = connect(db)
            print(json.dumps(dict(journal=con.execute('PRAGMA journal_mode').fetchone()[0],
                                  fts=schema.fts_mode(con),
                                  items=con.execute('SELECT COUNT(*) c FROM monitor_item').fetchone()['c']),
                            ensure_ascii=False, indent=1))
        elif a.mcmd == 'seed':
            from wlp.hub.store import connect
            from wlp.agents.monitor import seed, semantic, assets
            con = connect(db)
            r = seed.import_all(con)
            r['semantic'] = semantic.build(con)
            r['assets'] = assets.build(con)
            print(json.dumps(r, ensure_ascii=False, indent=1))
        elif a.mcmd == 'plan':
            from wlp.hub.store import connect
            from wlp.agents.monitor import collect, taxonomy
            con = connect(db)
            taxonomy.build_targets(con)
            plan = collect.plan_queries(con, mode=a.mode, budget=a.budget)
            if a.json:
                print(json.dumps(plan, ensure_ascii=False, indent=1))
            else:
                print(f'{len(plan)} 条查询：')
                for x in plan:
                    print(f"  {x['kind']:11s} {x['query']}")
        elif a.mcmd == 'collect':
            from wlp.agents.monitor import collect
            llm = None
            if not a.no_llm:
                from wlp.agents.llm import Client
                from wlp.hub.store import connect
                llm = Client(connect(db))
            print(json.dumps(collect.run(a.mode, db=db, budget=a.budget, trigger='cli', llm=llm,
                                         fetch_limit=a.fetch_limit), ensure_ascii=False, indent=1))
        elif a.mcmd == 'backfill':
            from wlp.agents.monitor import collect
            from wlp.agents.llm import Client
            from wlp.hub.store import connect
            llm = None if a.no_llm else Client(connect(db))
            budget = a.budget or 300
            for i in range(max(1, a.rounds)):
                r = collect.run('backfill', db=db, budget=budget, trigger=f'backfill-{i + 1}', llm=llm)
                rate = (r['new'] / r['candidates']) if r['candidates'] else 0
                print(json.dumps(dict(round=i + 1, **{k: r[k] for k in ('status', 'searches', 'candidates', 'new', 'duplicate', 'classified', 'errors')}), ensure_ascii=False, indent=1))
                if rate < 0.05 and i > 0:
                    print('边际新增率 < 5%，停止回补')
                    break
        elif a.mcmd == 'synth':
            from wlp.hub.store import connect
            from wlp.agents.monitor import synth
            from wlp.agents.llm import Client
            con = connect(db); llm = None if a.no_llm else Client(con)
            out = synth.daily_briefs(con, llm) if a.brief else synth.run_all(con, llm, weekly=a.weekly)
            print(json.dumps(out, ensure_ascii=False, indent=1))
        elif a.mcmd == 'loop':
            from wlp.agents.monitor import scheduler
            scheduler.loop()
        elif a.mcmd == 'mcp':
            from wlp.agents.monitor import mcp_server
            mcp_server.main(transport=a.transport, host=a.host, port=a.port)
        elif a.mcmd == 'key':
            from wlp.hub.store import connect
            from wlp.agents.monitor import auth
            con = connect(db)
            if a.action == 'add':
                if not a.value:
                    raise SystemExit('用法：monitor key add <名称>')
                k, raw = auth.create_key(con, a.value)
                print(json.dumps(dict(key=k, raw=raw, note='raw 只显示一次'), ensure_ascii=False, indent=1))
            elif a.action == 'list':
                print(json.dumps(auth.list_keys(con), ensure_ascii=False, indent=1))
            else:
                print(json.dumps(dict(revoked=auth.revoke(con, a.value or '')), ensure_ascii=False))
        elif a.mcmd == 'semantic':
            from wlp.hub.store import connect
            from wlp.agents.monitor import semantic
            print(json.dumps(semantic.build(connect(db)), ensure_ascii=False, indent=1))
        elif a.mcmd == 'assets':
            from wlp.hub.store import connect
            from wlp.agents.monitor import assets
            print(json.dumps(assets.build(connect(db), embed=not a.no_embed), ensure_ascii=False, indent=1))
        elif a.mcmd == 'bootstrap':
            from wlp.hub.store import connect
            from wlp.agents.monitor import semantic, assets
            con = connect(db)
            sem = semantic.build(con)
            ast = assets.build(con)
            print(json.dumps(dict(semantic=sem, assets=ast), ensure_ascii=False, indent=1))
        elif a.mcmd == 'ask':
            from wlp.hub.store import connect
            from wlp.agents.monitor import ask as askmod
            from wlp.agents.monitor.gateway import Gateway
            con = connect(db)
            scope = dict(chain=a.chain, board=a.board, **{'from': a.from_date, 'to': a.to_date})
            print(json.dumps(askmod.ask(con, None if a.no_llm else Gateway(con), a.question,
                                        {k: v for k, v in scope.items() if v not in (None, '')}),
                             ensure_ascii=False, indent=1))
        elif a.mcmd == 'coverage':
            from wlp.hub.store import connect
            from wlp.agents.monitor import coverage
            print(json.dumps(coverage.build(connect(db)), ensure_ascii=False, indent=1))
        elif a.mcmd == 'evidence':
            from wlp.hub.store import connect
            from wlp.agents.monitor import evidence
            print(json.dumps(evidence.build(connect(db)), ensure_ascii=False, indent=1))
        elif a.mcmd == 'ontology':
            from wlp.hub.store import connect
            from wlp.agents.monitor import evolution
            print(json.dumps(evolution.build(connect(db)), ensure_ascii=False, indent=1))
        elif a.mcmd == 'hypotheses':
            from wlp.hub.store import connect
            from wlp.agents.monitor import hypothesis
            from wlp.agents.monitor.gateway import Gateway
            con = connect(db); llm = None if a.no_llm else Gateway(con)
            out = {}
            if a.build or not a.check:
                out['build'] = hypothesis.build(con, llm)
            if a.check or not a.build:
                out['check'] = hypothesis.check(con, llm)
            print(json.dumps(out, ensure_ascii=False, indent=1))
        elif a.mcmd == 'cognition':
            from wlp.hub.store import connect
            from wlp.agents.monitor import coverage, evidence, evolution, hypothesis, ontology_evolution, ontology_agent, alignment
            from wlp.agents.monitor.gateway import Gateway
            con = connect(db); llm = None if a.no_llm else Gateway(con)
            out = dict(coverage=coverage.build(con), evidence=evidence.build(con), ontology=evolution.build(con),
                       ontology_proposals=ontology_evolution.build(con),
                       ontology_agent=ontology_agent.run(con, llm), alignment=alignment.build(con),
                       hypotheses=hypothesis.build(con, llm), checks=hypothesis.check(con, llm))
            print(json.dumps(out, ensure_ascii=False, indent=1))
        elif a.mcmd == 'evolution':
            from wlp.hub.store import connect
            from wlp.agents.monitor import evolution, ontology_evolution, ontology_agent
            from wlp.agents.monitor.gateway import Gateway
            con = connect(db); llm = Gateway(con)
            out = dict(terms=evolution.build(con), proposals=ontology_evolution.build(con),
                       agent=ontology_agent.run(con, llm))
            print(json.dumps(out, ensure_ascii=False, indent=1))
        elif a.mcmd == 'ontology-agent':
            from wlp.hub.store import connect
            from wlp.agents.monitor import ontology_agent
            from wlp.agents.monitor.gateway import Gateway
            con = connect(db)
            print(json.dumps(ontology_agent.run(con, Gateway(con), max_nodes=a.max_nodes,
                                                max_relations=a.max_relations, max_entities=a.max_entities,
                                                auto_accept=a.auto_accept, force=a.force),
                             ensure_ascii=False, indent=1))
        elif a.mcmd == 'alignment':
            from wlp.hub.store import connect
            from wlp.agents.monitor import alignment
            print(json.dumps(alignment.build(connect(db)), ensure_ascii=False, indent=1))
        elif a.mcmd == 'classify':
            from wlp.hub.store import connect
            from wlp.agents.monitor import enrich
            from wlp.agents.llm import Client
            con = connect(db); llm = Client(con)
            print(json.dumps(enrich.classify_pending(con, llm, limit=a.limit, batch_size=a.batch_size, shard=a.shard, shards=a.shards), ensure_ascii=False, indent=1))
        elif a.mcmd == 'eval':
            from wlp.hub.store import connect
            from wlp.agents.monitor import eval as meval
            from wlp.agents.llm import Client
            con = connect(db); llm = None if a.no_llm else Client(con)
            print(json.dumps(meval.run(con, llm), ensure_ascii=False, indent=1))
        elif a.mcmd == 'relink':
            from wlp.hub.store import connect
            from wlp.agents.monitor import crosswalk
            con = connect(db)
            print(json.dumps(crosswalk.build(con), ensure_ascii=False, indent=1))
        elif a.mcmd == 'maintain':
            from wlp.hub.store import connect
            from wlp.agents.monitor import maintain
            print(json.dumps(maintain.run(connect(db)), ensure_ascii=False, indent=1))
        elif a.mcmd == 'status':
            from wlp.agents.monitor import query
            r = query.MonitorReader(db)
            try:
                print(json.dumps(r.stats(), ensure_ascii=False, indent=1))
            finally:
                r.close()
        return
    if a.cmd == 'import':
        from wlp.base import importer
        from wlp.hub import store
        from wlp.hub.ontology import governance
        t = time.time()
        print('导入数据来源：')
        importer.run()
        print('构建身份对照（合入治理决定）：')
        print(' ', json.dumps(governance.rebuild(store.connect()), ensure_ascii=False))
        print(f'完成，用时 {time.time() - t:.0f} 秒')
    elif a.cmd == 'platform':
        from pathlib import Path
        from wlp.platform import Platform
        P = Platform(Path(a.db) if a.db else None)
        sub = a.sub or 'status'
        if sub == 'sync':
            from wlp.base import sync as SY
            print(json.dumps(SY.sync_world(P), ensure_ascii=False, indent=1))
        elif sub == 'align':
            from wlp.base import sync as SY
            print(json.dumps(SY.alignment(P), ensure_ascii=False, indent=1))
        elif sub == 'map':
            from wlp.base import sync as SY
            print(json.dumps(SY.map_concepts(P, limit=a.limit), ensure_ascii=False, indent=1))
        elif sub == 'snapshot':
            from wlp.base import ichainworld as IC
            cfg = IC.settings()
            out = Path(a.out) if a.out else IC.ROOT / cfg['snapshot']
            print(json.dumps(IC.build_snapshot_from_world(P.W, out, cfg), ensure_ascii=False, indent=1))
        else:
            print(json.dumps(P.platform_info(), ensure_ascii=False, indent=1))
    elif a.cmd == 'run':
        from wlp.platform import Platform
        P = Platform()
        out = P.run_corpus()
        # 监测动态库为空时导入老师报告种子（幂等），clone 后监测页面有内容；之后由 monitor collect / loop 实时采集
        if not P.con.execute('SELECT 1 FROM monitor_item LIMIT 1').fetchone():
            from wlp.agents.monitor import seed, semantic, assets
            r = seed.import_all(P.con)
            out['monitor_seed'] = {k: r[k] for k in r if k != 'crosswalk'}
            out['monitor_bootstrap'] = dict(semantic=semantic.build(P.con), assets=assets.build(P.con))
        print(json.dumps(out, ensure_ascii=False, indent=1))
    elif a.cmd == 'reset':
        from wlp.platform import Platform
        print(json.dumps(Platform().reset(), ensure_ascii=False, indent=1))
    elif a.cmd == 'seed':
        from wlp.hub import store
        print(json.dumps(store.write_seed(store.connect(), store.SEED_PATH), ensure_ascii=False))
    elif a.cmd == 'serve':
        from wlp.api import serve
        from pathlib import Path
        serve(a.host, a.port, Path(a.db) if a.db else None)
    elif a.cmd == 'offline':
        # 导出离线快照：把当前完整状态（世界 + 事件 + 情景 + 推演结果 + 方案 + 监测动态库）写成一个库文件，
        # 复制成 data/world.db 就是一份可离线打开的平台，不连原库、不调模型
        from pathlib import Path
        from wlp.hub import store
        con = store.connect(Path(a.db) if getattr(a, 'db', None) else None)
        out = Path(a.out)
        n = store.write_seed(con, out, tables=store.OFFLINE_TABLES)
        print(json.dumps(dict(out=str(out), size_mb=round(out.stat().st_size / 1e6, 2), tables=n), ensure_ascii=False, indent=1))
    elif a.cmd == 'status':
        from wlp.api import App
        from wlp.platform import Platform
        w = App(Platform()).world({})
        print(json.dumps({k: w[k] for k in ('version', 'crosswalk', 'lianjian', 'counts', 'identity')}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
