#!/bin/sh
# 网链世界平台 · 一键启动（在自己的终端里双击或运行这个文件）
#
#   ./scripts/run.sh              启动服务并自动打开浏览器（Ctrl-C 停止）
#   ./scripts/run.sh --headless   不自动打开浏览器
#   ./scripts/run.sh --offline    离线模式：用 data/world_offline.db 的快照，不读原库
#
# 会自动挑选可用的 Python（托管 venv 优先），所以不需要先激活环境。
# 端口：WLP_PORT（默认 8780）。
set -e
cd "$(dirname "$0")/.."

PORT=${WLP_PORT:-8780}
MODE=${1:-}

# ---- 挑解释器：先看显式指定，再找能 import wlp 的 python，最后退回系统 python3
PY=${WLP_PYTHON:-}
if [ -z "$PY" ]; then
  for c in \
    "$HOME/.workbuddy/binaries/python/envs/default/bin/python" \
    "$(command -v python3)" \
    /usr/bin/python3; do
    [ -x "$c" ] || continue
    if "$c" -c 'import yaml, sqlite3' >/dev/null 2>&1; then PY=$c; break; fi
  done
fi
if [ -z "$PY" ]; then
  echo "找不到可用的 Python。请先执行：python3 -m pip install -r requirements.txt" >&2
  exit 1
fi
echo "解释器：$PY"

# ---- 端口被占：已是本平台就直接打开，不重复启动
if lsof -ti :"$PORT" >/dev/null 2>&1; then
  if curl -s --noproxy '*' -m 2 "http://127.0.0.1:$PORT/api/health" | grep -q '"ok"'; then
    echo "服务已在运行：http://127.0.0.1:$PORT/"
    [ "$MODE" = "--headless" ] || open "http://127.0.0.1:$PORT/" 2>/dev/null || true
    exit 0
  fi
  echo "端口 $PORT 被其他进程占用；换一个端口：WLP_PORT=8781 ./scripts/run.sh" >&2
  exit 1
fi

# ---- 离线模式：从快照起一份运行时库（不动原快照）
ARGS=""
if [ "$MODE" = "--offline" ]; then
  SNAP=data/world_offline.db
  if [ ! -f "$SNAP" ]; then
    echo "还没有离线快照。先运行：python -m wlp offline" >&2
    exit 1
  fi
  if [ ! -f data/world_offline_run.db ] || [ "$SNAP" -nt data/world_offline_run.db ]; then
    cp "$SNAP" data/world_offline_run.db
  fi
  ARGS="--db data/world_offline_run.db"
  echo "离线模式：$SNAP"
fi

# ---- 启动；后台等端口起来后开浏览器
if [ "$MODE" = "--headless" ]; then
  exec "$PY" -m wlp serve --port "$PORT" $ARGS
fi
"$PY" -m wlp serve --port "$PORT" $ARGS &
PID=$!
trap 'kill $PID 2>/dev/null' INT TERM
for i in 1 2 3 4 5 6 7 8 9 10; do
  sleep 0.5
  if curl -s --noproxy '*' -m 1 "http://127.0.0.1:$PORT/api/health" | grep -q '"ok"'; then
    open "http://127.0.0.1:$PORT/" 2>/dev/null || true
    break
  fi
done
wait $PID
