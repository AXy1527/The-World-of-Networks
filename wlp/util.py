"""util.py —— 公共工具：路径、规范化序列化与摘要、与 JS 一致的数值取整"""
from __future__ import annotations

import hashlib
import json
import math
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import os

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'config'
DATA = ROOT / 'data'
DB_PATH = DATA / 'world.db'          # 本体中枢库（事实区 + 假设区）与数据底座登记（gitignore）
SEED_PATH = DATA / 'world_seed.db'


def orch_path(db_path):
    """编排层库与中枢库同目录：world.db → orchestration.db；任意 x.db → x.orch.db（测试用临时库各自独立）"""
    from pathlib import Path
    db_path = Path(db_path)
    return db_path.with_name('orchestration.db') if db_path.name == 'world.db' else db_path.with_suffix('.orch.db')   # 仓库自带的静态世界快照：platform 首次连接时自动复制成 DB_PATH
SOURCES_ROOT = Path(os.environ.get('WLP_SOURCES_ROOT') or ROOT)   # 数据源根目录，默认项目根（仓库自带 data/sources/）


def canon(x) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(doc: dict) -> str:
    return hashlib.sha256(canon({k: v for k, v in doc.items() if k != 'digest'}).encode()).hexdigest()


def sha16_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()[:16]


def r3(x: float) -> float:
    """与 JS Math.round(x*1000)/1000 一致（四舍五入向 +∞，不用银行家舍入）。"""
    return math.floor(x * 1000 + 0.5) / 1000


def fixed(x: float, n: int) -> str:
    """与 JS Number.prototype.toFixed 一致：按二进制精确值、半数进位。"""
    return str(Decimal(x).quantize(Decimal(1).scaleb(-n), rounding=ROUND_HALF_UP))


def round_tree(o):
    """递归把非整数浮点取 3 位；整数值浮点转成 int（与 JSON / JS 数值口径一致：1.0 输出为 1）。"""
    if isinstance(o, float):
        return int(o) if o.is_integer() else r3(o)
    if isinstance(o, list):
        return [round_tree(x) for x in o]
    if isinstance(o, dict):
        return {k: round_tree(v) for k, v in o.items()}
    return o


def load_yaml(name: str):
    import yaml
    return yaml.safe_load((CONFIG / name).read_text(encoding='utf-8'))
