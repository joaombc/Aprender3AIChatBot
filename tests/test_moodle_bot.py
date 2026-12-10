"""Testes do Moodle AI Bot com um Moodle falso (sem rede, sem IA de verdade).

Rode com:  python -m unittest discover -s tests -v
"""
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import moodle_bot as mb  # noqa: E402

REAL_SLEEP = time.sleep


def fast_sleep(seconds):
    REAL_SLEEP(min(seconds, 0.01))


def wait_until(cond, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        threading.Event().wait(0.02)
    return cond()


class FakeMoodle:
    """Imita o MoodleClient: chat consigo mesmo + Arquivos Privados em memória."""

    conversation_id = 1

    def __init__(self, files=None):
        self.lock = threading.Lock()
        self.msgs = [{"id": 1, "text": "mensagem antiga"}]
        self.sent = []
        self.next_id = 100  # um contador só, como no Moodle real
        self.down = 0          # próximas N leituras falham com timeout
        self.send_fail = 0     # próximos N envios falham com erro de rede
        self.relogins = 0
        self.files = files or {}

    def user_says(self, text, mid=None):
        with self.lock:
            if mid is None:
                self.next_id += 1
                mid = self.next_id
            self.msgs.append({"id": mid, "text": text})

    def get_messages(self, limit=10):
        with self.lock:
            if self.down:
                self.down -= 1
                raise TimeoutError("The read operation timed out")
            return sorted(self.msgs, key=lambda m: m["id"])[-limit:]

    def send_message(self, text):
        with self.lock:
            if self.send_fail:
                self.send_fail -= 1
                raise urllib.error.URLError("rede caiu")
            self.next_id += 1
            self.msgs.append({"id": self.next_id, "text": text})
            self.sent.append(text)

    def connect(self):
        self.relogins += 1

    def list_private_files(self, filepath="/"):
        return [{"fullname": n} for n in self.files]

    def download_private_file(self, name, dest_dir="."):
        out = os.path.join(dest_dir, name)
        with open(out, "wb") as f:
            f.write(self.files[name])
        return out


class DaemonCase(unittest.TestCase):
    """Sobe o cmd_watch numa thread com intervalo curto e um agente falso."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_file = os.path.join(self.tmp, "state.json")
        self.cfg = {
            "bot_tag": "[AI]", "prefix": "", "interval": 0.05, "backend": "agy",
            "model": "", "allow_tools": True, "timeout": 5, "max_reply_chars": 4000,
            "workspace_dir": os.path.join(self.tmp, "ws"),
        }
        os.makedirs(self.cfg["workspace_dir"])
        self.logs = []
        self.prompts = []
        self.agent = lambda q: "resposta.sql"
        patches = [
            mock.patch.object(mb, "print", lambda *a, **k: self.logs.append(" ".join(map(str, a))), create=True),
            mock.patch.object(mb, "run_agent", lambda q, cfg, history=None: (self.prompts.append(q), self.agent(q))[1]),
            mock.patch("time.sleep", fast_sleep),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.stop = threading.Event()
        self.addCleanup(self.stop.set)

    def start(self, fake, **kwargs):
        self.fake = fake
        t = threading.Thread(target=mb.cmd_watch, args=(fake, self.cfg, self.state_file, self.stop),
                             kwargs=kwargs, daemon=True)
        t.start()
        self.addCleanup(lambda: (self.stop.set(), t.join(3)))
        self.assertTrue(wait_until(lambda: any("Monitorando" in l for l in self.logs)))
        return t

    def finished(self, n):
        return wait_until(lambda: sum("TERMINEI" in t for t in self.fake.sent) >= n)

    def pending(self):
        with open(self.state_file) as f:
            return json.load(f)["pending"]

    @property
    def log(self):
        return "\n".join(self.logs)


# --------------------------------------------------------------------------
class TestFuncoesPuras(unittest.TestCase):
    def test_split_chunks_respeita_limite_e_conteudo(self):
        text = ("linha de teste com varias palavras\n" * 300).strip()
        chunks = mb.split_chunks(text, 500)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 500 for c in chunks))
        self.assertEqual(" ".join(text.split()), " ".join(" ".join(chunks).split()))

    def test_split_chunks_texto_curto(self):
        self.assertEqual(mb.split_chunks("oi", 500), ["oi"])

    def test_is_transient(self):
        self.assertTrue(mb.is_transient(TimeoutError("timed out")))
        self.assertTrue(mb.is_transient(urllib.error.URLError("down")))
        self.assertTrue(mb.is_transient(urllib.error.HTTPError("u", 503, "x", {}, None)))
        self.assertFalse(mb.is_transient(urllib.error.HTTPError("u", 404, "x", {}, None)))
        self.assertFalse(mb.is_transient(ValueError("x")))

    def test_backoff_delay(self):
        self.assertEqual([mb.backoff_delay(n, 15) for n in (1, 2, 3, 4, 5)], [15, 30, 60, 120, 120])

    def test_find_cited_files(self):
        files = [{"fullname": "projeto_SBD2-T1B_2026-2.zip"}, {"fullname": "a.sql"}]
        q = r"C:\Users\Alunos\Desktop\SBD2\projeto_SBD2-T1B_2026-2" + "\nresolva"
        self.assertEqual([f["fullname"] for f in mb.find_cited_files(q, files)], ["projeto_SBD2-T1B_2026-2.zip"])
        self.assertEqual(mb.find_cited_files("oi, tudo bem?", files), [])

    def test_foreign_paths(self):
        self.assertEqual(mb.foreign_paths(r"C:\Users\Alunos\x resolva"), [r"C:\Users\Alunos\x"])
        self.assertEqual(mb.foreign_paths("/Users/outra_pessoa/Downloads/y.sql, resolva"),
                         ["/Users/outra_pessoa/Downloads/y.sql"])
        self.assertEqual(mb.foreign_paths("SELECT 1/2 FROM t"), [])

    def test_zip_slip_bloqueado(self):
        tmp = tempfile.mkdtemp()
        bad = os.path.join(tmp, "bad.zip")
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("../fora.txt", "x")
        with self.assertRaises(ValueError):
            mb._safe_extract(bad, os.path.join(tmp, "dest"))
        self.assertFalse(os.path.exists(os.path.join(tmp, "fora.txt")))


class TestPlaceholders(unittest.TestCase):
    def test_expande_caminhos_desta_maquina(self):
        cfg = {"workspace_dir": "/tmp/ws"}
        out = mb.expand_placeholders("envie: {python} {bot} upload X em {workspace}", cfg)
        self.assertEqual(out, f"envie: {sys.executable} {os.path.abspath(mb.__file__)} upload X em /tmp/ws")

    def test_preserva_outras_chaves(self):
        text = 'SELECT JSON_OBJECT("a", 1); {"chave": {nome}}'
        self.assertEqual(mb.expand_placeholders(text, {"workspace_dir": "."}), text)

    def test_build_prompt_usa_placeholders_e_python_atual(self):
        cfg = {"system_prompt": "use {python} {bot}", "allow_tools": True, "backend": "agy",
               "workspace_dir": "/tmp/ws", "history_messages": 0}
        prompt = mb.build_prompt("oi", cfg)
        self.assertNotIn("{python}", prompt)
        self.assertIn(f'"{sys.executable}"', prompt)

    def test_exemplo_de_config_nao_tem_caminho_fixo(self):
        path = os.path.join(os.path.dirname(__file__), "..", "examples", "config.agy-arquivos-privados.json")
        with open(path) as f:
            text = f.read()
        self.assertNotIn("/CAMINHO/PARA", text)
        self.assertNotIn("/Users/", text)
        self.assertIn("{python} {bot} upload", json.loads(text)["system_prompt"])


class TestEstado(unittest.TestCase):
    def test_gravacao_atomica_sob_concorrencia(self):
        path = os.path.join(tempfile.mkdtemp(), "state.json")
        state = {"last_message_id": 0, "pending": []}
        mb.save_state(state, path)
        stop, errors = threading.Event(), []

        def writer():
            for i in range(300):
                state["last_message_id"] = i
                state["pending"] = list(range(i % 50))
                mb.save_state(state, path)
            stop.set()

        def reader():
            while not stop.is_set():
                try:
                    with open(path) as f:
                        json.load(f)
                except Exception as exc:  # arquivo pela metade
                    errors.append(exc)

        threads = [threading.Thread(target=writer), threading.Thread(target=writer), threading.Thread(target=reader)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        self.assertEqual(errors, [])
        self.assertEqual([f for f in os.listdir(os.path.dirname(path)) if f.endswith(".tmp")], [])


class _Opener:
    def __init__(self, fails):
        self.fails, self.calls = fails, 0

    def open(self, req, timeout=30):
        self.calls += 1
        if self.calls <= self.fails:
            raise TimeoutError("The read operation timed out")
        return io.BytesIO(b'[{"error": false, "data": {"ok": 1}}]')


class TestAjaxRetry(unittest.TestCase):
    def setUp(self):
        p = mock.patch("time.sleep", fast_sleep)
        p.start()
        self.addCleanup(p.stop)
        self.c = mb.MoodleClient("https://moodle.invalid", "u", "p")
        self.c.sesskey = "k"

    def test_leitura_repete_em_timeout(self):
        self.c.opener = _Opener(2)
        self.assertEqual(self.c.ajax("core_message_get_self_conversation", {}), {"ok": 1})
        self.assertEqual(self.c.opener.calls, 3)

    def test_envio_nao_repete_para_nao_duplicar(self):
        self.c.opener = _Opener(1)
        with self.assertRaises(TimeoutError):
            self.c.ajax("core_message_send_messages_to_conversation", {})
        self.assertEqual(self.c.opener.calls, 1)


# --------------------------------------------------------------------------
class TestDaemon(DaemonCase):
    def test_confirma_com_posicao_na_fila_e_processa_em_ordem(self):
        gate = threading.Event()
        self.agent = lambda q: (gate.wait(5), f"feito {q}")[1]
        fake = FakeMoodle()
        self.start(fake)
        fake.user_says("q1")
        self.assertTrue(wait_until(lambda: len(self.prompts) == 1))
        fake.user_says("q2")
        fake.user_says("q3")
        self.assertTrue(wait_until(lambda: sum("Recebi" in t for t in fake.sent) == 3))
        acks = [t for t in fake.sent if "Recebi" in t]
        self.assertIn("Vou comecar agora", acks[0])
        self.assertIn("Tem 1 pedido(s)", acks[1])
        self.assertIn("Tem 2 pedido(s)", acks[2])
        gate.set()
        self.assertTrue(self.finished(3))
        done = [t for t in fake.sent if "TERMINEI" in t]
        self.assertEqual([d.split("feito ")[1] for d in done], ["q1", "q2", "q3"])
        self.assertTrue(all(t.startswith("[AI] ") for t in fake.sent))

    def test_ignora_mensagens_do_proprio_bot(self):
        fake = FakeMoodle()
        self.start(fake)
        fake.user_says("[AI] resposta antiga")
        fake.user_says("pergunta de verdade")
        self.assertTrue(self.finished(1))
        self.assertEqual(len(self.prompts), 1)
        self.assertIn("pergunta de verdade", self.prompts[0])

    def test_comando_status_responde_sem_confirmacao(self):
        fake = FakeMoodle()
        self.start(fake)
        fake.user_says("/status")
        self.assertTrue(wait_until(lambda: any("Daemon ativo" in t for t in fake.sent)))
        self.assertFalse(any("Recebi" in t for t in fake.sent))
        self.assertEqual(self.prompts, [])

    def test_retoma_pedido_pendente_apos_reinicio(self):
        with open(self.state_file, "w") as f:
            json.dump({"last_message_id": 5, "pending": [5]}, f)
        fake = FakeMoodle()
        fake.user_says(mid=5, text="pedido interrompido")
        self.start(fake)
        self.assertTrue(self.finished(1))
        self.assertIn("RETOMANDO 5", self.log)
        self.assertTrue(wait_until(lambda: self.pending() == []))

    def test_erro_do_agente_avisa_e_limpa_pendente(self):
        def boom(q):
            raise RuntimeError("agente quebrou")
        self.agent = boom
        fake = FakeMoodle()
        self.start(fake)
        fake.user_says("faz algo")
        self.assertTrue(wait_until(lambda: any("Deu erro" in t for t in fake.sent)))
        self.assertTrue(wait_until(lambda: self.pending() == []))

    def test_resposta_longa_e_dividida(self):
        self.cfg["max_reply_chars"] = 200
        self.agent = lambda q: "palavra " * 200
        fake = FakeMoodle()
        self.start(fake)
        fake.user_says("texto grande")
        self.assertTrue(wait_until(lambda: any(t.startswith("[AI] (cont.)") for t in fake.sent)))

    # ---- issue #1
    def test_baixa_e_descompacta_arquivo_citado(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("enunciado.sql", "-- questao")
        fake = FakeMoodle(files={"projeto_X.zip": buf.getvalue()})
        self.start(fake)
        fake.user_says(r"C:\Users\Alunos\Desktop\projeto_X resolva")
        self.assertTrue(self.finished(1))
        self.assertTrue(os.path.isfile(os.path.join(self.cfg["workspace_dir"], "projeto_X", "enunciado.sql")))
        self.assertIn("./projeto_X", self.prompts[0])

    def test_caminho_de_outro_pc_sem_arquivo_recebe_instrucoes(self):
        fake = FakeMoodle()
        self.start(fake)
        fake.user_says(r"D:\outro\pasta_inexistente resolva")
        self.assertTrue(wait_until(lambda: any("Nao consigo abrir" in t for t in fake.sent)))
        self.assertEqual(self.prompts, [])

    # ---- issue #3
    def test_queda_no_polling_relogin_e_recupera(self):
        fake = FakeMoodle()
        self.start(fake)
        fake.down = 3
        fake.user_says("pergunta durante a queda")
        self.assertTrue(self.finished(1))
        self.assertIn("Falha 3 seguida(s)", self.log)
        self.assertIn("Conexao restabelecida apos 3 falha(s)", self.log)
        self.assertGreaterEqual(fake.relogins, 1)

    def test_envio_repete_ate_conseguir(self):
        fake = FakeMoodle()
        self.start(fake)
        fake.send_fail = 2
        fake.user_says("pergunta")
        self.assertTrue(self.finished(1))
        self.assertIn("nova tentativa 2/5", self.log)



class TestRecarregarConfig(DaemonCase):
    def write_config(self, **values):
        base = {"moodle_url": "https://moodle.invalid", "username": "u", "password": "segredo-1",
                "backend": "agy", "workspace_dir": self.cfg["workspace_dir"], "system_prompt": "PROMPT-A"}
        base.update(values)
        with open(self.config_path, "w") as f:
            json.dump(base, f)
        # garante mtime diferente mesmo em sistemas de arquivos com resolucao de 1 s
        st = os.stat(self.config_path)
        os.utime(self.config_path, (st.st_atime, st.st_mtime + self.bump))
        self.bump += 2

    def setUp(self):
        super().setUp()
        self.bump = 0
        self.config_path = os.path.join(self.tmp, "config.json")
        self.write_config()
        self.cfg = mb.load_config(self.config_path)
        self.cfg["interval"] = 0.05
        self.overrides = {"interval": 0.05}
        self.agent_prompts = []
        p = mock.patch.object(mb, "run_agent", lambda q, cfg, history=None: (self.agent_prompts.append(cfg["system_prompt"]), "ok")[1])
        p.start()
        self.addCleanup(p.stop)

    def test_config_alterado_vale_no_proximo_pedido(self):
        fake = FakeMoodle()
        self.start(fake, config_path=self.config_path, overrides=self.overrides)
        fake.user_says("primeiro")
        self.assertTrue(self.finished(1))
        self.write_config(system_prompt="PROMPT-B")
        self.assertTrue(wait_until(lambda: "Recarregado (config.json alterado)" in self.log, 8))
        fake.user_says("segundo")
        self.assertTrue(self.finished(2))
        self.assertEqual(self.agent_prompts, ["PROMPT-A", "PROMPT-B"])
        self.assertEqual(self.cfg["interval"], 0.05)  # opcao da linha de comando continua valendo

    def test_comando_recarregar_no_chat(self):
        fake = FakeMoodle()
        self.start(fake, config_path=self.config_path, overrides=self.overrides)
        with open(self.config_path) as f:
            data = json.load(f)
        data["timeout"] = 900
        with open(self.config_path, "w") as f:
            json.dump(data, f)
        fake.user_says("/recarregar")
        self.assertTrue(wait_until(lambda: any("Configuracao recarregada" in t for t in fake.sent)))
        reply = next(t for t in fake.sent if "Configuracao recarregada" in t)
        self.assertIn("timeout: 900s", reply)
        self.assertFalse(any("Recebi" in t for t in fake.sent))
        self.assertNotIn("segredo", reply)

    def test_json_quebrado_mantem_config_anterior(self):
        fake = FakeMoodle()
        self.start(fake, config_path=self.config_path, overrides=self.overrides)
        with open(self.config_path, "w") as f:
            f.write("{ isso nao e json")
        fake.user_says("/recarregar")
        self.assertTrue(wait_until(lambda: any("Nao recarreguei" in t for t in fake.sent)))
        fake.user_says("pergunta")
        self.assertTrue(self.finished(1))
        self.assertEqual(self.agent_prompts, ["PROMPT-A"])

    def test_troca_de_senha_refaz_login_sem_mostrar_a_senha(self):
        fake = FakeMoodle()
        fake.base_url, fake.username, fake.password = "https://moodle.invalid", "u", "segredo-1"
        self.start(fake, config_path=self.config_path, overrides=self.overrides)
        self.write_config(password="segredo-2")
        self.assertTrue(wait_until(lambda: fake.relogins == 1, 8))
        self.assertEqual(fake.password, "segredo-2")
        self.assertIn("password", self.log)
        self.assertNotIn("segredo", self.log)


if __name__ == "__main__":
    unittest.main()
