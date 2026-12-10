#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PID_FILE="${ROOT_DIR}/.moodle_bot.pid"
LOG_FILE="${ROOT_DIR}/moodle_bot.log"
PYTHON_BIN="${PYTHON_BIN:-python3}"

is_running() {
  if [[ -f "${PID_FILE}" ]]; then
    local pid
    pid="$(cat "${PID_FILE}")"
    if [[ -n "${pid}" ]] && kill -0 "${pid}" 2>/dev/null; then
      return 0
    fi
  fi
  return 1
}

cmd_start() {
  shift || true
  if is_running; then
    echo "Moodle AI Bot ja esta rodando (PID $(cat "${PID_FILE}"))."
    exit 0
  fi

  cd "${ROOT_DIR}"
  nohup "${PYTHON_BIN}" -u "${ROOT_DIR}/moodle_bot.py" watch "$@" >> "${LOG_FILE}" 2>&1 &
  local pid=$!
  echo "${pid}" > "${PID_FILE}"
  sleep 1

  if kill -0 "${pid}" 2>/dev/null; then
    echo "Moodle AI Bot iniciado em segundo plano (PID ${pid})."
    echo "Logs: ${LOG_FILE}"
  else
    rm -f "${PID_FILE}"
    echo "Falha ao iniciar o bot. Ultimas linhas do log:"
    tail -n 20 "${LOG_FILE}" || true
    exit 1
  fi
}

cmd_stop() {
  if ! is_running; then
    rm -f "${PID_FILE}"
    echo "Moodle AI Bot nao esta rodando."
    exit 0
  fi

  local pid
  pid="$(cat "${PID_FILE}")"
  kill "${pid}" 2>/dev/null || true
  for _ in {1..10}; do
    if ! kill -0 "${pid}" 2>/dev/null; then
      break
    fi
    sleep 0.5
  done
  if kill -0 "${pid}" 2>/dev/null; then
    kill -9 "${pid}" 2>/dev/null || true
  fi
  rm -f "${PID_FILE}"
  echo "Moodle AI Bot parado (PID ${pid})."
}

cmd_status() {
  if is_running; then
    echo "Moodle AI Bot: ATIVO (PID $(cat "${PID_FILE}"))"
    echo "Log: ${LOG_FILE}"
  else
    echo "Moodle AI Bot: PARADO"
    exit 1
  fi
}

cmd_logs() {
  if [[ ! -f "${LOG_FILE}" ]]; then
    echo "Arquivo de log ainda nao existe: ${LOG_FILE}"
    exit 0
  fi
  tail -n 50 -f "${LOG_FILE}"
}

case "${1:-}" in
  start)   cmd_start "$@" ;;
  stop)    cmd_stop ;;
  restart) cmd_stop; shift || true; cmd_start start "$@" ;;
  status)  cmd_status ;;
  logs)    cmd_logs ;;
  *)
    echo "Uso: $0 {start|stop|restart|status|logs} [opcoes extras do moodle_bot.py watch]"
    echo "Exemplo: $0 start --backend claude --model sonnet --allow-tools"
    exit 1
    ;;
esac
