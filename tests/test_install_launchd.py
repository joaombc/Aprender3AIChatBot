"""Testes do instalador do macOS em modo --dry-run (não instala nada)."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SCRIPT = os.path.join(ROOT, "scripts", "install_launchd.sh")


def make_copy(parent, config=True):
    """Copia o bot para `parent/moodle-ai-bot` com um config.json mínimo."""
    dest = os.path.join(parent, "moodle-ai-bot")
    os.makedirs(os.path.join(dest, "scripts"))
    shutil.copy(SCRIPT, os.path.join(dest, "scripts"))
    shutil.copy(os.path.join(ROOT, "moodle_bot.py"), dest)
    if config:
        with open(os.path.join(dest, "config.json"), "w") as f:
            json.dump({"backend": "anthropic-api", "username": "u", "password": "segredo"}, f)
    return os.path.join(dest, "scripts", "install_launchd.sh")


@unittest.skipUnless(shutil.which("bash"), "precisa de bash")
class TestInstallLaunchd(unittest.TestCase):
    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp())
        self.env = dict(os.environ, HOME=self.home, PYTHON=sys.executable,
                        LAUNCH_AGENTS_DIR=os.path.join(self.home, "LaunchAgents"))

    def run_script(self, script, *args):
        return subprocess.run(["bash", script, *args], env=self.env, capture_output=True, text=True)

    def test_dry_run_gera_plist_com_python_real(self):
        r = self.run_script(make_copy(self.home), "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("<string>watch</string>", r.stdout)
        self.assertIn(os.path.realpath(sys.executable), r.stdout)
        self.assertNotIn("shims", r.stdout)
        self.assertNotIn("segredo", r.stdout + r.stderr)
        self.assertNotIn("caffeinate", r.stdout)
        self.assertFalse(os.path.exists(self.env["LAUNCH_AGENTS_DIR"]))

    def test_24x7_inclui_caffeinate(self):
        r = self.run_script(make_copy(self.home), "--dry-run", "--24x7")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("/usr/bin/caffeinate", r.stdout)

    def test_recusa_pastas_protegidas_do_macos(self):
        for pasta in ("Desktop", "Downloads", "Documents"):
            with self.subTest(pasta=pasta):
                script = make_copy(os.path.join(self.home, pasta))
                r = self.run_script(script, "--dry-run")
                self.assertEqual(r.returncode, 1)
                self.assertIn(f"~/{pasta}", r.stderr)
                self.assertIn("código 78", r.stderr)

    def test_exige_config(self):
        r = self.run_script(make_copy(self.home, config=False), "--dry-run")
        self.assertEqual(r.returncode, 1)
        self.assertIn("config.json", r.stderr)

    def test_opcao_desconhecida(self):
        r = self.run_script(make_copy(self.home), "--xyz")
        self.assertEqual(r.returncode, 2)

    def test_uninstall_remove_plists(self):
        agents = self.env["LAUNCH_AGENTS_DIR"]
        os.makedirs(agents)
        for name in ("com.moodle.aibot.plist", "com.moodle.aibot.caffeinate.plist"):
            open(os.path.join(agents, name), "w").close()
        # launchctl falso: não mexe nos serviços reais de quem roda o teste
        fakebin = os.path.join(self.home, "bin")
        os.makedirs(fakebin)
        with open(os.path.join(fakebin, "launchctl"), "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(os.path.join(fakebin, "launchctl"), 0o755)
        self.env["PATH"] = fakebin + os.pathsep + self.env["PATH"]
        r = self.run_script(make_copy(self.home), "--uninstall")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(os.listdir(agents), [])


if __name__ == "__main__":
    unittest.main()
