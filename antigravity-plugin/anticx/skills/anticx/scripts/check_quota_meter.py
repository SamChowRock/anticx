"""Check AI Quota Meter (AI 额度) installation, auto-orchestration toggle, and CLI availability."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def quota_meter_preferences_dir() -> Path:
    override = os.environ.get("ANTICX_PREFERENCES_DIR")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/AI Quota Meter"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData/Local") / "AI Quota Meter"
    return Path.home() / ".config/AI Quota Meter"


def read_pref(pref_dir: Path, name: str) -> str | None:
    try:
        value = (pref_dir / name).read_text(encoding="utf-8").strip()
        return value or None
    except OSError:
        return None


def find_executable(name: str, env_var: str, fallbacks: list[Path]) -> str | None:
    override = os.environ.get(env_var)
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
        return None
    found = shutil.which(name)
    if found:
        return found
    for fallback in fallbacks:
        if fallback.is_file() and os.access(fallback, os.X_OK):
            return str(fallback)
    return None


def find_quota_meter_app() -> str | None:
    home = Path.home()
    if sys.platform == "darwin":
        candidates = [
            Path("/Applications/AI 额度.app"),
            home / "Applications/AI 额度.app",
        ]
        for candidate in candidates:
            if candidate.is_dir():
                return str(candidate)
        try:
            res = subprocess.run(
                ["mdfind", "kMDItemCFBundleIdentifier == 'local.agentbridge.quota-meter'"],
                text=True, capture_output=True, timeout=5, check=False,
            )
            for line in res.stdout.splitlines():
                line = line.strip()
                if line and Path(line).exists():
                    return line
        except (OSError, subprocess.SubprocessError):
            pass
        return None

    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        candidates = [
            local / "AIQuotaMeter/AIQuotaMeter.exe",
            Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "AIQuotaMeter/AIQuotaMeter.exe",
        ]
        for candidate in candidates:
            if candidate.is_file():
                return str(candidate)
        return None

    return None


def main() -> None:
    pref_dir = quota_meter_preferences_dir()
    app_path = find_quota_meter_app()
    raw_toggle = read_pref(pref_dir, "auto-orchestration")
    toggle_enabled = (raw_toggle or "").lower() in {"on", "true", "1"}
    raw_gemini_web = read_pref(pref_dir, "gemini-web-offload")
    gemini_web_enabled = (raw_gemini_web or "").lower() in {"on", "true", "1"}
    gemini_web_profile = pref_dir / "gemini-web-profile"
    gemini_web_profile_ready = (gemini_web_profile / "Default").exists() or (gemini_web_profile / "Local State").exists()
    gemini_web_model = (read_pref(pref_dir, "gemini-web-model") or "auto").lower()
    if gemini_web_model not in {"auto", "helium", "neon"}:
        gemini_web_model = "auto"
    gemini_web_endpoint_active = (pref_dir / "gemini-web-endpoint.json").is_file()

    home = Path.home()
    codex_fallbacks = [
        Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
        home / ".local/bin/codex",
        Path("/opt/homebrew/bin/codex"),
        Path("/usr/local/bin/codex"),
    ]
    agy_fallbacks = [
        home / ".local/bin/agy",
        Path("/opt/homebrew/bin/agy"),
        Path("/usr/local/bin/agy"),
        home / ".gemini/antigravity-cli/bin/agy",
    ]
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        appdata = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        codex_fallbacks = [local / "Programs/OpenAI/Codex/bin/codex.exe", appdata / "npm/codex.cmd", *codex_fallbacks]
        agy_fallbacks = [local / "agy/bin/agy.exe", appdata / "npm/agy.cmd", *agy_fallbacks]

    install_hint = (
        "在仓库根目录运行 `zsh install.sh`（或从源码构建 `zsh quota-meter/build.sh`）安装「AI 额度」桌面端。"
        if sys.platform == "darwin"
        else r"在仓库根目录运行 `.\Install.ps1`（或解压 `quota-meter\releases\AIQuotaMeter-win-x64.zip`）安装「AI 额度」桌面端。"
        if sys.platform == "win32"
        else "「AI 额度」桌面端目前提供 macOS 与 Windows 版本，可手动在配置目录写入 auto-orchestration。"
    )

    result = {
        "platform": sys.platform,
        "quota_meter_installed": app_path is not None,
        "quota_meter_path": app_path,
        "preferences_dir": str(pref_dir),
        "auto_orchestration": "on" if toggle_enabled else (raw_toggle or "unset"),
        "auto_orchestration_enabled": toggle_enabled,
        "gemini_web_offload": "on" if gemini_web_enabled else (raw_gemini_web or "unset"),
        "gemini_web_offload_enabled": gemini_web_enabled,
        "gemini_web_model": gemini_web_model,
        "gemini_web_profile_ready": gemini_web_profile_ready,
        "gemini_web_endpoint_recorded": gemini_web_endpoint_active,
        "gemini_model": read_pref(pref_dir, "gemini-model") or "auto",
        "antigravity_model": read_pref(pref_dir, "antigravity-model") or "auto",
        "codex_bin": find_executable("codex", "CODEX_BIN", codex_fallbacks),
        "agy_bin": find_executable("agy", "AGY_BIN", agy_fallbacks),
        "node_bin": find_executable("node", "NODE_BIN", [Path("/opt/homebrew/bin/node"), Path("/usr/local/bin/node")]),
        "install_hint": None if app_path is not None else install_hint,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
