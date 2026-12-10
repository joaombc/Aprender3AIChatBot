#!/usr/bin/env bash
# Instala o Moodle AI Bot como serviço do macOS (launchd), iniciando no login.
#
# Uso:
#   ./scripts/install_launchd.sh            instala e inicia o bot
#   ./scripts/install_launchd.sh --24x7     idem e impede o Mac de dormir na tomada (caffeinate)
#   ./scripts/install_launchd.sh --uninstall  para o bot e remove o início automático
#   ./scripts/install_launchd.sh --dry-run  só mostra os plists que seriam gerados
#
# Variáveis opcionais: PYTHON (interpretador a usar), LAUNCH_AGENTS_DIR (destino dos plists).
set -euo pipefail

LABEL="com.moodle.aibot"
CAFF_LABEL="com.moodle.aibot.caffeinate"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd -P)"
PLIST_DIR="${LAUNCH_AGENTS_DIR:-${HOME}/Library/LaunchAgents}"
PLIST_FILE="${PLIST_DIR}/${LABEL}.plist"
CAFF_FILE="${PLIST_DIR}/${CAFF_LABEL}.plist"
DOMAIN="gui/$(id -u)"

MODE="install"; WITH_CAFF=0
for arg in "$@"; do
  case "$arg" in
    --24x7) WITH_CAFF=1 ;;
    --uninstall) MODE="uninstall" ;;
    --dry-run) MODE="dry-run" ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Opção desconhecida: $arg" >&2; exit 2 ;;
  esac
done

die() { echo "Erro: $*" >&2; exit 1; }

if [[ "$MODE" == "uninstall" ]]; then
  for l in "$LABEL" "$CAFF_LABEL"; do
    launchctl bootout "${DOMAIN}/${l}" 2>/dev/null || true
    rm -f "${PLIST_DIR}/${l}.plist"
  done
  echo "Bot parado e início automático removido. Os arquivos em ${ROOT_DIR} foram mantidos."
  exit 0
fi

# 1) Pastas protegidas pelo macOS (TCC): o launchd não consegue ler, e o serviço sai com código 78.
HOME_REAL="$(cd "$HOME" && pwd -P)"
for protected in Desktop Downloads Documents "Library/Mobile Documents"; do
  base="${HOME_REAL}/${protected}"
  if [[ "$ROOT_DIR" == "$base" || "$ROOT_DIR" == "$base/"* ]]; then
    die "o bot está em '${ROOT_DIR}', dentro de ~/${protected}.
O macOS não deixa serviços do launchd lerem essa pasta, e o bot sairia com código 78.
Mova o bot para fora dela e rode o instalador de lá, por exemplo:
  mv \"${ROOT_DIR}\" ~/moodle-ai-bot && ~/moodle-ai-bot/scripts/install_launchd.sh"
  fi
done

# 2) Python real: o shim do pyenv/asdf não funciona dentro do launchd.
PY_CANDIDATE="${PYTHON:-python3}"
command -v "$PY_CANDIDATE" >/dev/null 2>&1 || die "Python não encontrado ('${PY_CANDIDATE}')."
PYTHON_BIN="$("$PY_CANDIDATE" -c 'import os, sys; print(os.path.realpath(sys.executable))')"
[[ -x "$PYTHON_BIN" ]] || die "não consegui resolver o Python real (${PYTHON_BIN})."

# 3) Configuração e binário do agente.
if [[ ! -f "${ROOT_DIR}/config.json" && ! -f "${ROOT_DIR}/.env" ]]; then
  die "crie primeiro o config.json ('${PYTHON_BIN} moodle_bot.py init') ou o .env."
fi
EXTRA_PATH=""
if [[ -f "${ROOT_DIR}/config.json" ]]; then
  # Lê só backend e agent_bin (nunca imprime credenciais).
  read -r BACKEND AGENT_BIN < <("$PYTHON_BIN" -c 'import json,sys; c=json.load(open(sys.argv[1])); print(c.get("backend") or "-", c.get("agent_bin") or "-")' "${ROOT_DIR}/config.json")
  case "$BACKEND" in
    agy|claude|gemini|codex)
      BIN="$AGENT_BIN"; [[ "$BIN" == "-" ]] && BIN="$(command -v "$BACKEND" || true)"
      if [[ -n "$BIN" && -x "${BIN/#\~/$HOME}" ]]; then
        EXTRA_PATH="$(dirname "${BIN/#\~/$HOME}"):"
      else
        echo "Aviso: o CLI '${BACKEND}' não foi encontrado. Instale-o ou defina \"agent_bin\" no config.json." >&2
      fi ;;
  esac
fi
BASE_PATH="${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
case ":${BASE_PATH}:" in *":${EXTRA_PATH%:}:"*) EXTRA_PATH="" ;; esac
SERVICE_PATH="${EXTRA_PATH}${BASE_PATH}"

bot_plist() {
cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${LABEL}</string>
  <key>WorkingDirectory</key><string>${ROOT_DIR}</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>${SERVICE_PATH}</string>
  </dict>
  <key>ProgramArguments</key>
  <array>
    <string>${PYTHON_BIN}</string>
    <string>-u</string>
    <string>${ROOT_DIR}/moodle_bot.py</string>
    <string>watch</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>${ROOT_DIR}/moodle_bot.log</string>
  <key>StandardErrorPath</key><string>${ROOT_DIR}/moodle_bot.log</string>
</dict>
</plist>
EOF
}

caff_plist() {
cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>${CAFF_LABEL}</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/caffeinate</string><string>-s</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
</dict>
</plist>
EOF
}

if [[ "$MODE" == "dry-run" ]]; then
  echo "# ${PLIST_FILE}"; bot_plist
  if [[ $WITH_CAFF == 1 ]]; then echo "# ${CAFF_FILE}"; caff_plist; fi
  exit 0
fi

mkdir -p "$PLIST_DIR"
load() {  # $1 = label, $2 = arquivo
  launchctl bootout "${DOMAIN}/$1" 2>/dev/null || true
  launchctl bootstrap "$DOMAIN" "$2"
}

bot_plist > "$PLIST_FILE"
plutil -lint "$PLIST_FILE" >/dev/null
load "$LABEL" "$PLIST_FILE"

if [[ $WITH_CAFF == 1 ]]; then
  caff_plist > "$CAFF_FILE"
  plutil -lint "$CAFF_FILE" >/dev/null
  load "$CAFF_LABEL" "$CAFF_FILE"
  echo "Modo 24/7: o Mac não dorme enquanto estiver na tomada."
fi

# Confere se o serviço subiu.
sleep 3
if launchctl print "${DOMAIN}/${LABEL}" 2>/dev/null | grep -q "state = running"; then
  echo "Bot instalado e rodando (Python: ${PYTHON_BIN})."
else
  echo "Aviso: o serviço não está rodando. Veja o log: tail -n 30 \"${ROOT_DIR}/moodle_bot.log\"" >&2
fi
echo "Logs:   tail -f \"${ROOT_DIR}/moodle_bot.log\""
echo "Parar:  \"${ROOT_DIR}/scripts/install_launchd.sh\" --uninstall"
