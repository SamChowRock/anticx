"""Install into temporary paths only. Never replace a user's app."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class InstallTests(unittest.TestCase):
    @unittest.skipUnless(sys.version_info >= (3, 11), "tomllib requires Python 3.11")
    def test_observer_roles(self):
        import tomllib
        codex = ROOT / "codex-plugin/plugins/anticx/agents/anticx_observer.toml"
        role = tomllib.loads(codex.read_text(encoding="utf8"))
        self.assertEqual(role["name"], codex.stem)
        self.assertFalse(role["features"]["request_permissions_tool"])
        self.assertNotIn("model", role)
        agy = ROOT / "antigravity-plugin/anticx/agents/anticx-observer.md"
        _, header, prompt = agy.read_text(encoding="utf8").split("---", 2)
        self.assertIn("name: " + agy.stem, header)
        self.assertIn("subagent: true", header)
        self.assertIn("model: inherit", header)
        for instructions in (role["developer_instructions"], prompt):
            self.assertIn("tasks.py observe", instructions)
            self.assertIn("--cursor", instructions)
            self.assertNotIn("tasks.py ask", instructions)

    @unittest.skipUnless(shutil.which("pwsh" if os.name == "nt" else "zsh"),
                         "requires zsh or Windows with PowerShell")
    def test_codex_role_install_preserves_custom_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            env = dict(os.environ, HOME=tmp, CODEX_HOME=str(home/"codex home"))
            if os.name == "nt":
                (home/"codex.cmd").write_text("@exit /b 0\n")
                env["PATH"] = tmp + os.pathsep + str(Path(os.environ["SystemRoot"])/"System32")
                cmd = [shutil.which("pwsh"), "-NoProfile", "-File", ROOT/"Install.ps1", "-SkipApp", "-SkipAntigravity"]
            else:
                stub = home/"codex"
                stub.write_text("#!/bin/sh\nexit 0\n")
                stub.chmod(0o700)
                env["CODEX_BIN"] = str(stub)
                cmd = ["zsh", ROOT/"codex-plugin/install.sh"]
            dest = home/"codex home/agents/anticx_observer.toml"
            source = ROOT/"codex-plugin/plugins/anticx/agents/anticx_observer.toml"
            subprocess.run(cmd, env=env, check=True, capture_output=True, timeout=20)
            self.assertEqual(dest.read_bytes(), source.read_bytes())
            dest.write_text("custom")
            subprocess.run(cmd, env=env, check=True, capture_output=True, timeout=20)
            self.assertEqual(dest.read_text(), "custom")
            self.assertFalse((home/"codex home/config.toml").exists())

    def test_generated_files_are_current_and_stale_copies_are_detected(self):
        sync = ROOT / "scripts/sync-distributed.py"
        subprocess.run([sys.executable, sync, "--check"], check=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("scripts", "agentbridge-kit/current", "quota-meter"):
                shutil.copytree(ROOT / folder, root / folder,
                                ignore=shutil.ignore_patterns("build", "releases", "bin", "obj"))
            subprocess.run([sys.executable, root / "scripts" / sync.name], check=True)
            copy = root / "quota-meter/windows/AgentBridge/bridge.mjs"
            copy.write_text("stale")
            failed = subprocess.run([sys.executable, root / "scripts" / sync.name, "--check"],
                                    capture_output=True)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn(b"quota-meter/windows/AgentBridge/bridge.mjs", failed.stderr)
            self.assertEqual(copy.read_text(), "stale")

    @unittest.skipUnless(sys.platform == "darwin", "macOS installer")
    def test_macos_install_backup_rollback_and_freshness(self):
        subprocess.run(["zsh", ROOT / "scripts/test-install-macos.sh"], check=True)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell is required")
    def test_windows_install_backup_and_rollback(self):
        subprocess.run(["pwsh", "-NoProfile", "-File", ROOT / "scripts/test-install-windows.ps1"], check=True)
