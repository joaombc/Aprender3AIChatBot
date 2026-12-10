#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PLIST_DIR="${HOME}/Library/LaunchAgents"
PLIST_FILE="${PLIST_DIR}/com.moodle.aibot.plist"
PYTHON_BIN="$(command -v python3)"

if [[ ! -f "${ROOT_DIR}/config.json" && ! -f "${ROOT_DIR}/.env" ]]; then
  echo "Erro: crie primeiro o config.json ('python3 moodle_bot.py init') ou .env antes de instalar o LaunchAgent."
  exit 1
fi

mkdir -p "${PLIST_DIR}"

cat > "${PLIST_FILE}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.moodle.aibot</string>
  <key>WorkingDirectory</key>
  <string>${ROOT_DIR}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key>
    <string>${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>-u</string>
    <string>${ROOT_DIR}/moodle_bot.py</string>
    <string>watch</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${ROOT_DIR}/moodle_bot.log</string>
  <key>StandardErrorPath</key>
  <string>${ROOT_DIR}/moodle_bot.log</string>
</dict>
</plist>
EOF

launchctl unload "${PLIST_FILE}" 2>/dev/null || true
launchctl load "${PLIST_FILE}"

echo "LaunchAgent instalado e iniciado: ${PLIST_FILE}"
echo "Logs: tail -f \"${ROOT_DIR}/moodle_bot.log\""
echo "Para parar: launchctl unload \"${PLIST_FILE}\""
