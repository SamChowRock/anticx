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
