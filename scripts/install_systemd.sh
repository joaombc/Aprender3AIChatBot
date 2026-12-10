#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
SERVICE_DIR="${HOME}/.config/systemd/user"
SERVICE_FILE="${SERVICE_DIR}/moodle-ai-bot.service"
PYTHON_BIN="$(command -v python3)"

if [[ ! -f "${ROOT_DIR}/config.json" && ! -f "${ROOT_DIR}/.env" ]]; then
  echo "Erro: crie primeiro o config.json ('python3 moodle_bot.py init') ou .env antes de instalar o servico."
  exit 1
fi

mkdir -p "${SERVICE_DIR}"

cat > "${SERVICE_FILE}" <<EOF
[Unit]
Description=Moodle AI Bot Daemon
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=${ROOT_DIR}
Environment=PATH=${HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=${PYTHON_BIN} -u ${ROOT_DIR}/moodle_bot.py watch
Restart=on-failure
RestartSec=15

[Install]
WantedBy=default.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now moodle-ai-bot.service

echo "Servico instalado e iniciado: ${SERVICE_FILE}"
echo "Comandos uteis:"
echo "  systemctl --user status moodle-ai-bot.service"
echo "  journalctl --user -u moodle-ai-bot.service -f"
echo "  systemctl --user restart moodle-ai-bot.service"
echo "  systemctl --user stop moodle-ai-bot.service"
echo ""
echo "Dica (opcional): para manter rodando mesmo apos fazer logout, execute:"
echo "  loginctl enable-linger \"\$USER\""
