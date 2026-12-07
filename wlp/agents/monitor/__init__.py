"""monitor —— AI 产业态势监测：本体驱动的每日全球检索、动态库、因果链与简报。

与推演事件库分层：monitor 库是“生产事件库”层，全量留存、可追溯，默认不进入 onto_event。
"""
from __future__ import annotations

import os
from functools import lru_cache

from wlp.util import CONFIG, load_yaml

VERSION = 'monitor_v1'


@lru_cache(maxsize=1)
def config() -> dict:
    return load_yaml('monitor.yaml')


@lru_cache(maxsize=1)
def aliases() -> dict:
    return load_yaml('monitor_aliases.yaml')


def env(name: str, default: str = '') -> str:
    """先看进程环境，再看 config/monitor.env（gitignored）。"""
    if os.environ.get(name):
        return os.environ[name]
    f = CONFIG / 'monitor.env'
    if f.is_file():
        for line in f.read_text(encoding='utf-8').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                if k.strip() == name:
                    return v.strip().strip('"').strip("'")
    return default


def prompt_version() -> str:
    return str(config().get('prompt_version') or 'monitor_v1')
