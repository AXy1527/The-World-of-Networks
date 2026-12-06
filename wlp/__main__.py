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
    sub.add_parser('run')
    sv = sub.add_parser('serve')
    sv.add_argument('--host', default='127.0.0.1')
    sv.add_argument('--port', type=int, default=8780)
    sv.add_argument('--db', default=None, help='世界库路径（默认 data/world.db）')
    sub.add_parser('status')
    sub.add_parser('reset')
    sub.add_parser('seed')
    a = ap.parse_args()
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
    elif a.cmd == 'run':
        from wlp.platform import Platform
        print(json.dumps(Platform().run_corpus(), ensure_ascii=False, indent=1))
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
    elif a.cmd == 'status':
        from wlp.api import App
        from wlp.platform import Platform
        w = App(Platform()).world({})
        print(json.dumps({k: w[k] for k in ('version', 'crosswalk', 'lianjian', 'counts', 'identity')}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
