"""Start a local, sandboxed takeover between Codex and Antigravity."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import uuid


def quota_meter_preferences_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/AI Quota Meter"
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return (Path(base) if base else Path.home() / "AppData/Local") / "AI Quota Meter"
    return Path.home() / ".config/AI Quota Meter"


def is_auto_orchestration_enabled() -> bool:
    preference = quota_meter_preferences_dir() / "auto-orchestration"
    try:
        value = preference.read_text(encoding="utf-8").strip().lower()
    except OSError:
        return False
    return value in {"on", "true", "1"}


def resolve_executable(name: str, env: dict[str, str], env_var: str, fallbacks: list[Path]) -> Path | None:
    override = env.get(env_var)
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
        return None
    found = shutil.which(name, path=env.get("PATH"))
    if found:
        return Path(found)
    for fallback in fallbacks:
        if fallback.is_file() and os.access(fallback, os.X_OK):
            return fallback
    return None


def resolve_agy_bin(env: dict[str, str]) -> Path | None:
    home = Path.home()
    fallbacks = [
        home / ".local/bin/agy",
        Path("/opt/homebrew/bin/agy"),
        Path("/usr/local/bin/agy"),
        home / ".gemini/antigravity-cli/bin/agy",
    ]
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        fallbacks.insert(0, local / "agy/bin/agy.exe")
    return resolve_executable("agy", env, "AGY_BIN", fallbacks)


def resolve_codex_bin(env: dict[str, str]) -> Path | None:
    home = Path.home()
    fallbacks = [
        Path("/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"),
        home / ".local/bin/codex",
        Path("/opt/homebrew/bin/codex"),
        Path("/usr/local/bin/codex"),
    ]
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        fallbacks.insert(0, local / "Programs/OpenAI/Codex/bin/codex.exe")
    return resolve_executable("codex", env, "CODEX_BIN", fallbacks)


def valid_agy_model(model: str) -> bool:
    return (
        bool(re.fullmatch(r"[a-z][a-z0-9]+(?:[.-][a-z0-9]+)+", model))
        and "orchestrator" not in model.split("-")
    )


def build_agy_command(
    parser: argparse.ArgumentParser, env: dict[str, str], explicit_model: str | None, prompt: str
) -> tuple[list[str], str | None]:
    agy = resolve_agy_bin(env)
    if agy is None:
        parser.error("Antigravity CLI is unavailable")

    model = explicit_model
    if model is None:
        preference = quota_meter_preferences_dir() / "antigravity-model"
        try:
            saved = preference.read_text(encoding="utf-8").strip()
            if saved:
                model = saved
        except OSError:
            pass

    if model is not None:
        if not valid_agy_model(model):
            parser.error("Choose a standalone Antigravity model ID.")
        try:
            listed = subprocess.run(
                [str(agy), "models"], cwd=Path.home(), env=env, text=True,
                capture_output=True, timeout=20, check=True,
            )
        except (OSError, subprocess.SubprocessError):
            parser.error("Cannot confirm the available Antigravity models.")
        ids = {line.split("\t", 1)[0].strip() for line in listed.stdout.splitlines() if line.strip()}
        if model not in ids:
            parser.error("The selected Antigravity model or effort is unavailable.")

    cmd = [
        str(agy), "--no-server", "--mode", "auto", "--sandbox",
        "--settings", '{"useG1Credits":false,"modelProvider":""}',
    ]
    if model is not None:
        cmd.extend(["--model", model])
    cmd.extend(["--output-format", "json", "--print-timeout", "1200s", "-p", prompt])
    return cmd, model


def build_codex_command(
    parser: argparse.ArgumentParser, env: dict[str, str], explicit_model: str | None,
    explicit_effort: str | None, prompt: str, last_message: Path
) -> tuple[list[str], str | None]:
    codex = resolve_codex_bin(env)
    if codex is None:
        parser.error("Codex CLI is unavailable")

    cmd = [
        str(codex), "exec",
        "--sandbox", "workspace-write",
        "--approve-for-me",
        "--json",
        "-o", str(last_message),
    ]
    if explicit_model:
        cmd.extend(["--model", explicit_model])
    if explicit_effort:
        cmd.extend(["--effort", explicit_effort])
    cmd.append(prompt)
    return cmd, explicit_model


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("handoff", type=Path)
    parser.add_argument(
        "--target", choices=("agy", "codex"), default="agy",
        help="Target coding agent to take over the worktree (default: agy).",
    )
    parser.add_argument("--model", help="Optional model override; otherwise uses AI Quota Meter selection.")
    parser.add_argument("--effort", help="Optional reasoning effort override for Codex takeover.")
    args = parser.parse_args()

    if not is_auto_orchestration_enabled():
        parser.exit(2, "AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 接力。\n")

    root = Path(subprocess.check_output(
        ["git", "rev-parse", "--show-toplevel"], text=True,
    ).strip()).resolve()
    handoff = args.handoff.resolve(strict=True)
    if root not in handoff.parents or not handoff.is_file():
        parser.error("The handoff Markdown must be inside the current task worktree")

    env = os.environ.copy()
    runtime_path = Path(__file__).resolve().with_name("runtime-path")
    if runtime_path.is_file():
        env["PATH"] = runtime_path.read_text(encoding="utf-8").strip()
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        env.pop(key, None)

    state = Path(tempfile.gettempdir()) / f"agentbridge-takeovers-{os.getuid()}"
    state.mkdir(mode=0o700, exist_ok=True)
    status = state.stat()
    if state.is_symlink() or status.st_uid != os.getuid() or status.st_mode & 0o077:
        parser.exit(2, "The local takeover log directory is not private.\n")
    scope = hashlib.sha256(os.fsencode(root)).hexdigest()[:24]
    with (state / f"{scope}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(2, "Another takeover is still running in this worktree.\n")

        run_dir = state / uuid.uuid4().hex
        run_dir.mkdir(mode=0o700)
        result = run_dir / ("result.jsonl" if args.target == "codex" else "result.json")
        diagnostics = run_dir / "stderr.log"
        summary = run_dir / "last_message.txt"
        relative = handoff.relative_to(root)
        prompt = (
            f"阅读 AGENTS.md 和交接记录 {relative.as_posix()}。"
            "核对分支、HEAD 和已有改动，在交接授权的项目范围内继续剩余工作。"
            "保留已有修改，按项目约定执行相关测试，将实际进度和验证结果及时写回交接记录。"
            "直接使用当前配置的模型执行，避免在接管进程内再次套娃派发其他写入方。"
            "交付前汇总剩余的阻塞和检查结果。"
        )
        if args.target == "codex":
            cmd, selected_model = build_codex_command(
                parser, env, args.model, args.effort, prompt, summary,
            )
        else:
            cmd, selected_model = build_agy_command(parser, env, args.model, prompt)

        with result.open("x") as stdout, diagnostics.open("x") as stderr:
            child = subprocess.Popen(
                cmd, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=stdout,
                stderr=stderr, start_new_session=True, pass_fds=(lock.fileno(),),
            )
        info = {
            "pid": child.pid,
            "target": args.target,
            "worktree": str(root),
            "handoff": str(handoff),
            "model": selected_model,
            "result": str(result),
            "diagnostics": str(diagnostics),
        }
        if args.target == "codex":
            info["last_message"] = str(summary)
        (run_dir / "run.json").write_text(json.dumps(info) + "\n", encoding="utf-8")
        print(json.dumps(info))


if __name__ == "__main__":
    main()
