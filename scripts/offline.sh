#!/bin/sh
# 生成（或刷新）离线快照 data/world_offline.db：
# 把当前运行状态（世界对象、已准入事件、情景、影响推演与多主体推演结果、方案、监测动态库）
# 打成一份独立的 SQLite 库。之后 ./scripts/run.sh --offline 即可在不连原库、不调模型的情况下使用。
set -e
cd "$(dirname "$0")/.."
PY=${WLP_PYTHON:-$(command -v python3)}
"$PY" -m wlp offline "$@"
echo "离线快照已生成。离线使用：./scripts/run.sh --offline"
