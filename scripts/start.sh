#!/bin/sh
# 网链世界平台启动脚本。
# 在「自己的终端」里运行一次，服务就属于登录会话，不会随 AI 工具调用结束被回收。
#
#   ./scripts/start.sh           前台运行（Ctrl-C 停止；关掉终端即停）
#   ./scripts/start.sh --daemon  后台常驻，服务意外退出时自动拉起
#
# 端口：WLP_PORT（默认 8780）；解释器：WLP_PYTHON（默认 python3）
set -e
cd "$(dirname "$0")/.."
PY=${WLP_PYTHON:-python3}
PORT=${WLP_PORT:-8780}
LOG=/tmp/wlp_serve.log
if [ "$1" = "--daemon" ]; then
  nohup /bin/sh -c "while true; do \"$PY\" -m wlp serve --port $PORT >> \"$LOG\" 2>&1; sleep 2; done" \
    >/dev/null 2>&1 </dev/null &
  disown 2>/dev/null || true
  echo "已在后台启动：http://127.0.0.1:$PORT/  日志 $LOG"
  echo "停止：lsof -ti :$PORT | xargs kill，并 kill 掉本脚本的 while 循环"
else
  exec "$PY" -m wlp serve --port "$PORT"
fi
