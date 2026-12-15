"""start.py —— 网链世界 · 推演工作台 一键启动（Windows / macOS / Linux 通用）

双击「启动-Windows.bat」或「启动-Mac.command」时调用本文件；也可以直接 `python start.py`。

它做四件事：
  1 检查 Python 版本（≥3.10）
  2 首次运行时在当前目录建一个独立虚拟环境 .venv，只装运行必需的依赖（pyyaml），不动系统环境
  3 首次运行时把随包附带的演示库 data/world_offline.db 复制成运行库（含世界数据、事件、示例推演、监测动态）
  4 启动服务并自动打开浏览器 → http://127.0.0.1:8780/#run

参数：
  python start.py --port 8790     换端口
  python start.py --reset         丢弃本地改动，恢复到随包附带的演示状态
  python start.py --no-browser    不自动打开浏览器
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import venv
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / '.venv'
DATA = ROOT / 'data'
SNAP = DATA / 'world_offline.db'          # 随包附带的完整演示库（只读，不改）
RUN_DB = DATA / 'world.db'                # 运行库（首次由快照复制，之后保留你的推演）
SNAP_ORCH = DATA / 'orchestration_demo.db' # 示例推演的逐期回放帧与模型缓存（编排库）
RUN_ORCH = DATA / 'orchestration.db'
NEEDS = ['pyyaml>=6']                    # 运行推演只需要这一个第三方库；其余（openpyxl、pymongo…）只在导入原始数据 / 连生产库时用


def say(msg: str):
    try:
        print(msg, flush=True)
    except UnicodeEncodeError:            # 老版 Windows 控制台不是 UTF-8 时也不至于崩
        print(msg.encode('ascii', 'replace').decode(), flush=True)


def venv_python() -> Path:
    return VENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def ensure_env() -> Path:
    py = venv_python()
    if py.exists():
        ok = subprocess.run([str(py), '-c', 'import yaml'], capture_output=True).returncode == 0
        if ok:
            return py
    say('首次运行：创建独立运行环境 .venv（约 1 分钟，只需一次）…')
    if not py.exists():
        venv.EnvBuilder(with_pip=True, clear=False).create(VENV)
    cmd = [str(py), '-m', 'pip', 'install', '--disable-pip-version-check', '-q', *NEEDS]
    r = subprocess.run(cmd)
    if r.returncode != 0:
        say('从默认源安装失败，改用国内镜像重试…')
        r = subprocess.run(cmd + ['-i', 'https://pypi.tuna.tsinghua.edu.cn/simple'])
    if r.returncode != 0:
        say('\n依赖安装失败。请检查网络后重试，或手动执行：\n  ' + ' '.join(cmd))
        sys.exit(1)
    return py


def ensure_db(reset: bool):
    if reset:
        for p in DATA.glob('world.db*'):
            p.unlink()
        for p in DATA.glob('orchestration.db*'):
            p.unlink()
        say('已恢复到随包附带的演示状态。')
    if not RUN_DB.exists():
        if not SNAP.exists():
            say(f'缺少演示库 {SNAP}，安装包不完整。')
            sys.exit(1)
        shutil.copy(SNAP, RUN_DB)
        if SNAP_ORCH.exists():
            shutil.copy(SNAP_ORCH, RUN_ORCH)
        say('已载入演示库（世界数据 · 事件 · 4 个示例推演 · 监测动态）。')


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(('127.0.0.1', port)) != 0


def healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=1.5) as r:
            return b'"ok"' in r.read()
    except Exception:  # noqa: BLE001
        return False


def main():
    args = sys.argv[1:]
    port = int(args[args.index('--port') + 1]) if '--port' in args else int(os.getenv('WLP_PORT', '8780'))
    url = f'http://127.0.0.1:{port}/#run'
    if sys.version_info < (3, 10):
        say(f'需要 Python 3.10 或更高版本，当前是 {sys.version.split()[0]}。请到 https://www.python.org/downloads/ 安装后重试。')
        sys.exit(1)
    os.chdir(ROOT)
    if not port_free(port):
        if healthy(port):
            say(f'推演工作台已经在运行：{url}')
            if '--no-browser' not in args:
                webbrowser.open(url)
            return
        say(f'端口 {port} 被其他程序占用。换一个端口：python start.py --port 8790')
        sys.exit(1)
    py = ensure_env()
    ensure_db('--reset' in args)
    env = dict(os.environ, PYTHONIOENCODING='utf-8', PYTHONUTF8='1')
    say('\n正在启动网链世界 · 推演工作台 …（关闭这个窗口即可停止）\n')
    proc = subprocess.Popen([str(py), '-m', 'wlp', 'serve', '--port', str(port)], cwd=ROOT, env=env)

    def opener():
        for _ in range(120):
            if proc.poll() is not None:
                return
            if healthy(port):
                say(f'\n  已就绪 → {url}\n')
                if '--no-browser' not in args:
                    webbrowser.open(url)
                return
            time.sleep(0.5)
        say('服务启动较慢，请稍后手动打开：' + url)

    threading.Thread(target=opener, daemon=True).start()
    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
    if proc.returncode not in (0, None, -15, 1) and proc.returncode is not None:
        say(f'\n服务异常退出（代码 {proc.returncode}），上面是错误信息。')


if __name__ == '__main__':
    main()
