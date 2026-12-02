#!/bin/sh
# macOS：安装开机自启 / 登录自启的 LaunchAgent（需在自己的终端里运行，AI 工具沙箱内 launchctl 会报 I/O error）
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
PY=${WLP_PYTHON:-$(command -v python3)}
LABEL=com.wanglian.platform
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>wlp</string><string>serve</string><string>--port</string><string>8780</string></array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/wlp_serve.log</string>
  <key>StandardErrorPath</key><string>/tmp/wlp_serve.log</string>
</dict></plist>
PL
launchctl bootout gui/$(id -u)/$LABEL 2>/dev/null || true
launchctl bootstrap gui/$(id -u) "$PLIST"
echo "已安装 $PLIST，服务地址 http://127.0.0.1:8780/"
