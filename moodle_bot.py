#!/usr/bin/env python3
"""
Moodle AI Bot (Daemon + CLI)
============================
Bot local independente (somente biblioteca padrao do Python 3) que monitora o
chat pessoal ("consigo mesmo") de qualquer Moodle 4.x (como o Aprender 3) e
responde automaticamente usando o agente ou modelo de IA de sua preferencia.

Recursos:
- Polling configuravel do chat pessoal no Moodle com anti-loop ([AI])
- Upload, listagem, download e remocao na area de Arquivos Privados do Moodle
- Suporte nativo a multiplos agentes e modelos:
    * agy            (Antigravity CLI)
    * claude         (Claude Code CLI)
    * gemini         (Gemini CLI)
    * codex          (OpenAI Codex CLI)
    * ollama         (LLMs locais via Ollama)
    * anthropic-api  (API HTTP direta da Anthropic / Claude)
    * openai-api     (Qualquer API compativel com OpenAI: OpenAI, OpenRouter, Groq, LM Studio, etc.)
    * custom         (Qualquer comando CLI personalizado)
- Assistente interativo de configuracao (`python3 moodle_bot.py init`)
"""

import argparse
import getpass
import html
import http.cookiejar
import json
import mimetypes
import os
import re
import shlex
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from typing import Any, Dict, List, Optional

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
DEFAULT_ENV_FILE = os.path.join(BASE_DIR, ".env")
DEFAULT_STATE_FILE = os.path.join(BASE_DIR, ".moodle_bot_state.json")

SUPPORTED_BACKENDS = (
    "agy",
    "claude",
    "gemini",
    "codex",
    "ollama",
    "anthropic-api",
    "openai-api",
    "custom",
)

DEFAULT_CONFIG: Dict[str, Any] = {
    "moodle_url": "https://aprender3.unb.br",
    "username": "",
    "password": "",
    "author": "",
    "verify_ssl": True,
    "backend": "agy",
    "model": "",
    "agent_bin": "",
    "custom_command": "",
    "api_key": "",
    "api_base_url": "",
    "allow_tools": False,
    "workspace_dir": ".",
    "interval": 15,
    "timeout": 300,
    "prefix": "",
    "bot_tag": "[AI]",
    "history_messages": 6,
    "max_reply_chars": 4000,
    "system_prompt": (
        "Voce recebeu esta mensagem pelo chat privado do Moodle. "
        "Responda de forma clara, direta e concisa em portugues (texto simples, sem markdown pesado)."
    ),
}


def strip_html(text: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>\s*<p[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


def parse_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if val is None:
        return default
    s = str(val).strip().lower()
    if s in ("1", "true", "yes", "sim", "on", "y", "s"):
        return True
    if s in ("0", "false", "no", "nao", "off", "n"):
        return False
    return default


def load_dotenv(env_path: str = DEFAULT_ENV_FILE) -> None:
    """Carrega variaveis simples KEY=VALUE de um arquivo .env sem dependencias externas."""
    if not os.path.isfile(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            os.environ.setdefault(key, val)


# --------------------------------------------------------------------------
# Senha fora do config.json: Keychain (macOS) ou libsecret/secret-tool (Linux)
# --------------------------------------------------------------------------
def secret_service(moodle_url: str) -> str:
    host = urllib.parse.urlparse(moodle_url).netloc or moodle_url
    return f"moodle-ai-bot:{host}"


def _security_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def secret_get(moodle_url: str, username: str) -> str:
    """Senha guardada no cofre do sistema, ou "" se nao houver."""
    if not username:
        return ""
    svc = secret_service(moodle_url)
    if sys.platform == "darwin":
        cmd = ["security", "find-generic-password", "-s", svc, "-a", username, "-w"]
    elif shutil.which("secret-tool"):
        cmd = ["secret-tool", "lookup", "service", svc, "username", username]
    else:
        return ""
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return res.stdout.rstrip("\n") if res.returncode == 0 else ""


def secret_set(moodle_url: str, username: str, password: str) -> str:
    """Guarda a senha no cofre do sistema. A senha vai por stdin, nunca na linha de comando."""
    svc = secret_service(moodle_url)
    if sys.platform == "darwin":
        line = (
            f"add-generic-password -U -s {_security_quote(svc)} -a {_security_quote(username)} "
            f"-l {_security_quote('Moodle AI Bot')} -w {_security_quote(password)}\n"
        )
        res = subprocess.run(["security", "-i"], input=line, capture_output=True, text=True, timeout=30)
        where = "Keychain do macOS (Acesso as Chaves)"
    elif shutil.which("secret-tool"):
        res = subprocess.run(
            ["secret-tool", "store", "--label=Moodle AI Bot", "service", svc, "username", username],
            input=password, capture_output=True, text=True, timeout=30,
        )
        where = "cofre de senhas do sistema (libsecret)"
    else:
        raise RuntimeError("Nenhum cofre de senhas disponivel (macOS Keychain ou secret-tool).")
    if res.returncode != 0 or secret_get(moodle_url, username) != password:
        raise RuntimeError(f"Nao foi possivel guardar a senha no cofre: {res.stderr.strip() or res.returncode}")
    return where


def load_config(config_path: str = DEFAULT_CONFIG_FILE) -> Dict[str, Any]:
    """Combina padroes + config.json + variaveis de ambiente (.env / shell)."""
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(config_path)), ".env"))

    cfg = dict(DEFAULT_CONFIG)
    if os.path.isfile(config_path):
        with open(config_path, "r", encoding="utf-8") as fh:
            file_cfg = json.load(fh)
            if isinstance(file_cfg, dict):
                cfg.update(file_cfg)

    env_map = {
        "MOODLE_URL": ("moodle_url", str),
        "MOODLE_USERNAME": ("username", str),
        "MOODLE_PASSWORD": ("password", str),
        "MOODLE_AUTHOR": ("author", str),
        "MOODLE_VERIFY_SSL": ("verify_ssl", parse_bool),
        "AI_BACKEND": ("backend", str),
        "AI_MODEL": ("model", str),
        "AI_AGENT_BIN": ("agent_bin", str),
        "AI_CUSTOM_COMMAND": ("custom_command", str),
        "AI_API_KEY": ("api_key", str),
        "AI_API_BASE_URL": ("api_base_url", str),
        "AI_ALLOW_TOOLS": ("allow_tools", parse_bool),
        "AI_WORKSPACE_DIR": ("workspace_dir", str),
        "BOT_INTERVAL": ("interval", int),
        "BOT_TIMEOUT": ("timeout", int),
        "BOT_PREFIX": ("prefix", str),
        "BOT_TAG": ("bot_tag", str),
        "BOT_HISTORY_MESSAGES": ("history_messages", int),
        "BOT_MAX_REPLY_CHARS": ("max_reply_chars", int),
        "BOT_SYSTEM_PROMPT": ("system_prompt", str),
    }

    for env_key, (cfg_key, caster) in env_map.items():
        val = os.environ.get(env_key)
        if val is not None and val != "":
            cfg[cfg_key] = caster(val)

    cfg["moodle_url"] = str(cfg["moodle_url"]).rstrip("/")
    if not cfg.get("password") and cfg.get("username"):
        cfg["password"] = secret_get(cfg["moodle_url"], cfg["username"])
    cfg["verify_ssl"] = parse_bool(cfg.get("verify_ssl"), True)
    cfg["allow_tools"] = parse_bool(cfg.get("allow_tools"), False)
    cfg["interval"] = max(3, int(cfg.get("interval") or 15))
    cfg["timeout"] = max(10, int(cfg.get("timeout") or 300))
    cfg["history_messages"] = max(0, int(cfg.get("history_messages") or 0))
    cfg["max_reply_chars"] = max(500, int(cfg.get("max_reply_chars") or 4000))

    ws = str(cfg.get("workspace_dir") or ".")
    if not os.path.isabs(ws):
        ws = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(config_path)), ws))
    cfg["workspace_dir"] = ws
    return cfg


def load_state(state_file: str = DEFAULT_STATE_FILE) -> Dict[str, Any]:
    if os.path.isfile(state_file):
        try:
            with open(state_file, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            pass
    return {"last_message_id": 0}


_STATE_LOCK = threading.Lock()


def save_state(state: Dict[str, Any], state_file: str = DEFAULT_STATE_FILE) -> None:
    """Grava de forma atomica: quem le nunca ve o arquivo pela metade, nem se o Mac cair no meio."""
    with _STATE_LOCK:
        data = json.dumps(state, indent=2)
        folder = os.path.dirname(os.path.abspath(state_file))
        fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=folder)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, state_file)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise


def is_transient(exc: BaseException) -> bool:
    """Erros de rede passageiros (timeout, conexao caiu, 5xx/429) que valem nova tentativa."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code >= 500 or exc.code == 429
    if isinstance(exc, urllib.error.URLError):
        return True
    return isinstance(exc, (TimeoutError, ConnectionError, OSError))


def backoff_delay(failures: int, base: float, cap: float = 120.0) -> float:
    """Espera exponencial: base, 2*base, 4*base ... ate cap segundos."""
    return min(cap, base * (2 ** max(0, failures - 1)))


class MoodleClient:
    """Cliente HTTP puro (stdlib) para login, chat pessoal e Arquivos Privados do Moodle."""

    def __init__(self, base_url: str, username: str, password: str, verify_ssl: bool = True, author: str = ""):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.verify_ssl = verify_ssl
        self.author = author

        ssl_ctx = ssl.create_default_context()
        if not verify_ssl:
            ssl_ctx.check_hostname = False
            ssl_ctx.verify_mode = ssl.CERT_NONE

        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPSHandler(context=ssl_ctx),
            urllib.request.HTTPCookieProcessor(self.cookie_jar),
        )
        self.opener.addheaders = [
            ("User-Agent", "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
        ]

        self.sesskey: Optional[str] = None
        self.userid: Optional[int] = None
        self.conversation_id: Optional[int] = None
        self.fullname: str = author

    def connect(self) -> None:
        if not self.username or not self.password:
            raise RuntimeError(
                "Credenciais nao configuradas. Execute 'python3 moodle_bot.py init', "
                "guarde a senha com 'python3 moodle_bot.py set-password' "
                "ou defina MOODLE_USERNAME e MOODLE_PASSWORD."
            )

        login_url = f"{self.base_url}/login/index.php"
        print(f"Autenticando em {self.base_url} ...")
        login_html = self.opener.open(login_url, timeout=30).read().decode("utf-8", errors="ignore")
        m_tok = re.search(r'name="logintoken"\s+value="([^"]+)"', login_html)
        token = m_tok.group(1) if m_tok else ""

        payload = urllib.parse.urlencode(
            {
                "logintoken": token,
                "username": self.username,
                "password": self.password,
            }
        ).encode("utf-8")

        post_req = urllib.request.Request(login_url, data=payload, method="POST")
        post_resp = self.opener.open(post_req, timeout=30)
        res_url = post_resp.geturl()
        res_html = post_resp.read().decode("utf-8", errors="ignore")

        if "loginerrormessage" in res_html or "/login/index.php" in res_url:
            raise RuntimeError("Falha na autenticacao no Moodle: verifique usuario e senha.")

        dash = self.opener.open(f"{self.base_url}/my/", timeout=30).read().decode("utf-8", errors="ignore")
        m_sk = re.search(r'"sesskey":"([^"]+)"', dash)
        m_uid = re.search(r'data-userid="(\d+)"', dash) or re.search(r"/user/profile\.php\?id=(\d+)", dash)
        if not m_sk or not m_uid:
            raise RuntimeError("Nao foi possivel obter sesskey/userid apos o login no Moodle.")

        self.sesskey = m_sk.group(1)
        self.userid = int(m_uid.group(1))

        if not self.author:
            m_name = re.search(r'class="usertext[^"]*"[^>]*>([^<]+)<', dash)
            if m_name:
                self.fullname = html.unescape(m_name.group(1)).strip()

        conv = self.get_self_conversation(limit=1)
        self.conversation_id = conv["id"]
        print(f"Conectado! userid={self.userid} | self_conversation_id={self.conversation_id}")

    def ajax(self, methodname: str, args: Dict[str, Any], retry: bool = True) -> Any:
        url = f"{self.base_url}/lib/ajax/service.php?sesskey={self.sesskey}&info={methodname}"
        payload = json.dumps([{"index": 0, "methodname": methodname, "args": args}]).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        attempts = 3 if "_get_" in methodname else 1
        for attempt in range(1, attempts + 1):
            try:
                raw = self.opener.open(req, timeout=30).read().decode("utf-8", errors="ignore")
                break
            except Exception as exc:
                if attempt == attempts or not is_transient(exc):
                    raise
                time.sleep(attempt * 2)

        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            if retry:
                self.connect()
                return self.ajax(methodname, args, retry=False)
            raise RuntimeError(f"Resposta inesperada (nao-JSON) do Moodle em {methodname}.")

        if isinstance(parsed, list) and parsed and parsed[0].get("error"):
            err = parsed[0].get("exception", {})
            if retry and err.get("errorcode") in ("invalidsesskey", "servicerequireslogin", "requireloginerror"):
                self.connect()
                return self.ajax(methodname, args, retry=False)
            raise RuntimeError(f"Moodle AJAX error ({methodname}): {err}")
        return parsed[0]["data"]

    def get_self_conversation(self, limit: int = 10) -> Dict[str, Any]:
        return self.ajax(
            "core_message_get_self_conversation",
            {
                "userid": self.userid,
                "messageoffset": 0,
                "messagelimit": limit,
                "newestmessagesfirst": True,
            },
        )

    def get_messages(self, limit: int = 10) -> List[Dict[str, Any]]:
        conv = self.get_self_conversation(limit=limit)
        self.conversation_id = conv["id"]
        msgs = conv.get("messages", [])
        return sorted(msgs, key=lambda m: int(m["id"]))

    def send_message(self, text: str) -> Any:
        if not self.conversation_id:
            self.get_self_conversation(limit=1)
        return self.ajax(
            "core_message_send_messages_to_conversation",
            {
                "conversationid": self.conversation_id,
                "messages": [{"text": text}],
            },
        )

    def _get_private_files_context(self) -> Dict[str, Any]:
        pf_html = self.opener.open(f"{self.base_url}/user/files.php", timeout=30).read().decode("utf-8", errors="ignore")
        m_sk = re.search(r'"sesskey":"([^"]+)"', pf_html)
        m_item = re.search(r'"itemid":(\d+)', pf_html) or re.search(r'name="files_filemanager"[^>]*value="(\d+)"', pf_html)
        m_client = re.search(r'"client_id":"([^"]+)"', pf_html)
        m_ctx = re.search(r'"contextid":(\d+)', pf_html)
        m_repo = re.search(r'\{[^{}]*"id":"?(\d+)"?[^{}]*"type":"upload"[^{}]*\}', pf_html)
        if m_sk:
            self.sesskey = m_sk.group(1)
        if not m_item:
            raise RuntimeError("Nao foi possivel localizar o itemid de Arquivos Privados.")
        return {
            "itemid": int(m_item.group(1)),
            "client_id": m_client.group(1) if m_client else "",
            "ctx_id": int(m_ctx.group(1)) if m_ctx else 0,
            "upload_repo_id": int(m_repo.group(1)) if m_repo else 4,
        }

    def _list_draft_files(self, itemid: int, filepath: str = "/") -> List[Dict[str, Any]]:
        data = urllib.parse.urlencode(
            {
                "sesskey": self.sesskey,
                "action": "list",
                "itemid": itemid,
                "filepath": filepath,
            }
        ).encode("utf-8")
        req = urllib.request.Request(f"{self.base_url}/repository/draftfiles_ajax.php?action=list", data=data)
        raw = self.opener.open(req, timeout=30).read().decode("utf-8", errors="ignore")
        parsed = json.loads(raw)
        return parsed.get("list", [])

    def _save_private_files_draft(self, itemid: int) -> None:
        # Moodle 4.x usa DynamicForm (core_form_dynamic_form); fallback para POST tradicional.
        formdata = urllib.parse.urlencode(
            {
                "sesskey": self.sesskey,
                "_qf__core_user_form_private_files": "1",
                "files_filemanager": str(itemid),
                "submitbutton": "Save changes",
            }
        )
        try:
            res = self.ajax(
                "core_form_dynamic_form",
                {
                    "form": "core_user\\form\\private_files",
                    "formdata": formdata,
                },
            )
            if res.get("submitted"):
                return
        except Exception:
            pass

        req = urllib.request.Request(f"{self.base_url}/user/files.php", data=formdata.encode("utf-8"), method="POST")
        self.opener.open(req, timeout=30).read()

    def list_private_files(self, filepath: str = "/") -> List[Dict[str, Any]]:
        ctx = self._get_private_files_context()
        return self._list_draft_files(ctx["itemid"], filepath=filepath)

    def download_private_file(self, filename: str, dest_dir: str = ".") -> str:
        files = self.list_private_files("/")
        target = next((f for f in files if f.get("fullname") == filename or f.get("filename") == filename), None)
        if not target or not target.get("url"):
            raise FileNotFoundError(f"Arquivo '{filename}' nao encontrado em Arquivos Privados.")
        os.makedirs(dest_dir, exist_ok=True)
        out_path = os.path.join(dest_dir, os.path.basename(filename))
        with self.opener.open(target["url"], timeout=60) as r, open(out_path, "wb") as f:
            f.write(r.read())
        return out_path

    def upload_private_file(self, local_path: str, savepath: str = "/", overwrite: bool = True) -> Dict[str, Any]:
        if not os.path.isfile(local_path):
            raise FileNotFoundError(f"Arquivo local nao encontrado: {local_path}")
        filename = os.path.basename(local_path)
        ctx = self._get_private_files_context()
        itemid = ctx["itemid"]

        if overwrite:
            existing = self._list_draft_files(itemid, filepath=savepath)
            if any((f.get("fullname") == filename or f.get("filename") == filename) for f in existing):
                del_data = urllib.parse.urlencode(
                    {
                        "sesskey": self.sesskey,
                        "action": "delete",
                        "itemid": itemid,
                        "filepath": savepath,
                        "filename": filename,
                    }
                ).encode("utf-8")
                del_req = urllib.request.Request(
                    f"{self.base_url}/repository/draftfiles_ajax.php?action=delete", data=del_data
                )
                self.opener.open(del_req, timeout=30).read()

        boundary = f"----MoodleBotBoundary{uuid.uuid4().hex}"
        mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        fields = {
            "sesskey": self.sesskey,
            "repo_id": str(ctx["upload_repo_id"]),
            "itemid": str(itemid),
            "env": "filemanager",
            "author": self.fullname or self.username,
            "savepath": savepath,
            "title": filename,
            "ctx_id": str(ctx["ctx_id"]),
            "client_id": ctx["client_id"],
            "license": "unknown",
        }
        parts: List[bytes] = []
        for k, v in fields.items():
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
                    f"{v}\r\n"
                ).encode("utf-8")
            )
        with open(local_path, "rb") as fh:
            file_bytes = fh.read()
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="repo_upload_file"; filename="{filename}"\r\n'
                f"Content-Type: {mime_type}\r\n\r\n"
            ).encode("utf-8")
            + file_bytes
            + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(parts)

        upload_req = urllib.request.Request(
            f"{self.base_url}/repository/repository_ajax.php?action=upload",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        raw = self.opener.open(upload_req, timeout=120).read().decode("utf-8", errors="ignore")
        parsed = json.loads(raw)
        if parsed.get("error"):
            raise RuntimeError(f"Erro ao enviar arquivo para o Moodle: {parsed}")

        self._save_private_files_draft(itemid)
        return parsed

    def delete_private_file(self, filename: str, filepath: str = "/") -> bool:
        ctx = self._get_private_files_context()
        itemid = ctx["itemid"]
        del_data = urllib.parse.urlencode(
            {
                "sesskey": self.sesskey,
                "action": "delete",
                "itemid": itemid,
                "filepath": filepath,
                "filename": filename,
            }
        ).encode("utf-8")
        req = urllib.request.Request(f"{self.base_url}/repository/draftfiles_ajax.php?action=delete", data=del_data)
        self.opener.open(req, timeout=30).read()
        self._save_private_files_draft(itemid)
        return True


def expand_placeholders(text: str, cfg: Dict[str, Any]) -> str:
    """Troca {python}, {bot} e {workspace} pelos caminhos desta maquina.

    Usa replace (e nao str.format) para nao quebrar chaves de SQL/JSON no prompt.
    """
    values = {
        "{python}": sys.executable or "python3",
        "{bot}": os.path.abspath(__file__),
        "{workspace}": os.path.abspath(cfg.get("workspace_dir") or "."),
    }
    for key, val in values.items():
        text = text.replace(key, val)
    return text


def build_prompt(query: str, cfg: Dict[str, Any], history: Optional[List[Dict[str, Any]]] = None) -> str:
    """Monta o prompt completo com instrucoes do sistema, comandos do bridge e historico recente."""
    parts = [expand_placeholders(cfg["system_prompt"], cfg)]

    if cfg.get("allow_tools") and cfg["backend"] in ("agy", "claude", "gemini", "codex", "custom"):
        bot_script = os.path.abspath(__file__)
        py = sys.executable or "python3"
        parts.append(
            f"Voce esta rodando localmente na pasta '{cfg['workspace_dir']}' com acesso a arquivos e terminal.\n"
            "Comandos uteis disponiveis para interagir com os Arquivos Privados do Moodle:\n"
            f'- Enviar arquivo: "{py}" "{bot_script}" upload "<caminho_do_arquivo>"\n'
            f'- Listar arquivos: "{py}" "{bot_script}" files\n'
            f'- Baixar arquivo: "{py}" "{bot_script}" download "<nome>" --dest .'
        )

    hist_limit = int(cfg.get("history_messages") or 0)
    if history and hist_limit > 0:
        recent_lines = []
        for m in history[-hist_limit:]:
            t = strip_html(m.get("text", ""))
            if t:
                recent_lines.append(f"- {t[:400]}")
        if recent_lines:
            parts.append("Historico recente do chat (mais antigo -> mais recente):\n" + "\n".join(recent_lines))

    parts.append(f"Mensagem atual do usuario: {query}")
    return "\n\n".join(parts)


def _resolve_binary(name: str, configured: str = "") -> str:
    if configured:
        expanded = os.path.expanduser(configured)
        if os.path.isfile(expanded):
            return expanded
        found = shutil.which(configured)
        if found:
            return found
        raise FileNotFoundError(f"Binario configurado nao encontrado: {configured}")

    found = shutil.which(name)
    if found:
        return found

    for candidate in (
        os.path.expanduser(f"~/.local/bin/{name}"),
        f"/usr/local/bin/{name}",
        f"/opt/homebrew/bin/{name}",
    ):
        if os.path.isfile(candidate):
            return candidate

    raise FileNotFoundError(
        f"Executavel '{name}' nao encontrado no PATH. "
        "Instale o CLI correspondente ou informe 'agent_bin' no config.json."
    )


def _call_openai_compatible_api(prompt: str, cfg: Dict[str, Any]) -> str:
    api_key = cfg.get("api_key") or os.environ.get("OPENAI_API_KEY") or ""
    base_url = (cfg.get("api_base_url") or "https://api.openai.com/v1").rstrip("/")
    model = cfg.get("model") or "gpt-4o-mini"

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    payload = json.dumps(
        {
            "model": model,
            "messages": [
                {"role": "system", "content": cfg["system_prompt"]},
                {"role": "user", "content": prompt},
            ],
        }
    ).encode("utf-8")

    req = urllib.request.Request(f"{base_url}/chat/completions", data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=cfg["timeout"]) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        return data["choices"][0]["message"]["content"].strip()
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")[:300]
        return f"Erro HTTP {e.code} na API OpenAI-compatible: {err_body}"
    except Exception as e:
        return f"Erro ao chamar API OpenAI-compatible: {e}"


def _call_anthropic_api(prompt: str, cfg: Dict[str, Any]) -> str:
    api_key = cfg.get("api_key") or os.environ.get("ANTHROPIC_API_KEY") or ""
    if not api_key:
        return "Erro: defina 'api_key' no config.json ou a variavel ANTHROPIC_API_KEY."

    base_url = (cfg.get("api_base_url") or "https://api.anthropic.com").rstrip("/")
    model = cfg.get("model") or "claude-sonnet-4-20250514"

    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    payload = json.dumps(
        {
            "model": model,
            "max_tokens": 2048,
            "system": cfg["system_prompt"],
            "messages": [{"role": "user", "content": prompt}],
        }
    ).encode("utf-8")

    req = urllib.request.Request(f"{base_url}/v1/messages", data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=cfg["timeout"]) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        blocks = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        return "\n".join(blocks).strip() or "(sem resposta da API Anthropic)"
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")[:300]
        return f"Erro HTTP {e.code} na API Anthropic: {err_body}"
    except Exception as e:
        return f"Erro ao chamar API Anthropic: {e}"


def run_agent(query: str, cfg: Dict[str, Any], history: Optional[List[Dict[str, Any]]] = None) -> str:
    """Despacha a mensagem para o agente/modelo configurado."""
    backend = cfg["backend"].strip().lower()
    model = (cfg.get("model") or "").strip()
    allow_tools = bool(cfg.get("allow_tools"))
    timeout = int(cfg.get("timeout") or 300)
    full_prompt = build_prompt(query, cfg, history=history)

    if backend == "openai-api":
        return _call_openai_compatible_api(full_prompt, cfg)
    if backend == "anthropic-api":
        return _call_anthropic_api(full_prompt, cfg)

    stdin_text: Optional[str] = None
    try:
        if backend == "agy":
            binary = _resolve_binary("agy", cfg.get("agent_bin", ""))
            cmd = [binary]
            if allow_tools:
                cmd.append("--dangerously-skip-permissions")
            if model:
                cmd.extend(["--model", model])
            cmd.extend(["-p", full_prompt, "--output-format", "text"])

        elif backend == "claude":
            binary = _resolve_binary("claude", cfg.get("agent_bin", ""))
            cmd = [binary]
            if allow_tools:
                cmd.append("--dangerously-skip-permissions")
            if model:
                cmd.extend(["--model", model])
            cmd.extend(["-p", full_prompt, "--output-format", "text"])

        elif backend == "gemini":
            binary = _resolve_binary("gemini", cfg.get("agent_bin", ""))
            cmd = [binary]
            if allow_tools:
                cmd.append("--yolo")
            if model:
                cmd.extend(["-m", model])
            cmd.extend(["-p", full_prompt])

        elif backend == "codex":
            binary = _resolve_binary("codex", cfg.get("agent_bin", ""))
            cmd = [binary, "exec"]
            if allow_tools:
                cmd.append("--full-auto")
            if model:
                cmd.extend(["-m", model])
            cmd.append(full_prompt)

        elif backend == "ollama":
            binary = _resolve_binary("ollama", cfg.get("agent_bin", ""))
            ollama_model = model or "llama3.2"
            cmd = [binary, "run", ollama_model]
            stdin_text = full_prompt

        elif backend == "custom":
            template = (cfg.get("custom_command") or "").strip()
            if not template:
                return "Erro: backend 'custom' requer 'custom_command' no config.json."
            tokens = shlex.split(template)
            has_placeholder = any("{prompt}" in t for t in tokens)
            cmd = [t.replace("{prompt}", full_prompt).replace("{model}", model) for t in tokens]
            if not has_placeholder:
                stdin_text = full_prompt

        else:
            return f"Backend desconhecido: '{backend}'. Opcoes: {', '.join(SUPPORTED_BACKENDS)}"

    except FileNotFoundError as exc:
        return f"Erro de configuracao ({backend}): {exc}"

    try:
        proc = subprocess.run(
            cmd,
            cwd=cfg["workspace_dir"],
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return f"Erro ao executar {backend}: tempo limite excedido ({timeout}s)."
    except Exception as exc:
        return f"Erro ao executar {backend}: {exc}"

    out = (proc.stdout or "").strip()
    if not out and proc.stderr:
        out = f"Erro ao executar {backend}: {proc.stderr.strip()[:400]}"
    return out or "(sem resposta do agente)"


def split_chunks(text: str, max_len: int) -> List[str]:
    if len(text) <= max_len:
        return [text]
    chunks: List[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= max_len:
            chunks.append(remaining)
            break
        cut = remaining.rfind("\n", 0, max_len)
        if cut < max_len // 2:
            cut = remaining.rfind(" ", 0, max_len)
        if cut <= 0:
            cut = max_len
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip()
    return chunks


# --------------------------------------------------------------------------
# Arquivos citados na mensagem (issue #1)
# --------------------------------------------------------------------------
_FOREIGN_PATH_RE = re.compile(r"(?:\b[A-Za-z]:\\[^\s]+|(?<![\w.])/(?:Users|home)/[^\s]+)")


def _norm(text: str) -> str:
    return text.lower().replace("\\", "/")


def find_cited_files(query: str, files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Arquivos privados cujo nome (com ou sem extensao) aparece na mensagem."""
    q = _norm(query)
    found = []
    for f in files:
        name = f.get("fullname") or f.get("filename") or ""
        if not name or f.get("type") == "folder":
            continue
        stem = os.path.splitext(name)[0]
        if name.lower() in q or (len(stem) >= 4 and stem.lower() in q):
            found.append(f)
    return found


def foreign_paths(query: str) -> List[str]:
    """Caminhos citados que nao existem nesta maquina (ex.: C:\\Users\\... de outro PC)."""
    out = []
    for m in _FOREIGN_PATH_RE.findall(query):
        path = m.rstrip(".,;:)\"'")
        if not os.path.exists(path):
            out.append(path)
    return out


def _safe_extract(zip_path: str, dest: str) -> None:
    dest_abs = os.path.realpath(dest)
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            target = os.path.realpath(os.path.join(dest_abs, member.filename))
            if target != dest_abs and not target.startswith(dest_abs + os.sep):
                raise ValueError(f"Caminho invalido dentro do zip: {member.filename}")
        zf.extractall(dest_abs)


def fetch_cited_files(client: "MoodleClient", query: str, workspace: str) -> List[str]:
    """Baixa para o workspace os arquivos privados citados; descompacta .zip. Retorna caminhos locais."""
    files = client.list_private_files("/")
    local = []
    for f in find_cited_files(query, files):
        name = f.get("fullname") or f.get("filename")
        path = client.download_private_file(name, dest_dir=workspace)
        if name.lower().endswith(".zip"):
            out_dir = os.path.join(workspace, os.path.splitext(os.path.basename(name))[0])
            os.makedirs(out_dir, exist_ok=True)
            _safe_extract(path, out_dir)
            local.append(out_dir)
        else:
            local.append(path)
    return local


UPLOAD_HELP = (
    "Nao consigo abrir {paths} porque esse caminho esta em outro computador, e nao achei "
    "um arquivo com esse nome nos seus Arquivos Privados. Para eu resolver: compacte a pasta "
    "(.zip), envie em Aprender 3 > Arquivos privados, clique em Salvar mudancas e me mande "
    "de novo a mensagem citando o nome do arquivo."
)


def cmd_init(config_path: str) -> None:
    print("=== Configuracao Inicial do Moodle AI Bot ===\n")
    existing = load_config(config_path) if os.path.isfile(config_path) else dict(DEFAULT_CONFIG)

    moodle_url = input(f"URL do Moodle [{existing['moodle_url']}]: ").strip() or existing["moodle_url"]
    username = input(f"Usuario/Matricula do Moodle [{existing.get('username', '')}]: ").strip() or existing.get("username", "")
    password = getpass.getpass("Senha do Moodle (nao aparece ao digitar): ").strip() or existing.get("password", "")
    author = input(f"Seu nome (opcional, para metadados de upload) [{existing.get('author', '')}]: ").strip() or existing.get("author", "")

    print(f"\nBackends disponiveis: {', '.join(SUPPORTED_BACKENDS)}")
    backend = input(f"Backend de IA [{existing['backend']}]: ").strip().lower() or existing["backend"]
    if backend not in SUPPORTED_BACKENDS:
        print(f"Aviso: '{backend}' nao reconhecido; usando 'agy'.")
        backend = "agy"

    model = input(f"Modelo (deixe vazio para usar o padrao do agente) [{existing.get('model', '')}]: ").strip()
    api_key = ""
    api_base_url = ""
    custom_command = ""

    if backend in ("openai-api", "anthropic-api"):
        api_key = getpass.getpass("API Key (ou deixe vazio para usar variavel de ambiente): ").strip()
        default_base = "https://api.openai.com/v1" if backend == "openai-api" else "https://api.anthropic.com"
        api_base_url = input(f"Base URL da API [{default_base}]: ").strip() or default_base
    elif backend == "custom":
        custom_command = input("Comando customizado (use {prompt} ou leia via stdin): ").strip()

    allow_tools_in = input("Permitir que o agente execute comandos e crie arquivos localmente? (s/N): ").strip().lower()
    allow_tools = allow_tools_in in ("s", "sim", "y", "yes")

    prefix = input(f"Prefixo obrigatorio no chat (ex: !ia, vazio = qualquer msg) [{existing.get('prefix', '')}]: ").strip()
    interval_raw = input(f"Intervalo de polling em segundos [{existing['interval']}]: ").strip()
    interval = int(interval_raw) if interval_raw.isdigit() else int(existing["interval"])

    new_cfg = dict(DEFAULT_CONFIG)
    new_cfg.update(
        {
            "moodle_url": moodle_url.rstrip("/"),
            "username": username,
            "password": password,
            "author": author,
            "backend": backend,
            "model": model,
            "api_key": api_key,
            "api_base_url": api_base_url,
            "custom_command": custom_command,
            "allow_tools": allow_tools,
            "prefix": prefix,
            "interval": max(3, interval),
        }
    )

    if password and (sys.platform == "darwin" or shutil.which("secret-tool")):
        use_vault = input("Guardar a senha no cofre do sistema (Keychain) em vez do config.json? (S/n): ").strip().lower()
        if use_vault in ("", "s", "sim", "y", "yes"):
            try:
                print(f"Senha guardada no {secret_set(new_cfg['moodle_url'], username, password)}.")
                new_cfg["password"] = ""
            except Exception as exc:
                print(f"Aviso: {exc}. A senha ficara no config.json.")

    with open(config_path, "w", encoding="utf-8") as fh:
        json.dump(new_cfg, fh, indent=2, ensure_ascii=False)
    try:
        os.chmod(config_path, 0o600)
    except OSError:
        pass

    print(f"\nConfiguracao salva em: {config_path} (permissao 600)")
    print("Teste a conexao com: python3 moodle_bot.py status")
    print("Inicie o daemon com: python3 moodle_bot.py watch")


def cmd_set_password(config_path: str, from_config: bool) -> None:
    """Guarda a senha do Moodle no cofre do sistema e tira do config.json."""
    file_cfg: Dict[str, Any] = {}
    if os.path.isfile(config_path):
        with open(config_path, "r", encoding="utf-8") as fh:
            file_cfg = json.load(fh)
    cfg = load_config(config_path)
    if not cfg.get("username"):
        raise SystemExit("Defina 'username' no config.json antes.")
    if from_config:
        password = file_cfg.get("password") or ""
        if not password:
            raise SystemExit("O config.json nao tem senha para mover.")
    else:
        password = getpass.getpass("Senha do Moodle (nao aparece ao digitar): ")
        if not password or password != getpass.getpass("Repita a senha: "):
            raise SystemExit("As senhas nao conferem (ou estao vazias). Nada foi alterado.")
    where = secret_set(cfg["moodle_url"], cfg["username"], password)
    if file_cfg.get("password"):
        file_cfg["password"] = ""
        tmp = config_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(file_cfg, fh, indent=2, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, config_path)
        print("Senha removida do config.json.")
    print(f"Senha guardada no {where} (servico '{secret_service(cfg['moodle_url'])}', conta '{cfg['username']}').")


def cmd_status(client: MoodleClient, cfg: Dict[str, Any]) -> None:
    msgs = client.get_messages(limit=5)
    files = client.list_private_files("/")
    print(f"Moodle: {cfg['moodle_url']}")
    print(f"Backend: {cfg['backend']} | Modelo: {cfg.get('model') or '(padrao)'} | allow_tools={cfg['allow_tools']}")
    print(f"\nUltimas mensagens no chat pessoal ({len(msgs)}):")
    for m in msgs:
        print(f"  [{m['id']}] {strip_html(m.get('text', ''))}")
    print(f"\nArquivos privados ({len(files)}):")
    for f in files:
        kind = "DIR " if f.get("type") == "folder" else "FILE"
        print(f"  [{kind}] {f.get('fullname') or f.get('filename')} ({f.get('size', 0)} bytes)")


QUICK_COMMANDS = ("/ajuda", "/help", "/status", "/arquivos", "/files", "/recarregar", "/reload")


def cmd_watch(
    client: MoodleClient,
    cfg: Dict[str, Any],
    state_file: str,
    stop: Optional[threading.Event] = None,
    config_path: Optional[str] = None,
    overrides: Optional[Dict[str, Any]] = None,
) -> None:
    """Loop do daemon.

    `stop` permite encerrar de fora (testes). Com `config_path`, o config.json e
    recarregado entre um pedido e outro quando muda, com SIGHUP ou com /recarregar;
    `overrides` (opcoes da linha de comando) continuam valendo depois de recarregar.
    """
    stop = stop or threading.Event()
    overrides = dict(overrides or {})
    reload_flag = threading.Event()

    def _handle_hup(_signum, _frame):
        reload_flag.set()

    def _handle_stop(signum, _frame):
        print(f"\nSinal {signum} recebido. Encerrando daemon...")
        stop.set()

    try:
        signal.signal(signal.SIGTERM, _handle_stop)
        signal.signal(signal.SIGINT, _handle_stop)
        if hasattr(signal, "SIGHUP"):
            signal.signal(signal.SIGHUP, _handle_hup)
    except ValueError:
        pass  # fora da thread principal (testes): encerra via `stop`

    os.makedirs(cfg.get("workspace_dir") or ".", exist_ok=True)
    state = load_state(state_file)
    msgs = client.get_messages(limit=10)
    if state["last_message_id"] == 0 and msgs:
        state["last_message_id"] = int(msgs[-1]["id"])
        save_state(state, state_file)
        print(f"Inicializado no last_message_id={state['last_message_id']} (ignorando historico antigo).")

    started_at = time.time()
    interval, prefix = cfg["interval"], cfg["prefix"]

    print(
        f"Monitorando chat pessoal (conv={client.conversation_id}) a cada {interval}s "
        f"| backend={cfg['backend']} | model={cfg.get('model') or '(padrao)'} "
        f"| allow_tools={cfg['allow_tools']} | timeout={cfg['timeout']}s "
        f"| prefix='{prefix or '(qualquer mensagem)'}'"
    )

    import queue as _queue

    lock = threading.Lock()
    work: "_queue.Queue" = _queue.Queue()
    state.setdefault("pending", [])

    def _send(text: str, tries: int = 5) -> None:
        for i, chunk in enumerate(split_chunks(text, cfg["max_reply_chars"])):
            tag = cfg["bot_tag"]
            body = f"{tag} {chunk}" if i == 0 else f"{tag} (cont.) {chunk}"
            for attempt in range(1, tries + 1):
                try:
                    with lock:
                        client.send_message(body)
                    break
                except Exception as exc:
                    if attempt == tries or not is_transient(exc):
                        raise
                    wait = backoff_delay(attempt, 2.0, 30.0)
                    print(f"[AVISO] Falha ao enviar ({exc}); nova tentativa {attempt + 1}/{tries} em {wait:.0f}s")
                    time.sleep(wait)

    def _query_of(m: Dict[str, Any]) -> Optional[str]:
        text = strip_html(m.get("text", ""))
        prefix = cfg["prefix"]
        if not text or text.startswith(cfg["bot_tag"]):
            return None
        if prefix:
            if not text.startswith(prefix):
                return None
            text = text[len(prefix):].strip()
        return text or None

    # Retoma mensagens que ficaram pendentes (ex.: bot reiniciado no meio de um trabalho).
    if state["pending"]:
        with lock:
            recent = client.get_messages(limit=50)
        by_id = {int(m["id"]): (i, m) for i, m in enumerate(recent)}
        for pid in list(state["pending"]):
            if pid in by_id:
                i, m = by_id[pid]
                q = _query_of(m)
                if q:
                    work.put((pid, q, recent[:i]))
                    print(f"[RETOMANDO {pid}] {q[:80]}")
                    continue
            state["pending"].remove(pid)
        save_state(state, state_file)

    def _poller() -> None:
        failures = 0
        while not stop.is_set():
            try:
                with lock:
                    msgs = client.get_messages(limit=50)
                for idx, m in enumerate(msgs):
                    mid = int(m["id"])
                    if mid <= state["last_message_id"]:
                        continue
                    state["last_message_id"] = mid
                    q = _query_of(m)
                    if q:
                        state["pending"].append(mid)
                    save_state(state, state_file)
                    if not q:
                        continue
                    print(f"[NOVA MSG {mid}] {q}")
                    ahead = work.qsize() + (1 if busy["on"] else 0)
                    work.put((mid, q, msgs[:idx]))
                    if q.lower() not in QUICK_COMMANDS:
                        fila = "Vou comecar agora." if ahead == 0 else f"Tem {ahead} pedido(s) na sua frente; respondo em ordem."
                        _send(f"Recebi sua mensagem e ja estou nela. {fila} Te aviso aqui quando terminar.")
                if failures:
                    print(f"[OK] Conexao restabelecida apos {failures} falha(s) seguida(s).")
                failures = 0
                delay = cfg["interval"]
            except Exception as exc:
                failures += 1
                delay = backoff_delay(failures, cfg["interval"])
                print(f"[AVISO] Falha {failures} seguida(s) no polling: {exc} | nova tentativa em {delay:.0f}s")
                if failures % 3 == 0:
                    try:
                        with lock:
                            client.connect()
                    except Exception as exc2:
                        print(f"[AVISO] Relogin falhou: {exc2}")
            stop.wait(delay)

    busy = {"on": False}
    threading.Thread(target=_poller, daemon=True).start()

    def _config_mtime() -> float:
        try:
            return os.path.getmtime(config_path) if config_path else 0.0
        except OSError:
            return 0.0

    seen_mtime = {"v": _config_mtime(), "checked": time.time()}

    def _reload(reason: str) -> str:
        """Le o config.json de novo. Se der erro, mantem a configuracao atual."""
        seen_mtime["v"] = _config_mtime()
        try:
            new = load_config(config_path)
        except Exception as exc:
            msg = f"Nao recarreguei o config.json ({exc}); continuo com a configuracao anterior."
            print(f"[CONFIG] {msg}")
            return msg
        new.update(overrides)
        relogin = any(new.get(k) != cfg.get(k) for k in ("moodle_url", "username", "password", "verify_ssl"))
        changed = sorted(k for k in set(new) | set(cfg) if new.get(k) != cfg.get(k))  # so nomes, nunca valores
        cfg.clear()
        cfg.update(new)
        os.makedirs(cfg.get("workspace_dir") or ".", exist_ok=True)
        if relogin:
            with lock:
                client.base_url = cfg["moodle_url"]
                client.username, client.password = cfg["username"], cfg["password"]
                client.connect()
        resumo = ", ".join(changed) if changed else "nada mudou"
        print(f"[CONFIG] Recarregado ({reason}): {resumo}")
        return (
            f"Configuracao recarregada. Mudou: {resumo}. Backend: {cfg['backend']} | "
            f"Modelo: {cfg.get('model') or '(padrao)'} | timeout: {cfg['timeout']}s"
        )

    def _maybe_reload() -> None:
        if not config_path:
            return
        if reload_flag.is_set():
            reload_flag.clear()
            _reload("SIGHUP")
            return
        now = time.time()
        if now - seen_mtime["checked"] >= 2:
            seen_mtime["checked"] = now
            if _config_mtime() != seen_mtime["v"]:
                _reload("config.json alterado")

    while not stop.is_set():
        try:
            _maybe_reload()
        except Exception as exc:
            print(f"[CONFIG] Falha ao recarregar: {exc}")
        try:
            mid, query, history = work.get(timeout=0.2)
        except _queue.Empty:
            continue
        busy["on"] = True
        t0 = time.time()
        try:
            q_low = query.lower()
            if q_low in ("/ajuda", "/help"):
                reply = (
                    "Comandos disponiveis no Moodle AI Bot:\n"
                    "- /arquivos ou /files: lista seus Arquivos Privados no Moodle\n"
                    "- /status: mostra backend, modelo e tempo ativo do daemon\n"
                    "- /recarregar: le o config.json de novo sem reiniciar\n"
                    "- /ajuda ou /help: exibe esta ajuda\n"
                    "- Qualquer outra mensagem: enviada ao agente de IA configurado."
                )
            elif q_low in ("/recarregar", "/reload"):
                reply = _reload("/recarregar") if config_path else "Recarregar so funciona com o daemon iniciado por config.json."
            elif q_low == "/status":
                uptime_min = int((time.time() - started_at) // 60)
                reply = (
                    f"Daemon ativo ha {uptime_min} min. Pedidos na fila: {work.qsize()}.\n"
                    f"Backend: {cfg['backend']} | Modelo: {cfg.get('model') or '(padrao)'}\n"
                    f"Ferramentas locais (allow_tools): {cfg['allow_tools']}"
                )
            elif q_low in ("/arquivos", "/files"):
                with lock:
                    files = client.list_private_files("/")
                if not files:
                    reply = "Sua area de Arquivos Privados esta vazia."
                else:
                    lines = [f"- {f.get('fullname') or f.get('filename')} ({f.get('size', 0)} B)" for f in files]
                    reply = "Arquivos privados no Moodle:\n" + "\n".join(lines)
            else:
                with lock:
                    baixados = fetch_cited_files(client, query, cfg["workspace_dir"])
                faltando = foreign_paths(query) if not baixados else []
                if faltando and len(query) < 500:
                    reply = UPLOAD_HELP.format(paths=", ".join(faltando))
                    _send(reply)
                    print(f"[SEM ARQUIVO] {reply[:140]}")
                    if mid in state["pending"]:
                        state["pending"].remove(mid)
                    save_state(state, state_file)
                    continue
                if baixados:
                    print(f"[BAIXADOS] {baixados}")
                    rel = [os.path.relpath(b, cfg["workspace_dir"]) for b in baixados]
                    query += (
                        "\n\n[Arquivos citados ja baixados dos Arquivos Privados para a pasta atual: "
                        + ", ".join("./" + r for r in rel)
                        + ". Use estes arquivos; se a mensagem citar um caminho de outro computador, ele corresponde a eles.]"
                    )
                reply = run_agent(query, cfg, history=history)
                mins = max(1, round((time.time() - t0) / 60))
                reply = f"TERMINEI (levou ~{mins} min). {reply}"
            if stop.is_set():
                break  # encerrando: deixa o pedido pendente para retomar depois
            _send(reply)
            print(f"[RESPONDIDO] {reply[:140]}")
            if mid in state["pending"]:
                state["pending"].remove(mid)
            save_state(state, state_file)
        except Exception as exc:
            print(f"[AVISO] Erro ao processar {mid}: {exc}")
            try:
                _send(f"Deu erro ao processar sua mensagem: {exc}")
            except Exception:
                pass
            if mid in state["pending"]:
                state["pending"].remove(mid)
            save_state(state, state_file)
        finally:
            busy["on"] = False

    print("Monitor encerrado.")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Daemon e CLI de chatbot de IA para chat pessoal e Arquivos Privados do Moodle."
    )
    parser.add_argument("--config", default=DEFAULT_CONFIG_FILE, help="Caminho para o arquivo config.json.")
    parser.add_argument("--state", default=DEFAULT_STATE_FILE, help="Caminho para o arquivo de estado.")

    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="Assistente interativo para criar o config.json.")
    p_pw = sub.add_parser("set-password", help="Guarda a senha do Moodle no Keychain/cofre e tira do config.json.")
    p_pw.add_argument("--from-config", action="store_true", help="Move a senha que ja esta no config.json (sem digitar).")
    sub.add_parser("status", help="Testa conexao, mostra chat pessoal e Arquivos Privados.")
    sub.add_parser("files", help="Lista arquivos da area de Arquivos Privados.")

    p_dl = sub.add_parser("download", help="Baixa um arquivo da area de Arquivos Privados.")
    p_dl.add_argument("filename", help="Nome exato do arquivo na area privada.")
    p_dl.add_argument("--dest", default=".", help="Pasta local de destino.")

    p_up = sub.add_parser("upload", help="Envia um arquivo local para a area de Arquivos Privados.")
    p_up.add_argument("filepath", help="Caminho local do arquivo.")
    p_up.add_argument("--savepath", default="/", help="Pasta remota na area privada (padrao: /).")

    p_del = sub.add_parser("delete", help="Remove um arquivo da area de Arquivos Privados.")
    p_del.add_argument("filename", help="Nome exato do arquivo na area privada.")
    p_del.add_argument("--filepath", default="/", help="Pasta remota na area privada (padrao: /).")

    p_send = sub.add_parser("send", help="Envia uma mensagem manual no chat consigo mesmo.")
    p_send.add_argument("message", help="Texto da mensagem.")

    p_watch = sub.add_parser("watch", help="Inicia o daemon de monitoramento e resposta com IA.")
    p_watch.add_argument("--interval", type=int, default=None, help="Intervalo de polling em segundos.")
    p_watch.add_argument("--backend", choices=SUPPORTED_BACKENDS, default=None, help="Agente/API de IA.")
    p_watch.add_argument("--model", default=None, help="Modelo especifico (ex: sonnet, gpt-4o-mini, llama3.2).")
    p_watch.add_argument("--prefix", default=None, help="Prefixo obrigatorio (ex: '!ia').")
    p_watch.add_argument("--timeout", type=int, default=None, help="Timeout por resposta em segundos.")
    p_watch.add_argument(
        "--allow-tools",
        dest="allow_tools",
        action="store_true",
        default=None,
        help="Permite que o agente execute comandos e edite arquivos localmente.",
    )
    p_watch.add_argument(
        "--no-tools",
        dest="allow_tools",
        action="store_false",
        default=None,
        help="Desabilita execucao automatica de comandos locais pelo agente.",
    )

    args = parser.parse_args()

    if args.cmd == "init":
        cmd_init(args.config)
        return
    if args.cmd == "set-password":
        cmd_set_password(args.config, args.from_config)
        return

    cfg = load_config(args.config)
    overrides: Dict[str, Any] = {}
    if args.cmd == "watch":
        if args.interval is not None:
            overrides["interval"] = max(3, args.interval)
        if args.backend is not None:
            overrides["backend"] = args.backend
        if args.model is not None:
            overrides["model"] = args.model
        if args.prefix is not None:
            overrides["prefix"] = args.prefix
        if args.timeout is not None:
            overrides["timeout"] = max(10, args.timeout)
        if args.allow_tools is not None:
            overrides["allow_tools"] = args.allow_tools
        cfg.update(overrides)

    client = MoodleClient(
        base_url=cfg["moodle_url"],
        username=cfg["username"],
        password=cfg["password"],
        verify_ssl=cfg["verify_ssl"],
        author=cfg["author"],
    )
    client.connect()

    if args.cmd == "status":
        cmd_status(client, cfg)
    elif args.cmd == "files":
        for f in client.list_private_files("/"):
            print(f"{f.get('fullname') or f.get('filename')}\t{f.get('size', 0)}\t{f.get('type', 'file')}")
    elif args.cmd == "download":
        path = client.download_private_file(args.filename, args.dest)
        print(f"Baixado em: {path}")
    elif args.cmd == "upload":
        res = client.upload_private_file(args.filepath, savepath=args.savepath)
        print(f"Enviado com sucesso: {res.get('file') or os.path.basename(args.filepath)}")
    elif args.cmd == "delete":
        client.delete_private_file(args.filename, filepath=args.filepath)
        print(f"Removido da area privada: {args.filename}")
    elif args.cmd == "send":
        res = client.send_message(args.message)
        print("Mensagem enviada:", res)
    elif args.cmd == "watch":
        cmd_watch(client, cfg, state_file=args.state, config_path=args.config, overrides=overrides)


if __name__ == "__main__":
    main()
