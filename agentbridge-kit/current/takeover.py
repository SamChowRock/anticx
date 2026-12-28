"""Start a local, sandboxed takeover between Codex and Antigravity with automatic context packing, secret redaction, checkpointing, blind review packs, attribution history, and delta resume."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import errno
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any
import uuid

if os.name == "posix":
    import fcntl
else:
    fcntl = None  # type: ignore[assignment]
if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    _kernel32.WaitForSingleObject.restype = wintypes.DWORD
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.CloseHandle.restype = wintypes.BOOL
else:
    msvcrt = None  # type: ignore[assignment]


ANTICX_DIRNAME = ".anticx"
ACTIVE_TAKEOVERS_FILENAME = "active-takeovers.json"
MAX_ACTIVE_TAKEOVER_ITEMS = 8
DEFAULT_TIMEOUT_SECONDS = 1200
SHORT_HANDOFF_THRESHOLD = 240
DEFAULT_TRANSCRIPT_BUDGET = 12000
DEFAULT_REVIEW_DIFF_BUDGET = 24000
DEFAULT_TAIL_TURNS = 6
UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
DECISION_ID_RE = re.compile(r"^(D-\d{3,})\s*[:：\-]\s*(.+)$", re.DOTALL)
USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)
NOISE_TAG_RE = re.compile(
    r"<(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|environment_context|SYSTEM_MESSAGE)>.*?"
    r"</(?:ADDITIONAL_METADATA|USER_SETTINGS_CHANGE|environment_context|SYSTEM_MESSAGE)>",
    re.DOTALL,
)
QUOTA_ERROR_RE = re.compile(
    r"(?:insufficient_quota|quota[_\s-]*exceeded|rate[_\s-]*limit|too many requests|\b429\b|额度不足|配额已用尽)",
    re.IGNORECASE,
)
PROVIDER_QUOTA_ERROR_RE = re.compile(
    r"(?:"
    r"\binsufficient_quota\b"
    r"|\bquota[_\s-]+exceeded\b"
    r"|\brate[_\s-]*limit(?:[_\s-]+exceeded|\s+reached|\s+error)\b"
    r"|\btoo many requests\b"
    r"|\b(?:http|status(?:\s+code)?|error(?:\s+code)?)\s*[:=]?\s*429\b"
    r"|\b429\s+too many requests\b"
    r"|\busage\s+limit(?:s)?\s+(?:reached|exceeded)\b"
    r"|额度不足|配额已用尽|超出(?:使用|请求|额度)限制"
    r")",
    re.IGNORECASE,
)
PLAIN_ERROR_PREFIX_RE = re.compile(r"^(?:error|fatal|exception|failed|✗|×)\b", re.IGNORECASE)
TRANSCRIPT_ERROR_RE = re.compile(
    r"(?:traceback|assertionerror|exception|syntaxerror|typeerror|valueerror|runtimeerror|"
    r"panic:|segfault|\bfailed\b|\berror:|exit code [1-9]|non-zero|报错|失败|异常)",
    re.IGNORECASE,
)
TRANSCRIPT_CONSTRAINT_RE = re.compile(
    r"(?:不要|别改|别动|必须|务必|改为|改成|保留|记住|注意|约束|决定|方案|避免|"
    r"\bdon't\b|\bdo not\b|\bmust\b|\bnever\b|\binstead\b|\bavoid\b|\bkeep\b|\bconstraint\b|\bdecision\b)",
    re.IGNORECASE,
)
TRANSCRIPT_CODE_REF_RE = re.compile(r"(?:`[^`\n]{2,}`|\bD-\d{3,}\b|[\w./-]+\.[a-zA-Z0-9]{1,6}:\d+)")
TRANSCRIPT_BOILERPLATE_RE = re.compile(
    r"^(?:ok|okay|yes|no|sure|thanks|thank you|got it|continue|proceed|lgtm|"
    r"好的|好|行|嗯|收到|继续|明白|可以|谢谢)[!！。.,，\s]*$",
    re.IGNORECASE,
)
RESUME_FALLBACK_ERROR_RE = re.compile(
    r"^(?:error:\s*)?(?:context_length_exceeded\b|(?:maximum )?context (?:length|window) (?:is |was )?exceeded\b|"
    r"prompt is too long\b|(?:session|conversation)(?: [\w.-]+)? not found\b|"
    r"(?:no such|unknown|invalid) (?:session|conversation)\b)",
    re.IGNORECASE,
)

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")

# Secret Redaction Patterns (vendor-neutral before cross-provider context transfer)
PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
KNOWN_TOKEN_RE = re.compile(
    r"\b(?:"
    r"sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_\-]{16,}"
    r"|(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{24,}"
    r"|glpat-[A-Za-z0-9_\-]{20,}"
    r"|AIza[0-9A-Za-z\-_]{30,}"
    r"|ya29\.[0-9A-Za-z\-_.]{20,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{16,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|(?:hf|npm)_[A-Za-z0-9]{20,}"
    r")\b"
)
JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b")
BEARER_RE = re.compile(
    r"(?i)(\b(?:authorization\s*[:=]\s*)?bearer\s+)([A-Za-z0-9\-._~+/]{16,}=*)"
)
CREDENTIAL_URL_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+:)([^@\s/]{4,})(@)")
SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b([A-Z0-9_-]*(?:API[-_]?KEY|CLIENT[-_]?SECRET|ACCESS[-_]?KEY|PRIVATE[-_]?KEY|"
    r"ACCESS[-_]?TOKEN|REFRESH[-_]?TOKEN|AUTH[-_]?TOKEN|SECRET|TOKEN|PASSWORD|PASSWD)[A-Z0-9_-]*"
    r"[\"']?\s*[:=]\s*[\"']?)([^\s\"',;\}]{8,})([\"']?)"
)
SAFE_PLACEHOLDER_PREFIXES = ("<", "[", "$", "{", "/", "./", "../", "YOUR_", "EXAMPLE")


def redact_secrets(text: str) -> str:
    if not text:
        return text
    out = PRIVATE_KEY_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    out = KNOWN_TOKEN_RE.sub("[REDACTED_TOKEN]", out)
    out = JWT_RE.sub("[REDACTED_JWT]", out)
    out = BEARER_RE.sub(r"\1[REDACTED]", out)
    out = CREDENTIAL_URL_RE.sub(r"\1[REDACTED]\3", out)

    def _replace_assign(match: re.Match[str]) -> str:
        prefix, val, suffix = match.group(1), match.group(2), match.group(3)
        upper_val = val.upper()
        if (
            upper_val in {"TRUE", "FALSE", "NULL", "NONE", "UNDEFINED"}
            or "REDACTED" in upper_val
            or val.startswith(SAFE_PLACEHOLDER_PREFIXES)
        ):
            return match.group(0)
        return f"{prefix}[REDACTED]{suffix}"

    return SECRET_ASSIGN_RE.sub(_replace_assign, out)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso_timestamp(value: str | None) -> float | None:
    if not value or not isinstance(value, str):
        return None
    try:
        normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
        return datetime.fromisoformat(normalized).timestamp()
    except ValueError:
        return None


def is_pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        # Feed updates hold a cross-process lock. Poll the process handle
        # directly instead of starting tasklist for every active entry.
        synchronize = 0x00100000
        handle = _kernel32.OpenProcess(synchronize, False, pid)
        if not handle:
            # ERROR_INVALID_PARAMETER means the PID is gone. In particular,
            # access denied does not prove that the process exited.
            return ctypes.get_last_error() != 87
        try:
            return _kernel32.WaitForSingleObject(handle, 0) != 0  # WAIT_OBJECT_0 means exited
        finally:
            _kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        return exc.errno == errno.EPERM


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


def is_auto_orchestration_enabled() -> bool:
    preference = quota_meter_preferences_dir() / "auto-orchestration"
    try:
        value = preference.read_text(encoding="utf-8").strip().lower()
    except OSError:
        return False
    return value in {"on", "true", "1"}


def is_gemini_web_offload_enabled() -> bool:
    preference = quota_meter_preferences_dir() / "gemini-web-offload"
    try:
        value = preference.read_text(encoding="utf-8").strip().lower()
    except OSError:
        return False
    return value in {"on", "true", "1"}


def resolve_node_bin(env: dict[str, str] | None = None) -> Path | None:
    override = (env or os.environ).get("ANTICX_NODE_BIN") or (env or os.environ).get("NODE_BIN")
    if override:
        candidate = Path(override).expanduser()
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
        return None
    path_env = (env or os.environ).get("PATH")
    found = shutil.which("node", path=path_env)
    if found:
        return Path(found)
    home = Path.home()
    fallbacks = [
        Path("/opt/homebrew/bin/node"),
        Path("/usr/local/bin/node"),
        home / ".local/bin/node",
    ]
    if sys.platform == "win32":
        program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        fallbacks = [program_files / "nodejs/node.exe", *fallbacks]
    for fb in fallbacks:
        if fb.is_file() and os.access(fb, os.X_OK):
            return fb
    return None


def atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def atomic_write_json(path: Path, payload: Any) -> None:
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def read_json_file(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def git_output(root: Path, args: list[str], timeout: int = 10) -> str:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=root,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=True,
        )
        return res.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def git_ref_exists(root: Path, ref: str) -> bool:
    if not ref:
        return False
    try:
        subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=True,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def resolve_git_root(worktree: Path | None = None) -> Path:
    cwd = (worktree or Path.cwd()).expanduser().resolve()
    out = subprocess.check_output(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=cwd,
        text=True,
    ).strip()
    root = Path(out).resolve()
    if (root / ANTICX_DIRNAME).is_symlink():
        raise ValueError("Shared .anticx symlinks cannot isolate worktree state")
    return root


def matches_worktree(root: Path, value: Any, *, allow_subdir: bool = False) -> bool:
    """Require a real absolute directory and never cross a nested Git root."""
    if not isinstance(value, str) or not Path(value).is_absolute():
        return False
    try:
        path = Path(value).resolve(strict=True)
        if not path.is_dir():
            return False
        if allow_subdir and root in path.parents:
            while path != root:
                if (path / ".git").exists():
                    return False
                path = path.parent
        return path == root
    except (OSError, RuntimeError, ValueError):
        return False


def verified_run(root: Path, run_dir: Path, target: str) -> bool:
    if target not in {"codex", "agy"} or not run_dir.is_absolute():
        return False
    info = read_json_file(run_dir / "run.json") or {}
    return info.get("target") == target and matches_worktree(root, info.get("worktree"))


def ensure_anticx_dir(root: Path) -> Path:
    anticx_dir = root / ANTICX_DIRNAME
    anticx_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    exclude_rel = git_output(root, ["rev-parse", "--git-path", "info/exclude"])
    if exclude_rel:
        exclude_path = (root / exclude_rel).resolve()
        try:
            exclude_path.parent.mkdir(parents=True, exist_ok=True)
            existing = exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
            lines = {line.strip() for line in existing.splitlines()}
            if not (lines & {"/.anticx/", "/.anticx", ".anticx/", ".anticx"}):
                prefix = "" if (not existing or existing.endswith("\n")) else "\n"
                with exclude_path.open("a", encoding="utf-8") as handle:
                    handle.write(f"{prefix}# AntiCX local handoff and checkpoint state\n/.anticx/\n")
        except OSError:
            pass
    return anticx_dir


def state_base_dir() -> Path:
    override = os.environ.get("ANTICX_STATE_DIR")
    if override:
        base = Path(override).expanduser().resolve()
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        return base
    uid_suffix = str(os.getuid()) if hasattr(os, "getuid") else os.environ.get("USERNAME", "user")
    state = Path(tempfile.gettempdir()) / f"agentbridge-takeovers-{uid_suffix}"
    state.mkdir(mode=0o700, exist_ok=True)
    if os.name == "posix":
        status = state.stat()
        if state.is_symlink() or status.st_uid != os.getuid() or (status.st_mode & 0o077):
            raise RuntimeError("The local takeover log directory is not private.")
    return state


def prune_stale_run_dirs(state_dir: Path, max_age_seconds: int = 7 * 86400) -> None:
    """Remove completed run folders older than max_age_seconds without touching active runs."""
    now = time.time()
    try:
        entries = list(state_dir.iterdir())
    except OSError:
        return
    for folder in entries:
        if not re.fullmatch(r"[a-f0-9]{32}", folder.name) or folder.is_symlink() or not folder.is_dir():
            continue
        meta = None
        for name in ("run.json", "task.json"):
            candidate = folder / name
            if not candidate.is_symlink() and candidate.is_file():
                meta = read_json_file(candidate)
                if meta:
                    break
        if not meta:
            continue
        completed = parse_iso_timestamp(meta.get("completed_at"))
        if completed is None or (now - completed) <= max_age_seconds:
            continue
        pid = meta.get("pid")
        if isinstance(pid, int) and is_pid_alive(pid):
            continue
        shutil.rmtree(folder, ignore_errors=True)


def worktree_scope(root: Path) -> str:
    return hashlib.sha256(os.fsencode(root)).hexdigest()[:24]


# ---------------------------------------------------------------------------
# Item 1: Active Takeover Feed for AI Quota Meter Menu Bar / System Tray
# ---------------------------------------------------------------------------


def update_active_takeovers_feed(entry: dict[str, Any]) -> None:
    pref_dir = quota_meter_preferences_dir()
    feed_path = pref_dir / ACTIVE_TAKEOVERS_FILENAME
    try:
        pref_dir.mkdir(parents=True, exist_ok=True)
        # Lock a stable sibling: replacing the JSON changes its inode. The
        # desktop "clear finished" action uses the same lock and byte range.
        with Path(str(feed_path) + ".lock").open("a+b") as lock:
            deadline = time.monotonic() + 3
            while True:
                try:
                    if os.name == "posix":
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    else:
                        lock.seek(0)
                        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EAGAIN, errno.EACCES) or time.monotonic() >= deadline:
                        raise
                    time.sleep(0.02)
            _merge_takeover_feed(feed_path, entry)
    except OSError as exc:
        # Do not abort an agent just because the optional tray is unavailable.
        print(f"AntiCX: 更新接力状态失败 ({exc.errno})", file=sys.stderr)


def _merge_takeover_feed(feed_path: Path, entry: dict[str, Any]) -> None:
    now_ts = time.time()
    now_iso = utc_now_iso()

    existing = read_json_file(feed_path)
    raw_items = existing.get("items") if isinstance(existing, dict) else []
    items: list[dict[str, Any]] = [x for x in (raw_items or []) if isinstance(x, dict) and x.get("id")]

    entry_id = str(entry["id"])
    replaced = False
    cleaned: list[dict[str, Any]] = []

    for item in items:
        item_id = str(item.get("id"))
        if item_id == entry_id:
            if item.get("state") in {"completed", "failed", "interrupted", "cancelled"}:
                return
            merged = dict(item)
            merged.update(entry)
            merged["updated_at"] = now_iso
            cleaned.append(merged)
            replaced = True
            continue

        # Reconcile stale running entries whose background PID exited abnormally
        state = str(item.get("state") or "")
        pid_val = item.get("pid")
        if state in {"running", "fallback"} and isinstance(pid_val, int) and not is_pid_alive(pid_val):
            item = dict(item)
            item["state"] = "interrupted"
            item["completed_at"] = item.get("completed_at") or now_iso
            item["updated_at"] = now_iso

        # Prune finished items older than 24h
        comp_ts = parse_iso_timestamp(item.get("completed_at") or item.get("updated_at"))
        if item.get("state") in {"completed", "failed", "interrupted", "cancelled"} and comp_ts and (now_ts - comp_ts) > 86400:
            continue
        cleaned.append(item)

    if not replaced:
        fresh = dict(entry)
        fresh.setdefault("started_at", now_iso)
        fresh["updated_at"] = now_iso
        cleaned.insert(0, fresh)

    # Sort active first, then by updated_at descending
    cleaned.sort(
        key=lambda x: (
            0 if str(x.get("state")) in {"running", "fallback"} else 1,
            -(parse_iso_timestamp(x.get("updated_at")) or 0.0),
        )
    )
    payload = {
        "version": 1,
        "updated_at": now_iso,
        "items": [item for i, item in enumerate(cleaned)
                  if i < MAX_ACTIVE_TAKEOVER_ITEMS or item.get("state") in {"running", "fallback"}],
    }
    atomic_write_json(feed_path, payload)


# ---------------------------------------------------------------------------
# Item 4: AI Attribution History (.anticx/history.jsonl)
# ---------------------------------------------------------------------------


def append_attribution_event(root: Path, event: dict[str, Any]) -> None:
    anticx_dir = ensure_anticx_dir(root)
    history_path = anticx_dir / "history.jsonl"
    record = {"timestamp": utc_now_iso(), **event, "worktree": str(root)}
    try:
        with history_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read_attribution_history(root: Path, limit: int = 20) -> list[dict[str, Any]]:
    history_path = root / ANTICX_DIRNAME / "history.jsonl"
    if not history_path.is_file():
        return []
    records: list[dict[str, Any]] = []
    try:
        for line in history_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict) and obj.get("worktree") == str(root):
                    records.append(obj)
            except ValueError:
                continue
    except OSError:
        return []
    return records[-max(1, limit) :]


def file_signature(path: Path) -> str:
    """Hash file content and mode without dereferencing a symlink."""
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return "missing"
    digest = hashlib.sha256(str(mode).encode() + b"\0")
    if stat.S_ISLNK(mode):
        digest.update(os.fsencode(os.readlink(path)))
    elif stat.S_ISREG(mode):
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    else:
        raise ValueError("Unsupported worktree entry")
    return digest.hexdigest()


def dirty_snapshot(root: Path, *, allow_submodules: bool = False) -> tuple[bytes, dict[str, str]]:
    """NUL-delimited paths preserve spaces, Unicode, newlines and rename endpoints."""
    status = subprocess.run(
        ["git", "status", "--porcelain=v2", "--branch", "-z", "--no-renames", "--untracked-files=all"],
        cwd=root, capture_output=True, timeout=15, check=True,
    )
    if status.stderr or not status.stdout.startswith(b"# branch.oid "):
        raise ValueError("Incomplete worktree status")
    files = {}
    for record in status.stdout.split(b"\0"):
        if not record or record.startswith(b"# "):
            continue
        if record.startswith(b"? "):
            name = record[2:]
            index = "untracked"
            rel = os.fsdecode(name)
            if rel.startswith(".anticx/"):
                continue
            target_path = root / rel
            if allow_submodules and not target_path.is_symlink() and target_path.is_dir():
                continue
            files[rel] = index + ":" + file_signature(target_path)
        elif record.startswith(b"1 "):
            fields = record.split(b" ", 8)
            if len(fields) != 9:
                raise ValueError("Unsupported entry or submodule")
            if fields[2] != b"N...":
                if allow_submodules and fields[2].startswith(b"S"):
                    continue
                raise ValueError("Unsupported entry or submodule")
            name = fields[8]
            index = fields[7].decode("ascii")
            rel = os.fsdecode(name)
            if not rel.startswith(".anticx/"):
                files[rel] = index + ":" + file_signature(root / rel)
        else:
            raise ValueError("Unmerged or unknown worktree entry")
    return status.stdout, files


def collect_touched_files(root: Path, start_head: str, end_head: str,
                          baseline: dict[str, str] | None) -> list[str] | None:
    """Net change since handoff. Never claim every dirty path on a failed snapshot."""
    if baseline is None:
        return None
    try:
        _, after = dirty_snapshot(root, allow_submodules=True)
        changed = {name for name, value in after.items() if baseline.get(name) != value}
        if start_head != end_head:
            args = (["diff", "--no-renames", "--name-only", "-z", start_head, end_head]
                    if start_head != "UNBORN" else ["ls-tree", "-rz", "--name-only", end_head])
            diff = subprocess.check_output(["git", *args], cwd=root, timeout=15)
            changed.update(os.fsdecode(name) for name in diff.split(b"\0") if name)
        # A pre-existing edit may be committed unchanged, or restored to a clean file.
        for name in baseline.keys() - after.keys():
            if file_signature(root / name) == baseline[name].split(":", 1)[1]:
                changed.discard(name)
            else:
                changed.add(name)
        return sorted(changed)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def format_attribution_markdown(records: list[dict[str, Any]]) -> str:
    if not records:
        return ""
    lines: list[str] = []
    for rec in records:
        ev = str(rec.get("event") or "")
        ts = str(rec.get("timestamp") or "")
        if ev == "takeover_completed":
            agent = rec.get("target") or "agent"
            model = rec.get("model") or "default"
            mode = rec.get("mode") or "fresh"
            code = rec.get("exit_code")
            sh = str(rec.get("start_head") or "")[:8]
            eh = str(rec.get("end_head") or "")[:8]
            head_span = f"{sh}..{eh}" if (sh and eh and sh != eh) else (eh or sh or "HEAD")
            files = rec.get("files_touched") or []
            file_note = f", files={len(files)} ({', '.join(files[:4])}{'…' if len(files) > 4 else ''})" if files else ""
            lines.append(f"- `{ts}` **{agent}** (`{model}`, `{mode}`, exit={code}) @ `{head_span}`{file_note}")
        elif ev == "handoff_started":
            frm = rec.get("from_agent") or "?"
            to = rec.get("target") or "?"
            sh = str(rec.get("start_head") or "")[:8]
            lines.append(f"- `{ts}` handoff `{frm} -> {to}` @ `{sh}`")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Checkpoint Management (.anticx/checkpoint.json)
# ---------------------------------------------------------------------------


def load_checkpoint(root: Path) -> dict[str, Any]:
    path = root / ANTICX_DIRNAME / "checkpoint.json"
    data = read_json_file(path)
    live_head = git_output(root, ["rev-parse", "HEAD"])
    if data and matches_worktree(root, data.get("worktree")):
        data.setdefault("version", 1)
        data.setdefault("worktree", str(root))
        data.setdefault("base_head", data.get("head") or live_head)
        data.setdefault("status", "")
        data.setdefault("decisions", [])
        data.setdefault("blockers", [])
        data.setdefault("verify_commands", [])
        return data
    return {
        "version": 1,
        "worktree": str(root),
        "branch": git_output(root, ["rev-parse", "--abbrev-ref", "HEAD"]),
        "base_head": live_head,
        "head": live_head,
        "status": "",
        "decisions": [],
        "blockers": [],
        "verify_commands": [],
        "updated_by": None,
        "updated_at": None,
    }


def get_checkpoint_snapshot(root: Path, include_git_status: bool = True) -> dict[str, Any]:
    cp = load_checkpoint(root)
    live_branch = git_output(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    live_head = git_output(root, ["rev-parse", "HEAD"])
    recorded_head = cp.get("head") or ""
    result = dict(cp)
    result["current_branch"] = live_branch
    result["current_head"] = live_head
    result["head_changed_since_checkpoint"] = bool(recorded_head and live_head and recorded_head != live_head)
    if include_git_status:
        result["git_status_short"] = git_output(root, ["status", "-sb"])
    history = read_attribution_history(root, limit=5)
    if history:
        result["recent_attribution"] = history
    return result


def next_decision_id(decisions: list[dict[str, Any]]) -> str:
    highest = 0
    for item in decisions:
        raw_id = str(item.get("id", ""))
        match = re.fullmatch(r"D-(\d+)", raw_id)
        if match:
            highest = max(highest, int(match.group(1)))
    return f"D-{highest + 1:03d}"


def update_checkpoint_data(
    root: Path,
    *,
    status: str | None = None,
    decisions: list[str] | None = None,
    blockers: list[str] | None = None,
    clear_blockers: bool = False,
    verify_commands: list[str] | None = None,
    base_ref: str | None = None,
    author: str | None = None,
) -> dict[str, Any]:
    anticx_dir = ensure_anticx_dir(root)
    cp = load_checkpoint(root)
    now = utc_now_iso()
    actor = (author or "agent").strip() or "agent"
    live_head = git_output(root, ["rev-parse", "HEAD"])

    if base_ref:
        resolved_base = git_output(root, ["rev-parse", f"{base_ref}^{{commit}}"])
        if resolved_base:
            cp["base_head"] = resolved_base
    elif not cp.get("base_head") and live_head:
        cp["base_head"] = live_head

    if status is not None:
        cp["status"] = redact_secrets(status.strip())

    existing_decisions: list[dict[str, Any]] = [
        d for d in cp.get("decisions", []) if isinstance(d, dict) and d.get("summary")
    ]
    for raw in decisions or []:
        text = redact_secrets(raw.strip())
        if not text:
            continue
        match = DECISION_ID_RE.match(text)
        if match:
            dec_id, summary = match.group(1).upper(), match.group(2).strip()
            replaced = False
            for item in existing_decisions:
                if str(item.get("id", "")).upper() == dec_id:
                    item["summary"] = summary
                    item["author"] = actor
                    item["updated_at"] = now
                    replaced = True
                    break
            if not replaced:
                existing_decisions.append(
                    {"id": dec_id, "summary": summary, "author": actor, "updated_at": now}
                )
        else:
            if not any(str(item.get("summary", "")).strip() == text for item in existing_decisions):
                existing_decisions.append(
                    {
                        "id": next_decision_id(existing_decisions),
                        "summary": text,
                        "author": actor,
                        "updated_at": now,
                    }
                )
    cp["decisions"] = existing_decisions

    if clear_blockers:
        cp["blockers"] = []
    if blockers is not None:
        cp["blockers"] = [redact_secrets(b.strip()) for b in blockers if b.strip()]
    if verify_commands is not None:
        cp["verify_commands"] = [redact_secrets(c.strip()) for c in verify_commands if c.strip()]

    cp["worktree"] = str(root)
    cp["branch"] = git_output(root, ["rev-parse", "--abbrev-ref", "HEAD"])
    cp["head"] = live_head
    cp["updated_by"] = actor
    cp["updated_at"] = now

    atomic_write_json(anticx_dir / "checkpoint.json", cp)
    return cp


# ---------------------------------------------------------------------------
# Item 3: Orca-Style Blind Review Pack (Anchored at base_head)
# ---------------------------------------------------------------------------


def build_blind_review_pack(
    root: Path,
    *,
    base_ref: str | None = None,
    goal: str | None = None,
    max_diff_chars: int = DEFAULT_REVIEW_DIFF_BUDGET,
    save_file: bool = True,
) -> dict[str, Any]:
    anticx_dir = ensure_anticx_dir(root)
    cp = load_checkpoint(root)
    live_branch = git_output(root, ["rev-parse", "--abbrev-ref", "HEAD"]) or "HEAD"
    live_head = git_output(root, ["rev-parse", "HEAD"]) or "UNBORN"

    anchor = ""
    if base_ref and git_ref_exists(root, base_ref):
        anchor = git_output(root, ["rev-parse", f"{base_ref}^{{commit}}"])
    elif cp.get("base_head") and git_ref_exists(root, str(cp["base_head"])):
        anchor = str(cp["base_head"])
    elif git_ref_exists(root, "HEAD"):
        dirty = bool(git_output(root, ["status", "--porcelain", "-uno"]))
        if not dirty and git_ref_exists(root, "HEAD~1"):
            anchor = git_output(root, ["rev-parse", "HEAD~1"])
        else:
            anchor = live_head

    commit_log = (
        git_output(root, ["log", "--oneline", f"{anchor}..HEAD"])
        if (anchor and anchor != live_head)
        else ""
    )
    diff_stat = git_output(root, ["diff", "--stat", anchor]) if anchor else git_output(root, ["diff", "--stat"])
    raw_diff = git_output(root, ["diff", anchor], timeout=15) if anchor else git_output(root, ["diff"], timeout=15)
    untracked = [
        ln.strip()
        for ln in git_output(root, ["ls-files", "--others", "--exclude-standard"]).splitlines()
        if ln.strip()
    ]

    # Untracked files may be local notes, credentials or links outside this worktree.
    redacted_diff = truncate_middle(redact_secrets(raw_diff) or "(no tracked diff detected)", max(1000, max_diff_chars))

    cp_md = format_checkpoint_markdown(cp)
    goal_section = redact_secrets(goal.strip()) if goal and goal.strip() else ""

    lines = [
        "# AntiCX Independent Blind Review Pack",
        "",
        "> Local review only. Sharing private material requires explicit user authorization for the destination and scope.",
        "",
        "## Reviewer Contract (No Coder Chain-of-Thought Attached)",
        "- You are performing an independent, read-only code review.",
        "- Deliberately evaluate ONLY the task requirements, agreed decisions, and actual code diff below.",
        "- Report concrete findings ordered by severity (`[P0]` blocking bug/security, `[P1]` edge-case/regression, `[P2]` maintainability/test gap) with exact `file:line` locations, or state `LGTM` with any residual verification risks.",
        "",
        "## Repository Anchor",
        f"- **Worktree**: `{root}`",
        f"- **Branch**: `{live_branch}`",
        f"- **Base Commit**: `{anchor or 'N/A'}`",
        f"- **Current HEAD**: `{live_head}`",
    ]
    if goal_section:
        lines.extend(["", "## Task Goal & Acceptance Criteria", goal_section])
    if cp_md:
        lines.extend(["", "## Agreed Checkpoint Consensus", cp_md])
    if commit_log:
        lines.extend(["", f"## Commits (`{(anchor or '')[:8]}..{live_head[:8]}`)", f"```text\n{commit_log}\n```"])
    lines.extend(
        [
            "",
            "## Diff Stat",
            f"```text\n{diff_stat or '(no tracked file diff)'}\n```",
        ]
    )
    if untracked:
        lines.extend(["", "## Untracked Files (names only, content excluded)", "\n".join(f"- `{u}`" for u in untracked[:30])])
    lines.extend(["", "## Unified Diff (Redacted)", f"```diff\n{redacted_diff}\n```", ""])

    markdown = redact_secrets("\n".join(lines))
    review_path = anticx_dir / "review-pack.md"
    if save_file:
        atomic_write_text(review_path, markdown)

    return {
        "worktree": str(root),
        "branch": live_branch,
        "base_head": anchor,
        "current_head": live_head,
        "untracked_files": untracked,
        "review_pack_path": str(review_path) if save_file else None,
        "review_pack": markdown,
    }


# ---------------------------------------------------------------------------
# Native Session Transcript & Session ID Extraction (Best-Effort + Redacted)
# ---------------------------------------------------------------------------


def clean_turn_text(text: str) -> str:
    stripped = NOISE_TAG_RE.sub("", text).strip()
    req_match = USER_REQUEST_RE.search(stripped)
    if req_match:
        stripped = req_match.group(1).strip()
    return redact_secrets(stripped)


def extract_text_from_content_items(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict):
                item_type = str(item.get("type", ""))
                if item_type in {"input_text", "output_text", "text", ""}:
                    val = item.get("text") or item.get("content")
                    if isinstance(val, str) and val.strip():
                        parts.append(val.strip())
            elif isinstance(item, str) and item.strip():
                parts.append(item.strip())
        return "\n".join(parts)
    return ""


def parse_codex_jsonl_file(path: Path, expected_root: Path | None = None) -> tuple[str | None, list[tuple[str, str]]]:
    session_id: str | None = None
    matched_cwd = expected_root is None
    turns: list[tuple[str, str]] = []

    name_uuids = UUID_RE.findall(path.stem)
    if name_uuids:
        session_id = name_uuids[-1]

    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue

                for key in ("thread_id", "session_id", "conversation_id"):
                    val = obj.get(key)
                    if isinstance(val, str) and val.strip():
                        session_id = val.strip()

                ev_type = str(obj.get("type", ""))
                payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}

                if ev_type in {"session_meta", "turn_context"}:
                    if isinstance(payload.get("id"), str) and payload["id"].strip():
                        session_id = payload["id"].strip()
                    if expected_root is not None:
                        for metadata in (payload, obj):
                            if "cwd" not in metadata:
                                continue
                            if not matches_worktree(expected_root, metadata["cwd"], allow_subdir=True):
                                return None, []
                            matched_cwd = True

                if ev_type == "response_item":
                    p_type = str(payload.get("type", ""))
                    role = str(payload.get("role", ""))
                    if p_type == "message" and role in {"user", "assistant"}:
                        txt = clean_turn_text(extract_text_from_content_items(payload.get("content")))
                        if txt and not txt.startswith("# AGENTS.md"):
                            turns.append((role, txt))
                elif ev_type == "event_msg":
                    msg_type = str(payload.get("type", ""))
                    msg = payload.get("message")
                    if msg_type == "user_message" and isinstance(msg, str):
                        txt = clean_turn_text(msg)
                        if txt:
                            turns.append(("user", txt))
                    elif msg_type == "agent_message" and isinstance(msg, str):
                        txt = clean_turn_text(msg)
                        if txt:
                            turns.append(("assistant", txt))
                elif ev_type == "item.completed":
                    item = obj.get("item")
                    if isinstance(item, dict) and item.get("type") in {"agent_message", "message"}:
                        txt = clean_turn_text(
                            item.get("text") or extract_text_from_content_items(item.get("content"))
                        )
                        if txt:
                            turns.append(("assistant", txt))
    except OSError:
        return None, []

    if not matched_cwd:
        return None, []

    deduped: list[tuple[str, str]] = []
    for role, txt in turns:
        if not deduped or deduped[-1] != (role, txt):
            deduped.append((role, txt))
    return session_id, deduped


def parse_agy_transcript_file(
    path: Path, expected_root: Path | None = None
) -> tuple[str | None, list[tuple[str, str]]]:
    conv_id: str | None = None
    for parent in path.parents:
        if UUID_RE.fullmatch(parent.name):
            conv_id = parent.name
            break

    try:
        raw_text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, []

    matched = expected_root is None
    turns: list[tuple[str, str]] = []
    for line in raw_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if expected_root is not None:
            # Never treat text, uploaded paths or command output as session ownership.
            metadata = [obj]
            if obj.get("type") in ("session_meta", "turn_context") and isinstance(obj.get("payload"), dict):
                metadata.append(obj["payload"])
            for entry in metadata:
                for key in ("cwd", "workspace_root", "workspaceRoot"):
                    if key in entry:
                        if not matches_worktree(expected_root, entry[key], allow_subdir=(key == "cwd")):
                            return None, []
                        matched = True
        source = str(obj.get("source", ""))
        step_type = str(obj.get("type", ""))
        content = obj.get("content")
        if source == "USER_EXPLICIT" and step_type == "USER_INPUT" and isinstance(content, str):
            txt = clean_turn_text(content)
            if txt:
                turns.append(("user", txt))
        elif source == "MODEL" and step_type == "PLANNER_RESPONSE" and isinstance(content, str):
            txt = clean_turn_text(content)
            if txt:
                turns.append(("assistant", txt))
    return (conv_id, turns) if matched else (None, [])


def parse_agy_result_json(path: Path) -> tuple[str | None, list[tuple[str, str]]]:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None, []
    if not raw:
        return None, []

    conv_id: str | None = None
    turns: list[tuple[str, str]] = []

    def inspect_obj(obj: dict[str, Any]) -> None:
        nonlocal conv_id
        containers = [obj]
        for nested_key in ("result", "step_update", "init"):
            nested = obj.get(nested_key)
            if isinstance(nested, dict):
                containers.append(nested)
        for container in containers:
            if conv_id is None:
                for key in ("conversationId", "conversation_id", "sessionId", "session_id", "thread_id", "id"):
                    val = container.get(key)
                    if isinstance(val, str) and UUID_RE.fullmatch(val.strip()):
                        conv_id = val.strip()
                        break
        event_name = obj.get("event")
        if event_name == "step_update":
            return
        for container in containers:
            for key in ("response", "result", "output", "text", "content", "message"):
                val = container.get(key)
                if isinstance(val, str) and val.strip():
                    turns.append(("assistant", clean_turn_text(val)))
                    return

    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            inspect_obj(parsed)
    except ValueError:
        for line in raw.splitlines():
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    inspect_obj(item)
            except ValueError:
                continue
    return conv_id, turns


def scan_codex_sessions(root: Path) -> tuple[str | None, list[tuple[str, str]], Path | None]:
    codex_home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).expanduser()
    sessions_dir = codex_home / "sessions"
    if not sessions_dir.is_dir():
        return None, [], None
    try:
        candidates = sorted(
            sessions_dir.rglob("*.jsonl"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:40]
    except OSError:
        return None, [], None

    for candidate in candidates:
        sid, turns = parse_codex_jsonl_file(candidate, expected_root=root)
        if sid or turns:
            return sid, turns, candidate
    return None, [], None


def scan_agy_sessions(root: Path) -> tuple[str | None, list[tuple[str, str]], Path | None]:
    brain_dir = Path(
        os.environ.get("ANTIGRAVITY_BRAIN_DIR", Path.home() / ".gemini/antigravity/brain")
    ).expanduser()
    if not brain_dir.is_dir():
        return None, [], None
    try:
        candidates: list[Path] = []
        for entry in brain_dir.iterdir():
            transcript = entry / ".system_generated/logs/transcript.jsonl"
            if transcript.is_file():
                candidates.append(transcript)
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None, [], None

    for candidate in candidates[:25]:
        cid, turns = parse_agy_transcript_file(candidate, expected_root=root)
        if cid or turns:
            return cid, turns, candidate
    return None, [], None


def truncate_middle(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit < 120:
        return text[:limit]
    head_len = int(limit * 0.6)
    tail_len = limit - head_len - 32
    return f"{text[:head_len].rstrip()}\n...[truncated]...\n{text[-max(1, tail_len):].lstrip()}"


def collect_worktree_focus_files(root: Path, limit: int = 40) -> list[str]:
    """Collect changed/untracked relative paths in the worktree for transcript relevance scoring."""
    try:
        res = subprocess.run(
            [
                "git",
                "status",
                "--porcelain=v1",
                "-z",
                "--untracked-files=normal",
                "--ignore-submodules=all",
            ],
            cwd=root,
            capture_output=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    entries = res.stdout.split(b"\x00")
    files: list[str] = []
    seen: set[str] = set()

    def _add_candidate(rel: str) -> None:
        if not rel or rel == ANTICX_DIRNAME or rel.startswith(f"{ANTICX_DIRNAME}/"):
            return
        if rel not in seen and len(files) < limit:
            seen.add(rel)
            files.append(rel)

    i = 0
    while i < len(entries) and len(files) < limit:
        raw = entries[i]
        i += 1
        if len(raw) < 4:
            continue
        status_xy = raw[:2]
        rel = raw[3:].decode("utf-8", errors="replace")
        _add_candidate(rel)
        if status_xy[:1] in (b"R", b"C") or status_xy[1:2] in (b"R", b"C"):
            if i < len(entries):
                old_rel = entries[i].decode("utf-8", errors="replace")
                i += 1
                _add_candidate(old_rel)
    return files


def matches_focus_file(lower_text: str, rel: str) -> bool:
    rel_l = rel.lower()
    if "/" in rel_l:
        pat = rf"(?<![a-z0-9_.-]){re.escape(rel_l)}(?![a-z0-9_])"
        if re.search(pat, lower_text):
            return True
    base_l = Path(rel).name.lower()
    if not base_l:
        return False
    has_distinctive_char = ("." in base_l) or any(
        (not ch.isascii()) or ch.isdigit() or ch in " _-"
        for ch in base_l
    )
    if has_distinctive_char:
        if len(base_l) < 3:
            return False
        return bool(re.search(rf"(?<![a-z0-9_]){re.escape(base_l)}(?![a-z0-9_])", lower_text))
    if len(base_l) < 4:
        return False
    return bool(re.search(rf"[`'\".\\/]{re.escape(base_l)}(?:[`'\"\\/:.,;\s)\]}}]|$)", lower_text))


def score_transcript_turn(role: str, text: str, focus_files: list[str] | None = None) -> int:
    """Fast local rule-based relevance score for choosing high-signal middle turns."""
    stripped = text.strip()
    if not stripped:
        return -5
    if TRANSCRIPT_BOILERPLATE_RE.match(stripped):
        return -4

    score = 0
    lower = stripped.lower()
    if focus_files:
        file_hits = 0
        for rel in focus_files:
            if matches_focus_file(lower, rel):
                file_hits += 1
                if file_hits >= 3:
                    break
        score += file_hits * 4

    if TRANSCRIPT_ERROR_RE.search(stripped):
        score += 5
    if TRANSCRIPT_CONSTRAINT_RE.search(stripped):
        score += 5 if role == "user" else 2
    if TRANSCRIPT_CODE_REF_RE.search(stripped):
        score += 2

    if score == 0:
        if len(stripped) < 24:
            score -= 2
        elif role == "assistant" and len(stripped) > 3000:
            score -= 2
    return score


def format_transcript_budget(
    turns: list[tuple[str, str]],
    *,
    source_label: str,
    session_id: str | None = None,
    max_chars: int = DEFAULT_TRANSCRIPT_BUDGET,
    tail_turns: int = DEFAULT_TAIL_TURNS,
    query: str | None = None,
    focus_files: list[str] | None = None,
) -> str:
    if not turns:
        return ""

    header_parts = [f"Source: {source_label}"]
    if session_id:
        header_parts.append(f"Session: {session_id}")
    header = " | ".join(header_parts)

    first_user_idx = next((i for i, (r, _) in enumerate(turns) if r == "user"), 0)
    turn_scores: dict[int, int] = {}

    if query:
        needle = query.lower()
        matched_indices: list[int] = []
        for idx, (_, txt) in enumerate(turns):
            if needle in txt.lower():
                for neighbor in (idx - 1, idx, idx + 1):
                    if 0 <= neighbor < len(turns) and neighbor not in matched_indices:
                        matched_indices.append(neighbor)
        if not matched_indices:
            return f"({header}) No transcript turns matched query: {query!r}"
        selected = [(idx, turns[idx][0], turns[idx][1]) for idx in matched_indices]
    else:
        total_slots = max(1, tail_turns)
        if len(turns) <= total_slots + 1:
            tail_start = max(0, len(turns) - total_slots)
            indices = [first_user_idx] if first_user_idx < tail_start else []
            indices.extend(range(tail_start, len(turns)))
        else:
            recent_keep = min(max(2, total_slots // 2), total_slots)
            tail_start = max(0, len(turns) - recent_keep)
            extra_slots = max(0, total_slots - recent_keep)

            chosen: set[int] = set(range(tail_start, len(turns)))
            if first_user_idx < tail_start:
                chosen.add(first_user_idx)

            middle_candidates = [i for i in range(first_user_idx + 1, tail_start) if i not in chosen]
            scored_middle: list[tuple[int, int]] = []
            for idx in middle_candidates:
                sc = score_transcript_turn(turns[idx][0], turns[idx][1], focus_files)
                turn_scores[idx] = sc
                if sc > 0:
                    scored_middle.append((sc, idx))
            scored_middle.sort(key=lambda item: (item[0], item[1]), reverse=True)
            for _, idx in scored_middle[:extra_slots]:
                chosen.add(idx)

            # Backfill remaining slots with the most recent unselected middle turns
            remaining_slots = extra_slots - min(extra_slots, len(scored_middle))
            if remaining_slots > 0:
                for idx in reversed(middle_candidates):
                    if idx not in chosen:
                        chosen.add(idx)
                        remaining_slots -= 1
                        if remaining_slots <= 0:
                            break
            indices = sorted(chosen)

        selected = [(idx, turns[idx][0], turns[idx][1]) for idx in indices]

    blocks: list[str] = [f"### Conversation Slice ({header})"]
    used = len(blocks[0])

    weights: list[float] = []
    for idx, role, txt in selected:
        if query:
            weights.append(1.0)
            continue
        sc = turn_scores.get(idx)
        if sc is None:
            sc = score_transcript_turn(role, txt, focus_files)
            turn_scores[idx] = sc
        if idx == first_user_idx or idx == len(turns) - 1 or sc >= 4:
            weights.append(1.5)
        elif sc < 0:
            weights.append(0.6)
        else:
            weights.append(1.0)

    total_weight = sum(weights) or float(len(selected))
    usable_budget = max(800, max_chars - used - len(selected) * 32)
    single_turn_ceiling = max(600, int(max_chars * 0.45))

    for pos, (idx, role, txt) in enumerate(selected):
        label = (
            "Initial User Goal"
            if (not query and role == "user" and idx == first_user_idx)
            else f"Turn #{idx + 1} ({role})"
        )
        remaining = max_chars - used - len(label) - 16
        if remaining <= 80:
            break
        weighted_cap = int(usable_budget * (weights[pos] / total_weight))
        per_turn_cap = max(360, min(single_turn_ceiling, weighted_cap))
        body = truncate_middle(redact_secrets(txt), min(per_turn_cap, remaining))
        block = f"\n#### {label}\n{body}\n"
        blocks.append(block)
        used += len(block)

    return "".join(blocks).strip()


# ---------------------------------------------------------------------------
# Session Mapping Ledger (sessions.json)
# ---------------------------------------------------------------------------


def session_ledger_paths(root: Path, state_dir: Path | None = None) -> list[Path]:
    paths = [root / ANTICX_DIRNAME / "sessions.json"]
    if state_dir is not None:
        paths.insert(0, state_dir / f"{worktree_scope(root)}-sessions.json")
    return paths


def load_session_ledger(root: Path, state_dir: Path | None = None) -> dict[str, Any]:
    for candidate in session_ledger_paths(root, state_dir):
        data = read_json_file(candidate)
        if data and isinstance(data.get("sessions"), dict) and matches_worktree(root, data.get("worktree")):
            # Older versions could infer a session ID from a path mentioned in prose.
            # Recover only from a verified run, or a new native metadata match.
            if data.get("scope_version") != 2:
                for entry in data["sessions"].values():
                    if isinstance(entry, dict):
                        entry.pop("session_id", None)
            return data
    return {"worktree": str(root), "sessions": {}, "last_handoff": None}


def save_session_ledger(root: Path, ledger: dict[str, Any], state_dir: Path | None = None) -> None:
    ensure_anticx_dir(root)
    ledger["worktree"] = str(root)
    ledger["scope_version"] = 2
    for target_path in session_ledger_paths(root, state_dir):
        try:
            atomic_write_json(target_path, ledger)
        except OSError:
            pass


def extract_run_session_id(target: str, run_dir: Path) -> str | None:
    if target == "codex":
        result_file = run_dir / "result.jsonl"
        if result_file.is_file():
            sid, _ = parse_codex_jsonl_file(result_file, expected_root=None)
            return sid
    else:
        result_file = run_dir / "result.json"
        if result_file.is_file():
            cid, _ = parse_agy_result_json(result_file)
            return cid
    return None


def refresh_ledger_from_previous_runs(root: Path, ledger: dict[str, Any]) -> dict[str, Any]:
    sessions = ledger.setdefault("sessions", {})
    for agent in ("codex", "agy"):
        entry = sessions.get(agent)
        if not isinstance(entry, dict):
            continue
        if not entry.get("session_id") and entry.get("last_run_dir"):
            run_dir = Path(str(entry["last_run_dir"]))
            if not verified_run(root, run_dir, agent):
                continue
            sid = extract_run_session_id(agent, run_dir)
            if sid:
                entry["session_id"] = sid
                entry["updated_at"] = utc_now_iso()
    return ledger


# ---------------------------------------------------------------------------
# Automatic Context Packing & Transcript Reader
# ---------------------------------------------------------------------------


def read_scoped_cache(root: Path) -> str:
    path = root / ANTICX_DIRNAME / "last-transcript.md"
    try:
        if path.is_symlink():
            return ""
        header, _, body = path.read_text(encoding="utf-8").partition("\n")
        if header.startswith("Worktree: ") and matches_worktree(root, json.loads(header[10:])):
            return redact_secrets(body)
    except (OSError, ValueError):
        pass
    return ""


def filter_cached_transcript(text: str, query: str) -> str:
    needle = query.lower()
    if "\n#### " in text:
        parts = text.split("\n#### ")
        header = parts[0] if parts[0].lstrip().startswith("### ") else ""
        turns = [f"#### {chunk}" for chunk in parts[1:] if needle in chunk.lower()]
        if turns:
            return (f"{header}\n\n" if header else "") + "\n\n".join(turns)
        return f"No cached turns matched query: {query!r}"
    lines = [ln for ln in text.splitlines() if needle in ln.lower()]
    return "\n".join(lines) if lines else f"No cached turns matched query: {query!r}"


def collect_transcript_for_worktree(
    root: Path,
    *,
    preferred_agent: str | None = None,
    source: str = "auto",
    max_chars: int = DEFAULT_TRANSCRIPT_BUDGET,
    tail_turns: int = DEFAULT_TAIL_TURNS,
    query: str | None = None,
) -> dict[str, Any]:
    cached_path = root / ANTICX_DIRNAME / "last-transcript.md"
    if source == "cached":
        text = read_scoped_cache(root)
        if query and text:
            text = filter_cached_transcript(text, query)
        return {
            "source": "cached",
            "session_id": None,
            "transcript": text[:max_chars],
            "cached_path": str(cached_path) if cached_path.is_file() else None,
        }

    order: list[str]
    if source in {"codex", "agy", "last_run"}:
        order = [source]
    else:
        if preferred_agent == "codex":
            order = ["codex", "last_run", "agy"]
        elif preferred_agent == "agy":
            order = ["agy", "last_run", "codex"]
        else:
            order = ["codex", "agy", "last_run"]

    focus_files = collect_worktree_focus_files(root)

    for item in order:
        if item == "codex":
            sid, turns, log_path = scan_codex_sessions(root)
            if turns:
                formatted = format_transcript_budget(
                    turns,
                    source_label="codex-native",
                    session_id=sid,
                    max_chars=max_chars,
                    tail_turns=tail_turns,
                    query=query,
                    focus_files=focus_files,
                )
                return {
                    "source": "codex",
                    "session_id": sid,
                    "log_path": str(log_path) if log_path else None,
                    "turns_count": len(turns),
                    "transcript": formatted,
                }
        elif item == "agy":
            cid, turns, log_path = scan_agy_sessions(root)
            if turns:
                formatted = format_transcript_budget(
                    turns,
                    source_label="agy-native",
                    session_id=cid,
                    max_chars=max_chars,
                    tail_turns=tail_turns,
                    query=query,
                    focus_files=focus_files,
                )
                return {
                    "source": "agy",
                    "session_id": cid,
                    "log_path": str(log_path) if log_path else None,
                    "turns_count": len(turns),
                    "transcript": formatted,
                }
        elif item == "last_run":
            ledger = load_session_ledger(root)
            last = ledger.get("last_handoff")
            if isinstance(last, dict) and last.get("run_dir"):
                rdir = Path(str(last["run_dir"]))
                rtarget = str(last.get("target", ""))
                if not verified_run(root, rdir, rtarget):
                    continue
                if rtarget == "codex" and (rdir / "result.jsonl").is_file():
                    sid, turns = parse_codex_jsonl_file(rdir / "result.jsonl", expected_root=None)
                elif rtarget == "agy" and (rdir / "result.json").is_file():
                    sid, turns = parse_agy_result_json(rdir / "result.json")
                else:
                    sid, turns = None, []
                if not turns and (rdir / "last_message.txt").is_file():
                    try:
                        msg = clean_turn_text((rdir / "last_message.txt").read_text(encoding="utf-8"))
                        if msg:
                            turns = [("assistant", msg)]
                    except OSError:
                        pass
                if turns:
                    formatted = format_transcript_budget(
                        turns,
                        source_label=f"takeover-{rtarget or 'run'}",
                        session_id=sid,
                        max_chars=max_chars,
                        tail_turns=tail_turns,
                        query=query,
                        focus_files=focus_files,
                    )
                    return {
                        "source": "last_run",
                        "session_id": sid,
                        "log_path": str(rdir),
                        "turns_count": len(turns),
                        "transcript": formatted,
                    }

    if source == "auto" and cached_path.is_file():
        cached = collect_transcript_for_worktree(root, source="cached", max_chars=max_chars, query=query)
        if cached["transcript"]:
            return cached

    return {"source": "none", "session_id": None, "transcript": ""}


def format_checkpoint_markdown(cp: dict[str, Any]) -> str:
    lines: list[str] = []
    status = str(cp.get("status") or "").strip()
    if status:
        lines.append(f"- **Status**: {status}")
    base_head = str(cp.get("base_head") or "").strip()
    if base_head:
        lines.append(f"- **Base Commit**: `{base_head[:12]}`")
    decisions = cp.get("decisions") or []
    if decisions:
        lines.append("- **Decisions**:")
        for item in decisions:
            if isinstance(item, dict) and item.get("summary"):
                lines.append(f"  - `{item.get('id', 'D-???')}`: {item['summary']}")
    blockers = cp.get("blockers") or []
    if blockers:
        lines.append("- **Blockers**:")
        for b in blockers:
            lines.append(f"  - {b}")
    verify_cmds = cp.get("verify_commands") or []
    if verify_cmds:
        lines.append("- **Verify Commands**: " + ", ".join(f"`{c}`" for c in verify_cmds))
    return "\n".join(lines)


def pack_worktree_context(
    root: Path,
    *,
    handoff_arg: Path | None,
    target: str,
    test_output_path: Path | None = None,
    source_session_override: str | None = None,
    state_dir: Path | None = None,
    update_outgoing_ledger: bool = True,
) -> dict[str, Any]:
    anticx_dir = ensure_anticx_dir(root)
    outgoing_agent = "codex" if target == "agy" else "agy"
    # A copied state directory can also contain an unscoped handoff or test log.
    for name in ("checkpoint.json", "sessions.json"):
        state = read_json_file(anticx_dir / name)
        if state and not matches_worktree(root, state.get("worktree")):
            raise ValueError(f".anticx/{name} 的工作区归属不匹配，已停止打包并保留现有文件。")
    for name in ("handoff.md", "last-test.log", "history.jsonl"):
        if (anticx_dir / name).is_symlink():
            raise ValueError(f".anticx/{name} 是符号链接，无法确认交接材料归属。")

    branch = git_output(root, ["rev-parse", "--abbrev-ref", "HEAD"]) or "HEAD"
    head = git_output(root, ["rev-parse", "HEAD"]) or "UNBORN"
    status_sb = git_output(root, ["status", "-sb"]) or "(clean)"
    diff_stat = git_output(root, ["diff", "--stat"]) or "(no unstaged changes)"
    staged_stat = git_output(root, ["diff", "--cached", "--stat"]) or "(no staged changes)"
    recent_commits = git_output(root, ["log", "-n", "5", "--oneline", "--decorate"]) or "(no commits)"

    # Ensure checkpoint has base_head anchored on first pack/handoff
    cp = load_checkpoint(root)
    if not (anticx_dir / "checkpoint.json").is_file() and head != "UNBORN":
        cp["base_head"] = head
        atomic_write_json(anticx_dir / "checkpoint.json", cp)
    cp_md = format_checkpoint_markdown(cp)
    attribution_md = format_attribution_markdown(read_attribution_history(root, limit=5))

    test_log_text = ""
    candidate_test_log = test_output_path or (anticx_dir / "last-test.log")
    if candidate_test_log and candidate_test_log.is_file():
        try:
            raw_test = candidate_test_log.read_text(encoding="utf-8", errors="replace").strip()
            if raw_test:
                test_log_text = redact_secrets(raw_test[-4000:])
        except OSError:
            pass

    transcript_info = collect_transcript_for_worktree(
        root,
        preferred_agent=outgoing_agent,
        source="auto",
        max_chars=DEFAULT_TRANSCRIPT_BUDGET,
        tail_turns=DEFAULT_TAIL_TURNS,
    )
    transcript_slice = redact_secrets(str(transcript_info.get("transcript") or "").strip())
    if transcript_slice:
        header = "Worktree: " + json.dumps(str(root), ensure_ascii=False)
        atomic_write_text(anticx_dir / "last-transcript.md", f"{header}\n{transcript_slice}\n")

    ledger = refresh_ledger_from_previous_runs(root, load_session_ledger(root, state_dir))
    if update_outgoing_ledger:
        outgoing_sid = source_session_override or (
            transcript_info.get("session_id") if transcript_info.get("source") == outgoing_agent else None
        )
        if not outgoing_sid:
            if outgoing_agent == "codex":
                outgoing_sid, _, _ = scan_codex_sessions(root)
            else:
                outgoing_sid, _, _ = scan_agy_sessions(root)

        sessions = ledger.setdefault("sessions", {})
        prev_out_entry = sessions.get(outgoing_agent) if isinstance(sessions.get(outgoing_agent), dict) else {}
        if outgoing_sid or prev_out_entry:
            updated_out = dict(prev_out_entry)
            if outgoing_sid:
                updated_out["session_id"] = outgoing_sid
            updated_out["head_at_handoff"] = head
            updated_out["updated_at"] = utc_now_iso()
            sessions[outgoing_agent] = updated_out
            save_session_ledger(root, ledger, state_dir)

    if handoff_arg is None:
        handoff_path = anticx_dir / "handoff.md"
    else:
        resolved_arg = handoff_arg.expanduser()
        if not resolved_arg.is_absolute():
            resolved_arg = (Path.cwd() / resolved_arg).resolve()
        else:
            resolved_arg = resolved_arg.resolve()
        if root not in resolved_arg.parents:
            raise ValueError("The handoff Markdown must be inside the current task worktree")
        handoff_path = resolved_arg

    existing_handoff = ""
    if handoff_path.is_file():
        try:
            existing_handoff = handoff_path.read_text(encoding="utf-8").strip()
        except OSError:
            existing_handoff = ""

    handoff_was_auto_created = False
    handoff_is_short = len(existing_handoff) < SHORT_HANDOFF_THRESHOLD

    pack_sections = [
        "# AntiCX Auto Context Pack",
        f"- **Generated At**: `{utc_now_iso()}`",
        f"- **Worktree**: `{root}`",
        f"- **Branch**: `{branch}`",
        f"- **HEAD**: `{head}`",
        f"- **Outgoing -> Target**: `{outgoing_agent} -> {target}`",
    ]
    if cp_md:
        pack_sections.extend(["", "## Checkpoint Consensus", cp_md])
    if attribution_md:
        pack_sections.extend(["", "## Recent AI Attribution Trail", attribution_md])
    pack_sections.extend(
        [
            "",
            "## Git Status (`git status -sb`)",
            f"```text\n{status_sb}\n```",
            "",
            "## Unstaged Diff (`git diff --stat`)",
            f"```text\n{diff_stat}\n```",
            "",
            "## Staged Diff (`git diff --cached --stat`)",
            f"```text\n{staged_stat}\n```",
            "",
            "## Recent Commits",
            f"```text\n{recent_commits}\n```",
        ]
    )
    if test_log_text:
        pack_sections.extend(
            [
                "",
                "## Latest Test / Verification Output (Redacted)",
                f"```text\n{test_log_text}\n```",
            ]
        )

    if handoff_is_short and transcript_slice:
        pack_sections.extend(
            [
                "",
                "## Fallback Session Transcript Slice (Auto-Extracted & Redacted)",
                transcript_slice,
            ]
        )
    elif transcript_slice:
        pack_sections.extend(
            [
                "",
                "## On-Demand Transcript Lookup",
                "Detailed dialogue slice is cached at `.anticx/last-transcript.md` "
                "(or query via MCP `read_handoff_transcript` / `takeover.py transcript`).",
            ]
        )

    context_pack_path = anticx_dir / "context-pack.md"
    context_pack_content = "\n".join(pack_sections) + "\n"
    atomic_write_text(context_pack_path, context_pack_content)

    if not handoff_path.is_file():
        handoff_was_auto_created = True
        auto_handoff_lines = [
            "# Handoff Brief (Auto-Generated Fallback)",
            "",
            f"- **Worktree**: `{root}`",
            f"- **Branch / HEAD**: `{branch}` @ `{head}`",
            f"- **Direction**: `{outgoing_agent}` -> `{target}`",
            "",
            "## Current Progress & Decisions",
            cp_md
            if cp_md
            else "- Auto-generated during low-quota / immediate handoff; see `.anticx/context-pack.md` for live repo snapshot and session transcript slice.",
            "",
            "## Remaining Work & Verification",
            "- Inspect `.anticx/context-pack.md` and uncommitted changes, continue remaining implementation, run tests, and update this file and `.anticx/checkpoint.json`.",
            "",
        ]
        atomic_write_text(handoff_path, "\n".join(auto_handoff_lines))

    return {
        "handoff_path": handoff_path,
        "context_pack_path": context_pack_path,
        "handoff_auto_created": handoff_was_auto_created,
        "handoff_short_fallback": handoff_is_short and bool(transcript_slice),
        "outgoing_agent": outgoing_agent,
        "branch": branch,
        "head": head,
        "ledger": ledger,
    }


def build_delta_summary(root: Path, base_head: str | None, current_head: str) -> str:
    sections: list[str] = []
    if base_head and current_head and base_head != current_head and base_head != "UNBORN":
        commit_log = git_output(root, ["log", "--oneline", f"{base_head}..{current_head}"])
        diff_between = git_output(root, ["diff", "--stat", f"{base_head}..{current_head}"])
        if commit_log:
            sections.append(f"期间新增提交 ({base_head[:8]}..{current_head[:8]}):\n{commit_log}")
        if diff_between:
            sections.append(f"期间提交文件变更统计:\n{diff_between}")
    status_sb = git_output(root, ["status", "-sb"])
    unstaged = git_output(root, ["diff", "--stat"])
    if status_sb:
        sections.append(f"当前工作区状态:\n{status_sb}")
    if unstaged:
        sections.append(f"当前未提交改动:\n{unstaged}")
    cp = load_checkpoint(root)
    cp_md = format_checkpoint_markdown(cp)
    if cp_md:
        sections.append(f"最新 Checkpoint 共识:\n{cp_md}")
    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# CLI Resolution & Command Builders
# ---------------------------------------------------------------------------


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
        appdata = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        fallbacks = [local / "agy/bin/agy.exe", appdata / "npm/agy.cmd", *fallbacks]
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
        appdata = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        fallbacks = [local / "Programs/OpenAI/Codex/bin/codex.exe", appdata / "npm/codex.cmd", *fallbacks]
    return resolve_executable("codex", env, "CODEX_BIN", fallbacks)


def valid_agy_model(model: str) -> bool:
    return (
        bool(re.fullmatch(r"[a-z][a-z0-9]+(?:[.-][a-z0-9]+)+", model))
        and "orchestrator" not in model.split("-")
    )


def parse_agy_model_ids(output: str) -> set[str]:
    cleaned = ANSI_ESCAPE_RE.sub("", output)
    ids: set[str] = set()
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        token = line.split("\t", 1)[0].strip() if "\t" in line else line.split(None, 1)[0].strip()
        if valid_agy_model(token):
            ids.add(token)
    return ids


def _report_command_error(parser: argparse.ArgumentParser | None, message: str) -> None:
    if parser is not None:
        parser.error(message)
    raise ValueError(message)


def build_agy_command(
    parser: argparse.ArgumentParser | None,
    env: dict[str, str],
    explicit_model: str | None,
    prompt: str,
    *,
    resume_session_id: str | None = None,
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
    review: bool = False,
) -> tuple[list[str], str | None]:
    agy = resolve_agy_bin(env)
    if agy is None:
        _report_command_error(parser, "Antigravity CLI is unavailable")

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
            _report_command_error(parser, "Choose a standalone Antigravity model ID.")
        try:
            listed = subprocess.run(
                [str(agy), "models"],
                cwd=Path.home(),
                env=env,
                text=True,
                capture_output=True,
                timeout=20,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            _report_command_error(parser, "Cannot confirm the available Antigravity models.")
        ids = parse_agy_model_ids(listed.stdout)
        if model not in ids:
            _report_command_error(parser, "The selected Antigravity model or effort is unavailable.")

    cmd = [
        str(agy),
        "--no-server",
        "--mode",
        "plan" if review else "auto",
        "--sandbox",
        "--settings",
        '{"useG1Credits":false,"modelProvider":""}',
    ]
    if review:
        cmd.append("--disable-slash-commands")
    if model is not None:
        cmd.extend(["--model", model])
    if resume_session_id:
        cmd.extend(["--resume", resume_session_id])
    cmd.extend(["--output-format", "stream-json", "--print-timeout", f"{timeout_seconds}s", "-p", prompt])
    return cmd, model


def build_codex_command(
    parser: argparse.ArgumentParser | None,
    env: dict[str, str],
    explicit_model: str | None,
    explicit_effort: str | None,
    prompt: str,
    last_message: Path,
    *,
    resume_session_id: str | None = None,
) -> tuple[list[str], str | None]:
    codex = resolve_codex_bin(env)
    if codex is None:
        _report_command_error(parser, "Codex CLI is unavailable")

    # This flag selects both workspace-write and automatic approval review.
    cmd = [str(codex), "exec", "--approve-for-me"]
    if resume_session_id:
        cmd.extend(["resume", resume_session_id])
    cmd.extend(["--json", "-o", str(last_message)])
    if explicit_model:
        cmd.extend(["--model", explicit_model])
    if explicit_effort:
        cmd.extend(["--effort", explicit_effort])
    cmd.append(prompt)
    return cmd, explicit_model


# ---------------------------------------------------------------------------
# Background Supervisor Worker (Resume -> Fresh Fallback + Feed + Attribution)
# ---------------------------------------------------------------------------


def worktree_fingerprint(root: Path) -> str | None:
    """Compare HEAD, index, dirty and untracked content without saving file bodies."""
    try:
        status, files = dirty_snapshot(root)
        digest = hashlib.sha256(status)
        for rel, signature in sorted(files.items()):
            digest.update(os.fsencode(rel) + b"\0" + signature.encode())
        for name in ("handoff.md", "checkpoint.json", "context-pack.md"):
            digest.update(file_signature(root / ANTICX_DIRNAME / name).encode())
        return digest.hexdigest()
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def should_fallback_to_fresh(
    exit_code: int,
    combined_output: str,
    before_fp: str | None,
    after_fp: str | None,
) -> bool:
    if exit_code <= 0 or not before_fp or before_fp != after_fp:
        return False
    if QUOTA_ERROR_RE.search(combined_output):
        return False
    # Fail closed on evidence of tool activity, responses, or unknown output.
    # An unchanged Git snapshot alone cannot rule out external side effects.
    recognized = False
    for line in combined_output.splitlines():
        message = line.strip()
        if not message:
            continue
        if message.startswith("{"):
            try:
                event = json.loads(message)
            except ValueError:
                return False
            kind = event.get("type") or event.get("event")
            if kind in ("thread.started", "turn.started", "init"):
                continue
            if kind not in ("error", "turn.failed"):
                return False
            error = event.get("error") or event
            if isinstance(error, dict):
                message = error.get("message") or error.get("code")
            else:
                message = error
        if not isinstance(message, str) or not RESUME_FALLBACK_ERROR_RE.match(message):
            return False
        recognized = True
    return recognized


def read_file_tail(path: Path, max_bytes: int = 65536) -> str:
    if not path.is_file():
        return ""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - max_bytes), os.SEEK_SET)
            data = handle.read(max_bytes)
        return data.decode("utf-8", errors="replace")
    except OSError:
        return ""


def find_quota_error_evidence(stdout_text: str, stderr_text: str = "") -> str | None:
    """Detect provider quota / 429 exhaustion without false-matching ordinary code, diffs, or test assertions."""
    for raw_line in reversed(stderr_text.splitlines()):
        line = ANSI_ESCAPE_RE.sub("", raw_line).strip()
        if not line or line.startswith("[anticx]"):
            continue
        if PROVIDER_QUOTA_ERROR_RE.search(line):
            return compact_one_line(line, limit=160)

    non_empty = [ANSI_ESCAPE_RE.sub("", ln).strip() for ln in stdout_text.splitlines() if ln.strip()]
    for line in reversed(non_empty[-40:]):
        if line.startswith("{"):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type") or event.get("event")
            err = event.get("error")
            is_err = bool(event.get("is_error")) or kind in ("error", "turn.failed") or err is not None
            if not is_err:
                continue
            candidates: list[str] = []
            if isinstance(err, dict):
                for k in ("message", "code", "type", "details"):
                    if isinstance(err.get(k), str):
                        candidates.append(err[k])
            elif isinstance(err, str):
                candidates.append(err)
            for k in ("message", "error_message", "reason"):
                if isinstance(event.get(k), str):
                    candidates.append(event[k])
            joined = " ".join(candidates)
            if joined and PROVIDER_QUOTA_ERROR_RE.search(joined):
                return compact_one_line(joined, limit=160)
            continue
        if PLAIN_ERROR_PREFIX_RE.search(line) and PROVIDER_QUOTA_ERROR_RE.search(line):
            return compact_one_line(line, limit=160)
    return None


def is_quota_exhaustion_error(exit_code: int, stdout_text: str, stderr_text: str = "") -> bool:
    if exit_code == 0:
        return False
    return find_quota_error_evidence(stdout_text, stderr_text) is not None


def agent_display_name(agent: str) -> str:
    return "Antigravity" if agent == "agy" else "Codex"


def compact_one_line(text: str, limit: int = 84) -> str:
    cleaned = " ".join(redact_secrets(text).split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: max(1, limit - 1)].rstrip() + "…"


def format_local_clock() -> str:
    return datetime.now().strftime("%H:%M:%S")


def summarize_codex_event(ev: dict[str, Any]) -> tuple[str | None, str | None]:
    ev_type = ev.get("type")
    item = ev.get("item")
    if not isinstance(item, dict):
        return None, None
    item_type = item.get("type")

    if item_type == "agent_message" and ev_type == "item.completed":
        text = str(item.get("text") or "").strip()
        if not text:
            return None, None
        redacted = redact_secrets(text)
        return f"[Codex] {redacted}", compact_one_line(redacted, 72)

    if item_type == "file_change" and ev_type in {"item.started", "item.completed"}:
        changes = item.get("changes")
        if not isinstance(changes, list) or not changes:
            return None, None
        names: list[str] = []
        details: list[str] = []
        for change in changes:
            if not isinstance(change, dict):
                continue
            path_str = str(change.get("path") or "")
            name = os.path.basename(path_str) if path_str else ""
            kind = str(change.get("kind") or "update")
            if name:
                names.append(name)
                details.append(f"{kind}:{name}")
        if not details:
            return None, None
        verb = "修改文件" if ev_type == "item.completed" else "正在修改"
        shown = ", ".join(names[:3])
        extra = f" 等 {len(names)} 个文件" if len(names) > 3 else ""
        if ev_type == "item.completed":
            return f"[Files] {', '.join(details)}", compact_one_line(f"{verb}：{shown}{extra}", 72)
        return None, compact_one_line(f"{verb}：{shown}{extra}", 72)

    if item_type == "command_execution":
        cmd = compact_one_line(str(item.get("command") or ""), 110)
        if not cmd:
            return None, None
        if ev_type == "item.started":
            return f"[Run] {cmd}", compact_one_line(f"执行：{cmd}", 72)
        if ev_type == "item.completed":
            exit_code = item.get("exit_code")
            return (
                f"[Cmd exit={exit_code}] {cmd}",
                compact_one_line(f"命令完成 (exit {exit_code})：{cmd}", 72),
            )

    return None, None


def summarize_agy_output_line(line: str) -> tuple[str | None, str | None]:
    stripped = line.strip()
    if not stripped:
        return None, None
    try:
        parsed = json.loads(stripped)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        event = parsed.get("event")
        if event == "init":
            msg = parsed.get("message")
            if isinstance(msg, str) and msg.strip():
                redacted = redact_secrets(msg.strip())
                return f"[Antigravity] {redacted}", compact_one_line(redacted, 72)
            return "[Antigravity] 会话已初始化", "Antigravity 会话已启动"
        if event == "delta":
            delta_text = parsed.get("text")
            if isinstance(delta_text, str) and delta_text.strip():
                redacted = redact_secrets(delta_text.strip())
                return f"[Antigravity] {redacted}", compact_one_line(redacted, 72)
            return None, None
        if event == "step_update":
            upd = parsed.get("step_update")
            if not isinstance(upd, dict):
                return None, None
            step_type = str(upd.get("step_type") or "").strip()
            state = str(upd.get("state") or "").strip().upper()
            if not step_type or step_type == "user_input":
                return None, None
            if step_type == "agent_response":
                if state == "DONE":
                    return "[Antigravity] 完成一轮回复", "Antigravity 完成一轮回复"
                return None, None
            tool_name = str(upd.get("tool_name") or upd.get("name") or "").strip()
            label = f"{step_type}:{tool_name}" if tool_name else step_type
            if state in {"ACTIVE", "RUNNING", "PENDING"}:
                return f"[Antigravity] 执行 {label}…", compact_one_line(f"执行：{label}", 72)
            if state in {"DONE", "COMPLETED", "ERROR", "FAILED"}:
                return f"[Antigravity] {label} ({state})", compact_one_line(f"步骤 {label} ({state})", 72)
            return None, None
        if event == "result":
            res = parsed.get("result")
            if isinstance(res, dict):
                resp = res.get("response")
                status = str(res.get("status") or "").strip()
                if isinstance(resp, str) and resp.strip():
                    redacted = redact_secrets(resp.strip())
                    return f"[Antigravity] {redacted}", compact_one_line(redacted, 72)
                if status:
                    return f"[Antigravity] status={status}", compact_one_line(f"Antigravity 状态：{status}", 72)
            return None, None

        for key in ("response", "message", "text", "error"):
            val = parsed.get(key)
            if isinstance(val, str) and val.strip():
                redacted = redact_secrets(val.strip())
                return f"[Antigravity] {redacted}", compact_one_line(redacted, 72)
        status = parsed.get("status")
        if isinstance(status, str) and status.strip():
            return f"[Antigravity] status={status}", compact_one_line(f"Antigravity 状态：{status}", 72)
        return None, None
    redacted = redact_secrets(stripped)
    return f"[Antigravity] {redacted}", compact_one_line(redacted, 72)


def append_progress_line(progress_log_path: Path, message: str) -> None:
    if not message:
        return
    try:
        progress_log_path.parent.mkdir(parents=True, exist_ok=True)
        line = f"[{format_local_clock()}] {redact_secrets(message)}\n"
        with progress_log_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
    except OSError:
        pass


def stop_agent_tree(proc: subprocess.Popen) -> None:
    """Only terminate the process group created for this agent."""
    if os.name == "posix":
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            # The leader can exit while a descendant still ignores SIGTERM.
            time.sleep(0.5)
            proc.poll()  # Reap a terminated leader before probing the remaining group.
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    else:
        try:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                           capture_output=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=5)


def run_monitored_command(
    cmd: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    stdout_path: Path,
    stderr_path: Path,
    stderr_mode: str,
    target: str,
    progress_log_path: Path,
    on_summary: Any,
    deadline: float,
    poll_interval: float = 1.0,
) -> int:
    # A client requests cancellation by run ID. Only the supervisor owns
    # the Popen handle and may terminate its child process group.
    def cancel_requested() -> bool:
        return progress_log_path.with_name("cancel.request").is_file()

    def confirm_cancel() -> int:
        progress_log_path.with_name("cancel.ack").touch()
        append_progress_line(progress_log_path, "已取消，保留此前完成的改动。")
        return 130

    if cancel_requested():
        return confirm_cancel()
    if time.monotonic() >= deadline:
        return 124
    stdout_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_path.parent.mkdir(parents=True, exist_ok=True)
    stderr_start = stderr_path.stat().st_size if (stderr_mode == "a" and stderr_path.is_file()) else 0

    with stdout_path.open("w", encoding="utf-8") as out_h, stderr_path.open(stderr_mode, encoding="utf-8") as err_h:
        proc = subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out_h,
            stderr=err_h,
            start_new_session=os.name == "posix",
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
        out_offset = 0
        out_buf = b""
        err_offset = stderr_start
        err_buf = b""
        last_summary: str | None = None
        last_feed_ts = 0.0

        def emit_summary(summary_text: str | None, force: bool = False) -> None:
            nonlocal last_summary, last_feed_ts
            if not summary_text or summary_text == last_summary:
                return
            now_ts = time.time()
            if not force and (now_ts - last_feed_ts) < 1.2:
                return
            last_summary = summary_text
            last_feed_ts = now_ts
            try:
                on_summary(summary_text)
            except Exception:
                pass

        def handle_stdout_line(raw_line: str, *, force: bool) -> None:
            if target == "codex":
                try:
                    ev = json.loads(raw_line)
                except ValueError:
                    ev = None
                if isinstance(ev, dict):
                    log_line, short_summary = summarize_codex_event(ev)
                    if log_line:
                        append_progress_line(progress_log_path, log_line)
                    emit_summary(short_summary, force=force)
            else:
                log_line, short_summary = summarize_agy_output_line(raw_line)
                if target == "gemini" and log_line:
                    log_line = log_line.replace("[Antigravity]", "[Gemini]", 1)
                elif target == "gemini-web" and log_line:
                    log_line = log_line.replace("[Antigravity]", "[Gemini 网页]", 1)
                if log_line:
                    append_progress_line(progress_log_path, log_line)
                emit_summary(short_summary, force=force)

        def drain_streams(final: bool = False) -> None:
            nonlocal out_offset, out_buf, err_offset, err_buf
            if stdout_path.is_file():
                try:
                    with stdout_path.open("rb") as reader:
                        reader.seek(out_offset)
                        chunk = reader.read()
                        out_offset = reader.tell()
                except OSError:
                    chunk = b""
                if chunk:
                    out_buf += chunk
                    while b"\n" in out_buf:
                        raw_bytes, out_buf = out_buf.split(b"\n", 1)
                        handle_stdout_line(raw_bytes.decode("utf-8", errors="replace"), force=final)
                if final and out_buf:
                    tail_line = out_buf.decode("utf-8", errors="replace")
                    if tail_line.strip():
                        handle_stdout_line(tail_line, force=True)
                    out_buf = b""

            if stderr_path.is_file():
                try:
                    with stderr_path.open("rb") as reader:
                        reader.seek(err_offset)
                        chunk = reader.read()
                        err_offset = reader.tell()
                except OSError:
                    chunk = b""
                if chunk:
                    err_buf += chunk
                    while b"\n" in err_buf:
                        raw_bytes, err_buf = err_buf.split(b"\n", 1)
                        cleaned = raw_bytes.decode("utf-8", errors="replace").strip()
                        if cleaned and not cleaned.startswith("Reading additional input from stdin"):
                            append_progress_line(progress_log_path, f"[stderr] {cleaned}")
                if final and err_buf:
                    cleaned = err_buf.decode("utf-8", errors="replace").strip()
                    if cleaned and not cleaned.startswith("Reading additional input from stdin"):
                        append_progress_line(progress_log_path, f"[stderr] {cleaned}")
                    err_buf = b""

        try:
            while proc.poll() is None:
                if cancel_requested():
                    stop_agent_tree(proc)
                    drain_streams(final=True)
                    return confirm_cancel()
                if time.monotonic() >= deadline:
                    stop_agent_tree(proc)
                    drain_streams(final=True)
                    return 124
                drain_streams(final=False)
                time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
            drain_streams(final=True)
            return proc.returncode
        finally:
            if proc.poll() is None:
                stop_agent_tree(proc)


def run_worker(spec_path: Path) -> int:
    spec = read_json_file(spec_path)
    if not spec:
        return 2

    run_id = str(spec.get("run_id") or Path(spec["run_dir"]).name)
    root = Path(spec["worktree"])
    run_dir = Path(spec["run_dir"])
    state_dir = Path(spec["state_dir"])
    target = str(spec["target"])
    from_agent = str(spec.get("from_agent") or ("codex" if target == "agy" else "agy"))
    selected_model = spec.get("model")
    start_head = str(spec.get("start_head") or git_output(root, ["rev-parse", "HEAD"]))
    branch = str(spec.get("branch") or git_output(root, ["rev-parse", "--abbrev-ref", "HEAD"]))
    result_path = Path(spec["result"])
    diagnostics_path = Path(spec["diagnostics"])
    progress_log_path = Path(spec.get("progress_log") or (run_dir / "progress.log"))
    run_json_path = run_dir / "run.json"
    # The launcher passes the filtered environment directly to this process.
    env = os.environ.copy()
    started_ts = time.monotonic()
    timeout_seconds = spec.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)
    deadline = started_ts + timeout_seconds

    win_lock_handle = None
    live_from_agent = from_agent
    effective_target = target
    effective_model = selected_model

    def push_live_feed(state_name: str, mode_name: str, summary_text: str) -> None:
        update_active_takeovers_feed(
            {
                "id": run_id,
                "pid": os.getpid(),
                "worktree": str(root),
                "repo_name": root.name,
                "branch": branch,
                "from_agent": live_from_agent,
                "initial_from_agent": from_agent,
                "target": effective_target,
                "model": effective_model,
                "mode": mode_name,
                "state": state_name,
                "exit_code": None,
                "completed_at": None,
                "log_path": str(progress_log_path),
                "summary": summary_text,
            }
        )

    try:
        if sys.platform == "win32" and msvcrt is not None and spec.get("lock_path"):
            win_lock_handle = Path(spec["lock_path"]).open("a+b")
            win_lock_handle.seek(0)
            msvcrt.locking(win_lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
            (run_dir / "lock.ready").touch()
        if spec.get("wait_for_launcher") and sys.stdin.buffer.read(1) != b"1":
            raise RuntimeError("启动进程未完成初始化")
        if not is_auto_orchestration_enabled():
            raise RuntimeError("自动编排已关闭，未启动接力")
        resume_cmd: list[str] | None = spec.get("resume_cmd")
        fresh_cmd: list[str] = spec["fresh_cmd"]
        resumed_sid: str | None = spec.get("resume_session_id")
        final_mode = "resume" if resume_cmd else "fresh"
        exit_code = 1

        append_progress_line(
            progress_log_path,
            f"开始接力：{agent_display_name(from_agent)} → {agent_display_name(target)} "
            f"(mode={final_mode}, repo={root.name}, branch={branch})",
        )

        if resume_cmd:
            before_fp = worktree_fingerprint(root)
            resume_out = run_dir / "resume_attempt.stdout"
            resume_err = run_dir / "resume_attempt.stderr"
            exit_code = run_monitored_command(
                resume_cmd,
                deadline=deadline,
                cwd=root,
                env=env,
                stdout_path=resume_out,
                stderr_path=resume_err,
                stderr_mode="w",
                target=target,
                progress_log_path=progress_log_path,
                on_summary=lambda s: push_live_feed("running", "resume", s),
            )
            after_fp = worktree_fingerprint(root) if exit_code != 0 and before_fp else None
            out_txt = resume_out.read_text(encoding="utf-8", errors="replace") if resume_out.is_file() else ""
            err_txt = resume_err.read_text(encoding="utf-8", errors="replace") if resume_err.is_file() else ""

            if (exit_code not in (124, 130) and not (run_dir / "cancel.request").exists()
                    and time.monotonic() < deadline and is_auto_orchestration_enabled()
                    and should_fallback_to_fresh(exit_code, f"{out_txt}\n{err_txt}", before_fp, after_fp)):
                final_mode = "fresh_fallback"
                append_progress_line(
                    progress_log_path,
                    f"增量续跑失败 (exit={exit_code})，自动回退到新会话 + 完整交接包…",
                )
                with diagnostics_path.open("a", encoding="utf-8") as diag_h:
                    diag_h.write(
                        f"[anticx] Resume of session {resumed_sid} failed (exit={exit_code}); "
                        "falling back to fresh session with full handoff pack.\n"
                    )
                    if err_txt:
                        diag_h.write(f"[anticx] Resume stderr:\n{err_txt}\n")
                info = read_json_file(run_json_path) or {}
                info["mode"] = final_mode
                info["fallback_from_session"] = resumed_sid
                atomic_write_json(run_json_path, info)

                push_live_feed(
                    "fallback",
                    final_mode,
                    f"{agent_display_name(from_agent)} → {agent_display_name(target)}（回退新会话续跑中）",
                )

                exit_code = run_monitored_command(
                    fresh_cmd,
                    deadline=deadline,
                    cwd=root,
                    env=env,
                    stdout_path=result_path,
                    stderr_path=diagnostics_path,
                    stderr_mode="a",
                    target=target,
                    progress_log_path=progress_log_path,
                    on_summary=lambda s: push_live_feed("fallback", final_mode, s),
                )
            else:
                if exit_code != 0 and not (run_dir / "cancel.ack").exists():
                    append_progress_line(
                        progress_log_path,
                        "续跑失败，未自动重试。请核对已有改动、命令执行记录和错误信息后再决定是否重新接力。",
                    )
                shutil.move(str(resume_out), str(result_path))
                with diagnostics_path.open("a", encoding="utf-8") as diag_h:
                    if err_txt:
                        diag_h.write(err_txt)
        else:
            exit_code = run_monitored_command(
                fresh_cmd,
                deadline=deadline,
                cwd=root,
                env=env,
                stdout_path=result_path,
                stderr_path=diagnostics_path,
                stderr_mode="a",
                target=target,
                progress_log_path=progress_log_path,
                on_summary=lambda s: push_live_feed("running", final_mode, s),
            )

        cascaded_from: str | None = None
        quota_evidence = (
            find_quota_error_evidence(read_file_tail(result_path), read_file_tail(diagnostics_path))
            if exit_code != 0
            else None
        )
        quota_exhausted = bool(quota_evidence)
        cancelled_now = (run_dir / "cancel.request").exists() or (run_dir / "cancel.ack").exists()

        if (
            quota_exhausted
            and spec.get("cascade_on_quota")
            and exit_code not in (124, 130)
            and not cancelled_now
            and time.monotonic() < deadline
            and is_auto_orchestration_enabled()
        ):
            cascade_target = "codex" if target == "agy" else "agy"
            remaining_sec = max(1, int(deadline - time.monotonic()))
            spec_handoff = Path(spec["handoff_path"]) if spec.get("handoff_path") else None
            try:
                repacked = pack_worktree_context(
                    root,
                    handoff_arg=spec_handoff,
                    target=cascade_target,
                    state_dir=state_dir,
                    update_outgoing_ledger=False,
                )
                rel_h = repacked["handoff_path"].relative_to(root).as_posix()
                rel_p = repacked["context_pack_path"].relative_to(root).as_posix()
                cascade_prompt = (
                    f"前序接力目标 {agent_display_name(target)} 因额度/限流中断（{quota_evidence}），"
                    f"现已自动转交由 {agent_display_name(cascade_target)} 单次接力继续。"
                    f"若仓库存在 AGENTS.md 则先阅读，遵循已安装的 anticx Skill，并阅读交接记录 {rel_h} 以及最新快照 {rel_p}，"
                    "核对分支、HEAD 和已有改动（含前序未提交修改），继续完成剩余工作并执行相关测试，"
                    "将进度与决策写回 .anticx/checkpoint.json，避免再次套娃派发其他写入方。"
                )
                cascade_summary = run_dir / "last_message.txt"
                if cascade_target == "codex":
                    cascade_cmd, cascade_model = build_codex_command(
                        None, env, None, None, cascade_prompt, cascade_summary
                    )
                else:
                    cascade_cmd, cascade_model = build_agy_command(
                        None, env, None, cascade_prompt, timeout_seconds=remaining_sec
                    )
            except (RuntimeError, ValueError, OSError) as exc:
                append_progress_line(
                    progress_log_path,
                    f"{agent_display_name(target)} 触发限额，尝试自动转交 {agent_display_name(cascade_target)} 失败：{compact_one_line(str(exc))}",
                )
            else:
                first_leg_archive = run_dir / (
                    "first_leg_result.jsonl" if target == "codex" else "first_leg_result.json"
                )
                if result_path.is_file():
                    shutil.move(str(result_path), str(first_leg_archive))
                if (run_dir / "last_message.txt").is_file():
                    try:
                        (run_dir / "last_message.txt").unlink()
                    except OSError:
                        pass

                cascaded_from = target
                live_from_agent = target
                effective_target = cascade_target
                effective_model = cascade_model
                final_mode = "quota_cascade"
                effective_result_path = run_dir / (
                    "result.jsonl" if cascade_target == "codex" else "result.json"
                )
                cascade_stderr_path = run_dir / "cascade_stderr.log"
                effective_result_path.touch()
                cascade_stderr_path.touch()

                append_progress_line(
                    progress_log_path,
                    f"{agent_display_name(target)} 触发限额/429，已重新打包上下文并自动单次转交 {agent_display_name(cascade_target)}…",
                )
                with diagnostics_path.open("a", encoding="utf-8") as diag_h:
                    diag_h.write(
                        f"[anticx] Target {target} hit quota/rate-limit ({quota_evidence}); "
                        f"cascading once to {cascade_target}.\n"
                    )
                info = read_json_file(run_json_path) or {}
                info["mode"] = final_mode
                info["initial_from_agent"] = from_agent
                info["from_agent"] = live_from_agent
                info["target"] = cascade_target
                info["model"] = cascade_model
                info["cascaded_from"] = target
                info["cascaded_to"] = cascade_target
                info["quota_exhausted_on"] = target
                info["first_leg_result"] = str(first_leg_archive)
                info["result"] = str(effective_result_path)
                if cascade_target == "codex":
                    info["last_message"] = str(cascade_summary)
                else:
                    info.pop("last_message", None)
                atomic_write_json(run_json_path, info)

                push_live_feed(
                    "fallback",
                    final_mode,
                    f"{agent_display_name(target)} 限额 → 自动转交 {agent_display_name(cascade_target)} 运行中",
                )

                exit_code = run_monitored_command(
                    cascade_cmd,
                    deadline=deadline,
                    cwd=root,
                    env=env,
                    stdout_path=effective_result_path,
                    stderr_path=cascade_stderr_path,
                    stderr_mode="w",
                    target=cascade_target,
                    progress_log_path=progress_log_path,
                    on_summary=lambda s: push_live_feed("fallback", final_mode, s),
                )
                cascade_err_tail = read_file_tail(cascade_stderr_path)
                quota_evidence = (
                    find_quota_error_evidence(read_file_tail(effective_result_path), cascade_err_tail)
                    if exit_code != 0
                    else None
                )
                quota_exhausted = bool(quota_evidence)
                if cascade_stderr_path.is_file():
                    try:
                        err_body = cascade_stderr_path.read_text(encoding="utf-8", errors="replace")
                        if err_body:
                            with diagnostics_path.open("a", encoding="utf-8") as diag_h:
                                diag_h.write(err_body)
                    except OSError:
                        pass

        detected_sid = extract_run_session_id(effective_target, run_dir) or (
            resumed_sid if final_mode == "resume" else None
        )
        end_head = git_output(root, ["rev-parse", "HEAD"])
        end_branch = git_output(root, ["rev-parse", "--abbrev-ref", "HEAD"]) or branch
        now = utc_now_iso()
        duration_sec = round(time.monotonic() - started_ts, 2)
        timed_out = exit_code == 124 and time.monotonic() >= deadline
        touched_files = collect_touched_files(root, start_head, end_head, spec.get("baseline"))
        count = len(touched_files) if touched_files is not None else None
        commits_added: list[str] = []
        if start_head and end_head and start_head != end_head and git_ref_exists(root, start_head):
            commits_added = [
                ln.strip()
                for ln in git_output(root, ["log", "--oneline", f"{start_head}..{end_head}"]).splitlines()
                if ln.strip()
            ]

        suggested_target = ("codex" if effective_target == "agy" else "agy") if quota_exhausted else None
        info = read_json_file(run_json_path) or {}
        info["mode"] = final_mode
        info["exit_code"] = exit_code
        info["cancelled"] = (run_dir / "cancel.ack").exists()
        info["timed_out"] = timed_out
        info["quota_exhausted"] = quota_exhausted
        if quota_evidence:
            info["quota_evidence"] = quota_evidence
        if suggested_target:
            info["suggested_target"] = suggested_target
        if cascaded_from:
            info["initial_from_agent"] = from_agent
            info["from_agent"] = live_from_agent
            info["target"] = effective_target
            info["model"] = effective_model
            info["cascaded_from"] = cascaded_from
            info["cascaded_to"] = effective_target
            info["effective_model"] = effective_model
        info["completed_at"] = now
        info["duration_sec"] = duration_sec
        info["files_touched"] = touched_files
        info["progress_log"] = str(progress_log_path)
        if detected_sid:
            info["session_id"] = detected_sid
        if end_head:
            info["end_head"] = end_head
        ledger = load_session_ledger(root, state_dir)
        if cascaded_from:
            last_h = ledger.get("last_handoff")
            if isinstance(last_h, dict) and last_h.get("run_id") == run_id:
                last_h["target"] = effective_target
                last_h["mode"] = final_mode
                if end_head:
                    last_h["head_commit"] = end_head
                last_h["timestamp"] = now
        sessions = ledger.setdefault("sessions", {})
        prev_entry = sessions.get(effective_target) if isinstance(sessions.get(effective_target), dict) else {}
        updated_entry = dict(prev_entry)
        if detected_sid:
            updated_entry["session_id"] = detected_sid
        elif final_mode == "fresh_fallback":
            updated_entry.pop("session_id", None)
        updated_entry["last_run_dir"] = str(run_dir)
        if end_head:
            updated_entry["head_at_handoff"] = end_head
        updated_entry["updated_at"] = now
        sessions[effective_target] = updated_entry
        save_session_ledger(root, ledger, state_dir)

        append_attribution_event(
            root,
            {
                "event": "takeover_completed",
                "run_id": run_id,
                "from_agent": from_agent,
                "target": effective_target,
                "cascaded_from": cascaded_from,
                "model": effective_model,
                "mode": final_mode,
                "session_id": detected_sid,
                "exit_code": exit_code,
                "timed_out": timed_out,
                "cancelled": info["cancelled"],
                "quota_exhausted": quota_exhausted,
                "duration_sec": duration_sec,
                "start_head": start_head,
                "end_head": end_head,
                "commits_added": commits_added,
                "files_touched": touched_files,
            },
        )

        final_state = "completed" if exit_code == 0 else "failed"
        status_word = "已完成" if exit_code == 0 else f"异常退出 (exit {exit_code})"
        if info["cancelled"]:
            final_state = "cancelled"
            status_word = "已取消"
        elif timed_out:
            status_word = f"接力超时（{timeout_seconds} 秒）"
            append_progress_line(progress_log_path, status_word + "，已停止执行，未自动重试。")
        elif quota_exhausted and suggested_target:
            status_word = f"额度不足 (exit {exit_code})，可改由 {agent_display_name(suggested_target)} 接力"
        touched_note = f"（改动 {count} 个文件）" if count is not None else "（改动统计不可用）"
        direction_text = (
            f"{agent_display_name(from_agent)} → {agent_display_name(cascaded_from)} 限额转交 → {agent_display_name(effective_target)}"
            if cascaded_from
            else f"{agent_display_name(from_agent)} → {agent_display_name(effective_target)}"
        )
        final_summary = f"{direction_text} {status_word}{touched_note}"
        append_progress_line(
            progress_log_path,
            f"接力结束：state={final_state}, exit={exit_code}, 耗时={duration_sec}s, 改动文件={count if count is not None else '未知'}",
        )
        update_active_takeovers_feed(
            {
                "id": run_id,
                "pid": os.getpid(),
                "worktree": str(root),
                "repo_name": root.name,
                "branch": end_branch,
                "from_agent": live_from_agent,
                "initial_from_agent": from_agent,
                "target": effective_target,
                "cascaded_from": cascaded_from,
                "model": effective_model,
                "mode": final_mode,
                "state": final_state,
                "timed_out": timed_out,
                "cancelled": info["cancelled"],
                "quota_exhausted": quota_exhausted,
                "suggested_target": suggested_target,
                "exit_code": exit_code,
                "completed_at": now,
                "files_touched_count": count,
                "commits_count": len(commits_added),
                "log_path": str(progress_log_path),
                "summary": final_summary,
            }
        )

        # Publish the completion marker last, after the history and feed are consistent.
        atomic_write_json(run_json_path, info)
        return exit_code
    except Exception as exc:
        now = utc_now_iso()
        message = f"接力进程异常 ({type(exc).__name__})：{compact_one_line(str(exc))}"
        append_progress_line(progress_log_path, message)
        info = read_json_file(run_json_path) or {}
        info.update(exit_code=1, completed_at=now, error=message,
                    duration_sec=round(time.monotonic() - started_ts, 2))
        update_active_takeovers_feed({"id": run_id, "state": "failed", "exit_code": 1,
                                      "completed_at": now, "summary": message})
        append_attribution_event(root, {"event": "takeover_completed", "run_id": run_id,
                                       "target": target, "exit_code": 1, "error": message})
        atomic_write_json(run_json_path, info)
        return 1
    finally:
        if win_lock_handle is not None:
            try:
                win_lock_handle.seek(0)
                msvcrt.locking(win_lock_handle.fileno(), msvcrt.LK_UNLCK, 1)
                win_lock_handle.close()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Subcommands: checkpoint / transcript / review-pack / history / pack / takeover
# ---------------------------------------------------------------------------


def cmd_checkpoint(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="takeover.py checkpoint", description="Read or update .anticx/checkpoint.json")
    sub = parser.add_subparsers(dest="action", required=True)

    get_p = sub.add_parser("get", help="Read current worktree checkpoint")
    get_p.add_argument("--worktree", type=Path, help="Optional worktree path")

    upd_p = sub.add_parser("update", help="Update current worktree checkpoint")
    upd_p.add_argument("--worktree", type=Path, help="Optional worktree path")
    upd_p.add_argument("--status", help="One-line current status summary")
    upd_p.add_argument(
        "--decision",
        action="append",
        default=[],
        help="Decision item (auto-numbered D-001 or explicit D-xxx: ...)",
    )
    upd_p.add_argument("--blocker", action="append", default=None, help="Open blocker item (repeatable)")
    upd_p.add_argument("--clear-blockers", action="store_true", help="Clear existing blockers")
    upd_p.add_argument("--verify-cmd", action="append", default=None, help="Verification command (repeatable)")
    upd_p.add_argument("--base-ref", help="Optional base commit/ref override for blind review packs")
    upd_p.add_argument("--by", default="agent", help="Author agent identifier (codex, agy, gemini)")

    args = parser.parse_args(argv)
    if not is_auto_orchestration_enabled():
        parser.exit(2, "AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 协作状态读写。\n")

    root = resolve_git_root(args.worktree)
    if args.action == "get":
        snap = get_checkpoint_snapshot(root, include_git_status=True)
        print(json.dumps(snap, ensure_ascii=False, indent=2))
        return 0

    updated = update_checkpoint_data(
        root,
        status=args.status,
        decisions=args.decision,
        blockers=args.blocker,
        clear_blockers=args.clear_blockers,
        verify_commands=args.verify_cmd,
        base_ref=args.base_ref,
        author=args.by,
    )
    print(json.dumps(updated, ensure_ascii=False, indent=2))
    return 0


def cmd_transcript(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="takeover.py transcript",
        description="Read budgeted, secret-redacted handoff conversation transcript slice on demand",
    )
    parser.add_argument("--worktree", type=Path, help="Optional worktree path")
    parser.add_argument(
        "--source",
        choices=("auto", "cached", "codex", "agy", "last_run"),
        default="auto",
        help="Transcript source (default: auto)",
    )
    parser.add_argument("--query", help="Optional keyword filter across conversation turns")
    parser.add_argument("--tail-turns", type=int, default=10, help="Number of recent turns to include")
    parser.add_argument("--max-chars", type=int, default=DEFAULT_TRANSCRIPT_BUDGET, help="Character budget")
    parser.add_argument("--json", action="store_true", help="Output structured JSON")
    args = parser.parse_args(argv)

    if not is_auto_orchestration_enabled():
        parser.exit(2, "AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 会话回溯。\n")

    root = resolve_git_root(args.worktree)
    info = collect_transcript_for_worktree(
        root,
        source=args.source,
        max_chars=max(500, min(args.max_chars, 48000)),
        tail_turns=max(1, min(args.tail_turns, 50)),
        query=args.query,
    )
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2))
    else:
        print(info.get("transcript") or "(no transcript found)")
    return 0


def cmd_review_pack(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="takeover.py review-pack",
        description="Generate an Orca-style blind review pack anchored at base_head without coder chat bias",
    )
    parser.add_argument("--worktree", type=Path, help="Optional worktree path")
    parser.add_argument("--base-ref", help="Optional base git ref override (defaults to checkpoint base_head)")
    parser.add_argument("--goal", help="Optional task goal / acceptance criteria summary")
    parser.add_argument("--max-diff-chars", type=int, default=DEFAULT_REVIEW_DIFF_BUDGET, help="Diff character budget")
    parser.add_argument("--no-save", action="store_true", help="Do not write .anticx/review-pack.md")
    parser.add_argument("--json", action="store_true", help="Output JSON metadata and pack")
    args = parser.parse_args(argv)

    if not is_auto_orchestration_enabled():
        parser.exit(2, "AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 盲审打包。\n")

    root = resolve_git_root(args.worktree)
    res = build_blind_review_pack(
        root,
        base_ref=args.base_ref,
        goal=args.goal,
        max_diff_chars=max(1000, min(args.max_diff_chars, 80000)),
        save_file=not args.no_save,
    )
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print(res["review_pack"])
    return 0


def cmd_history(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="takeover.py history",
        description="Inspect AI attribution & takeover timeline (.anticx/history.jsonl)",
    )
    parser.add_argument("--worktree", type=Path, help="Optional worktree path")
    parser.add_argument("--limit", type=int, default=20, help="Maximum recent events to show")
    parser.add_argument("--json", action="store_true", help="Output JSON array")
    args = parser.parse_args(argv)

    if not is_auto_orchestration_enabled():
        parser.exit(2, "AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 归属历史查询。\n")

    root = resolve_git_root(args.worktree)
    records = read_attribution_history(root, limit=max(1, min(args.limit, 200)))
    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
    else:
        md = format_attribution_markdown(records)
        print(md or "(no attribution history recorded yet)")
    return 0


def cmd_pack(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="takeover.py pack",
        description="Pack worktree Git snapshot, checkpoint, and fallback transcript without launching takeover",
    )
    parser.add_argument("handoff", nargs="?", type=Path, help="Optional handoff Markdown path (defaults to .anticx/handoff.md)")
    parser.add_argument("--target", choices=("agy", "codex"), default="agy")
    parser.add_argument("--test-output", type=Path, help="Optional path to latest test output log")
    parser.add_argument("--source-session", help="Optional outgoing session ID to record for delta resume")
    args = parser.parse_args(argv)

    if not is_auto_orchestration_enabled():
        parser.exit(2, "AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 上下文打包。\n")

    root = resolve_git_root()
    try:
        state_dir = state_base_dir()
    except RuntimeError as exc:
        parser.exit(2, f"{exc}\n")
    try:
        packed = pack_worktree_context(
            root,
            handoff_arg=args.handoff,
            target=args.target,
            test_output_path=args.test_output,
            source_session_override=args.source_session,
            state_dir=state_dir,
        )
    except ValueError as exc:
        parser.error(str(exc))

    print(
        json.dumps(
            {
                "worktree": str(root),
                "handoff": str(packed["handoff_path"]),
                "context_pack": str(packed["context_pack_path"]),
                "handoff_auto_created": packed["handoff_auto_created"],
                "handoff_short_fallback": packed["handoff_short_fallback"],
                "branch": packed["branch"],
                "head": packed["head"],
            },
            ensure_ascii=False,
        )
    )
    return 0


def resolve_watch_run_dir(run_id: str | None, worktree: Path | None, state_dir: Path) -> Path | None:
    try:
        root = resolve_git_root(worktree)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None

    def in_scope(candidate: Path) -> bool:
        if candidate.parent != state_dir or candidate.is_symlink():
            return False
        info = read_json_file(candidate / "run.json") or {}
        return matches_worktree(root, info.get("worktree"))

    if run_id:
        candidate = state_dir / run_id
        return candidate if in_scope(candidate) else None

    feed_path = quota_meter_preferences_dir() / ACTIVE_TAKEOVERS_FILENAME
    feed = read_json_file(feed_path)
    items = feed.get("items") if isinstance(feed, dict) else []
    if isinstance(items, list):
        matching = [
            item
            for item in items
            if isinstance(item, dict)
            and item.get("id")
            and item.get("worktree") == str(root)
        ]
        matching.sort(
            key=lambda x: (
                1 if str(x.get("state") or "").lower() in {"running", "fallback"} else 0,
                parse_iso_timestamp(x.get("updated_at")) or 0.0,
            ),
            reverse=True,
        )
        for item in matching:
            candidate = state_dir / str(item["id"])
            if in_scope(candidate):
                return candidate

    last = load_session_ledger(root, state_dir).get("last_handoff")
    if isinstance(last, dict) and last.get("run_dir"):
        candidate = Path(str(last["run_dir"]))
        if in_scope(candidate):
            return candidate
    return None


def watch_takeover_run(run_dir: Path, poll_interval: float = 1.0,
                       worker: subprocess.Popen | None = None) -> int:
    run_json_path = run_dir / "run.json"
    info = read_json_file(run_json_path) or {}
    progress_log_path = Path(info.get("progress_log") or (run_dir / "progress.log"))
    result_path = Path(info.get("result") or (run_dir / "result.jsonl"))
    last_msg_path = Path(info.get("last_message") or (run_dir / "last_message.txt"))
    target = str(info.get("target") or "codex")

    progress_offset = 0
    progress_buf = b""
    fallback_lines_seen = 0

    def flush_progress(final: bool = False) -> None:
        nonlocal progress_offset, progress_buf, fallback_lines_seen
        if progress_log_path.is_file():
            try:
                with progress_log_path.open("rb") as handle:
                    handle.seek(progress_offset)
                    chunk = handle.read()
                    progress_offset = handle.tell()
            except OSError:
                chunk = b""
            if chunk:
                progress_buf += chunk
                while b"\n" in progress_buf:
                    raw_bytes, progress_buf = progress_buf.split(b"\n", 1)
                    sys.stdout.write(raw_bytes.decode("utf-8", errors="replace") + "\n")
                sys.stdout.flush()
            if final and progress_buf:
                tail = progress_buf.decode("utf-8", errors="replace")
                sys.stdout.write(tail if tail.endswith("\n") else tail + "\n")
                sys.stdout.flush()
                progress_buf = b""
            return

        if target == "codex" and result_path.is_file():
            try:
                lines = result_path.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                return
            for line in lines[fallback_lines_seen:]:
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if isinstance(ev, dict):
                    log_line, _ = summarize_codex_event(ev)
                    if log_line:
                        print(log_line, flush=True)
            fallback_lines_seen = len(lines)

    try:
        while True:
            flush_progress(final=False)
            latest_info = read_json_file(run_json_path) or info
            pid = latest_info.get("pid")
            completed_at = latest_info.get("completed_at")
            if completed_at:
                break
            if worker is not None and worker.poll() is not None:
                break
            if not isinstance(pid, int) or pid <= 0 or not is_pid_alive(pid):
                break
            time.sleep(max(0.2, poll_interval))
    except KeyboardInterrupt:
        flush_progress(final=False)
        print("\n[anticx] 已退出实时跟随，后台接力进程仍在继续运行。", flush=True)
        return 130

    time.sleep(0.3)
    flush_progress(final=True)

    latest_info = read_json_file(run_json_path) or info
    completed_at = latest_info.get("completed_at")
    exit_code = latest_info.get("exit_code")
    touched = latest_info.get("files_touched")

    if not completed_at and exit_code is None:
        latest_info.update(completed_at=utc_now_iso(), exit_code=1, error="后台接力进程已异常中断")
        atomic_write_json(run_json_path, latest_info)
        run_id = latest_info.get("id")
        if isinstance(run_id, str) and run_id:
            update_active_takeovers_feed(
                {
                    "id": run_id,
                    "state": "interrupted",
                    "completed_at": utc_now_iso(),
                    "log_path": str(progress_log_path),
                    "summary": "后台接力进程已异常中断",
                }
            )
        print("=== 接力异常中断 (后台进程已退出) ===", flush=True)
        return 1

    print(
        f"=== 接力结束 (exit={exit_code}, 改动文件={len(touched) if touched is not None else '未知'}) ===",
        flush=True,
    )
    final_target = str(latest_info.get("target") or target)
    final_result_path = Path(latest_info.get("result") or result_path)
    final_last_msg_path = Path(latest_info.get("last_message") or last_msg_path)
    if final_target == "codex" and final_last_msg_path.is_file():
        final_msg = redact_secrets(final_last_msg_path.read_text(encoding="utf-8", errors="replace").strip())
        if final_msg:
            print(final_msg, flush=True)
    elif final_target == "agy" and final_result_path.is_file():
        _, turns = parse_agy_result_json(final_result_path)
        if turns:
            final_msg = redact_secrets(turns[-1][1].strip())
            if final_msg:
                print(final_msg, flush=True)
    return int(exit_code) if isinstance(exit_code, int) else 1


def cmd_watch(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="takeover.py watch",
        description="Stream live progress of an active or recent takeover until completion",
    )
    parser.add_argument("run_id", nargs="?", help="Optional takeover run ID (defaults to latest in worktree)")
    parser.add_argument("--worktree", type=Path, help="Optional worktree path")
    parser.add_argument("--poll-interval", type=float, default=1.0, help="Polling interval in seconds")
    args = parser.parse_args(argv)

    try:
        state_dir = state_base_dir()
    except RuntimeError as exc:
        parser.exit(2, f"{exc}\n")

    run_dir = resolve_watch_run_dir(args.run_id, args.worktree, state_dir)
    if run_dir is None:
        parser.exit(1, "未找到可跟踪的接力任务记录。\n")
    return watch_takeover_run(run_dir, poll_interval=args.poll_interval)


def extract_trailing_session_quota_error(log_path: Path, max_bytes: int = 131072) -> str | None:
    """Return quota error evidence ONLY if the session's trailing turn ended in a quota error without later recovery."""
    if not log_path.is_file():
        return None
    try:
        with log_path.open("rb") as handle:
            end = handle.seek(0, os.SEEK_END)
            start = max(0, end - max_bytes)
            handle.seek(start, os.SEEK_SET)
            raw = handle.read(end - start)
        if start > 0 and b"\n" in raw:
            raw = raw.split(b"\n", 1)[1]
        lines = raw.decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None

    trailing_error: str | None = None
    for raw_line in lines:
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue

        ev_type = str(obj.get("type") or obj.get("event") or "")
        payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
        source_field = str(obj.get("source") or "")

        # New user turn or normal assistant completion clears any earlier historical error
        is_user_turn = (
            (ev_type == "response_item" and payload.get("type") == "message" and payload.get("role") == "user")
            or (ev_type == "event_msg" and payload.get("type") == "user_message")
            or (source_field == "USER_EXPLICIT" and ev_type == "USER_INPUT")
        )
        if is_user_turn:
            trailing_error = None
            continue

        assistant_text = ""
        if ev_type == "response_item" and payload.get("type") == "message" and payload.get("role") == "assistant":
            assistant_text = extract_text_from_content_items(payload.get("content"))
        elif ev_type == "event_msg" and payload.get("type") == "agent_message" and isinstance(payload.get("message"), str):
            assistant_text = payload["message"]
        elif ev_type == "item.completed" and isinstance(obj.get("item"), dict) and obj["item"].get("type") in {"agent_message", "message"}:
            assistant_text = str(obj["item"].get("text") or extract_text_from_content_items(obj["item"].get("content")))
        elif source_field == "MODEL" and ev_type == "PLANNER_RESPONSE" and isinstance(obj.get("content"), str):
            assistant_text = obj["content"]

        if assistant_text.strip():
            # A normal assistant reply proves the session continued past any previous error.
            trailing_error = None

        err = obj.get("error") or payload.get("error")
        is_err_event = (
            bool(obj.get("is_error"))
            or ev_type in {"error", "turn.failed", "ERROR", "SYSTEM_ERROR"}
            or (ev_type == "event_msg" and payload.get("type") in {"error", "stream_error", "turn_aborted"})
            or str(obj.get("status") or "").upper() == "FAILED"
            or err is not None
        )
        if not is_err_event:
            continue

        err_parts: list[str] = []
        if isinstance(err, dict):
            for k in ("message", "code", "type", "details"):
                if isinstance(err.get(k), str):
                    err_parts.append(err[k])
        elif isinstance(err, str):
            err_parts.append(err)
        for container in (obj, payload):
            for k in ("message", "error_message", "reason", "content"):
                if isinstance(container.get(k), str):
                    err_parts.append(container[k])
        joined = " ".join(err_parts)
        if joined and PROVIDER_QUOTA_ERROR_RE.search(joined):
            trailing_error = compact_one_line(joined, limit=160)

    return trailing_error


def detect_quota_exhaustion_in_worktree(
    root: Path,
    *,
    source: str = "auto",
) -> dict[str, Any]:
    """Inspect worktree-scoped native session logs for an unrecovered trailing quota/429 failure."""
    order = [source] if source in {"codex", "agy"} else ["codex", "agy"]
    candidates: list[tuple[float, str, str | None, Path]] = []
    for item in order:
        if item == "codex":
            sid, turns, log_path = scan_codex_sessions(root)
        else:
            sid, turns, log_path = scan_agy_sessions(root)
        if log_path and log_path.is_file() and (sid or turns):
            try:
                mtime = log_path.stat().st_mtime
            except OSError:
                mtime = 0.0
            candidates.append((mtime, item, sid, log_path))

    if not candidates:
        return {
            "worktree": str(root),
            "source": "none",
            "session_id": None,
            "log_path": None,
            "quota_exhausted": False,
            "suggested_target": None,
            "evidence": None,
        }

    candidates.sort(key=lambda c: c[0], reverse=True)
    _, src, sid, log_path = candidates[0]
    evidence = extract_trailing_session_quota_error(log_path)
    exhausted = bool(evidence)
    suggested = ("agy" if src == "codex" else "codex") if exhausted else None
    return {
        "worktree": str(root),
        "source": src,
        "session_id": sid,
        "log_path": str(log_path),
        "quota_exhausted": exhausted,
        "suggested_target": suggested,
        "evidence": evidence,
    }


def cmd_detect_quota(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="takeover.py detect-quota",
        description="Check current worktree's native session logs for quota/429 exhaustion and optionally trigger handoff",
    )
    parser.add_argument("--worktree", type=Path, help="Optional worktree path")
    parser.add_argument(
        "--source",
        choices=("auto", "codex", "agy"),
        default="auto",
        help="Native session source to inspect (default: auto)",
    )
    parser.add_argument(
        "--handoff",
        action="store_true",
        help="When quota exhaustion is detected and auto-orchestration is enabled, immediately launch takeover to the opposite agent",
    )
    parser.add_argument("--follow", action="store_true", help="Stream live takeover progress when --handoff triggers")
    parser.add_argument("--cascade-on-quota", action="store_true", help="Forward --cascade-on-quota when --handoff triggers")
    args = parser.parse_args(argv)

    if not is_auto_orchestration_enabled():
        parser.exit(2, "AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 限额检测。\n")

    root = resolve_git_root(args.worktree)
    report = detect_quota_exhaustion_in_worktree(root, source=args.source)
    if not args.handoff or not report["quota_exhausted"] or not report["suggested_target"]:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    handoff_argv = ["--target", str(report["suggested_target"])]
    if args.follow:
        handoff_argv.append("--follow")
    if args.cascade_on_quota:
        handoff_argv.append("--cascade-on-quota")
    if args.worktree:
        os.chdir(root)
    return run_takeover_cli(handoff_argv)


def run_takeover_cli(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "handoff",
        nargs="?",
        type=Path,
        help="Optional handoff Markdown inside the worktree (defaults to .anticx/handoff.md with auto-packing).",
    )
    parser.add_argument(
        "--target",
        choices=("agy", "codex"),
        default="agy",
        help="Target coding agent to take over the worktree (default: agy).",
    )
    parser.add_argument("--model", help="Optional model override; otherwise uses AI Quota Meter selection.")
    parser.add_argument("--task", help="Short display label for the handoff (not sent to the agent).")
    parser.add_argument("--effort", help="Optional reasoning effort override for Codex takeover.")
    parser.add_argument("--test-output", type=Path, help="Optional file containing recent test output to pack.")
    parser.add_argument("--source-session", help="Optional outgoing session ID to record for later resume.")
    parser.add_argument("--resume-session", help="Explicit target session ID to resume with delta handoff.")
    parser.add_argument("--no-resume", action="store_true", help="Force a fresh session instead of resuming.")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SECONDS, metavar="SECONDS",
                        help="Combined resume and fresh execution budget in seconds (default: 1200).")
    parser.add_argument(
        "--cascade-on-quota",
        action="store_true",
        help="If the target agent fails due to quota/429 exhaustion, re-pack context and cascade once to the opposite agent.",
    )
    parser.add_argument(
        "--follow",
        action="store_true",
        help="Stream live takeover progress to stdout until the target agent completes.",
    )
    args = parser.parse_args(argv)

    if not 1 <= args.timeout <= 2_147_483_647:
        parser.error("--timeout must be a positive number of seconds up to 2147483647")
    if not is_auto_orchestration_enabled():
        parser.exit(2, "AI 额度中的「自动编排」开关未打开，已忽略跨 Agent 接力。\n")

    root = resolve_git_root()

    env = os.environ.copy()
    runtime_path = Path(__file__).resolve().with_name("runtime-path")
    if runtime_path.is_file():
        env["PATH"] = runtime_path.read_text(encoding="utf-8").strip()
    for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        env.pop(key, None)

    try:
        state = state_base_dir()
    except RuntimeError as exc:
        parser.exit(2, f"{exc}\n")
    prune_stale_run_dirs(state)

    scope = worktree_scope(root)
    lock_path = state / f"{scope}.lock"
    with lock_path.open("a+") as lock:
        if os.name == "posix" and fcntl is not None:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                parser.exit(2, "Another takeover is still running in this worktree.\n")
        elif sys.platform == "win32" and msvcrt is not None:
            try:
                # Keep byte 1 until the worker owns byte 0. A second launcher
                # cannot enter the gap between the initial check and takeover.
                lock.seek(1)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                parser.exit(2, "Another takeover is still running in this worktree.\n")

        try:
            packed = pack_worktree_context(
                root,
                handoff_arg=args.handoff,
                target=args.target,
                test_output_path=args.test_output,
                source_session_override=args.source_session,
                state_dir=state,
            )
        except ValueError as exc:
            parser.error(str(exc))

        handoff: Path = packed["handoff_path"]
        context_pack: Path = packed["context_pack_path"]
        outgoing_agent: str = packed["outgoing_agent"]
        branch: str = packed["branch"]
        current_head: str = packed["head"]
        ledger: dict[str, Any] = packed["ledger"]

        target_entry = ledger.get("sessions", {}).get(args.target)
        saved_sid = (
            target_entry.get("session_id")
            if isinstance(target_entry, dict) and isinstance(target_entry.get("session_id"), str)
            else None
        )
        base_head = (
            target_entry.get("head_at_handoff")
            if isinstance(target_entry, dict) and isinstance(target_entry.get("head_at_handoff"), str)
            else None
        )
        resume_sid = None if args.no_resume else (args.resume_session or saved_sid)

        run_id = uuid.uuid4().hex
        run_dir = state / run_id
        run_dir.mkdir(mode=0o700)
        result = run_dir / ("result.jsonl" if args.target == "codex" else "result.json")
        diagnostics = run_dir / "stderr.log"
        progress_log = run_dir / "progress.log"
        summary = run_dir / "last_message.txt"

        rel_handoff = handoff.relative_to(root).as_posix()
        rel_pack = context_pack.relative_to(root).as_posix()

        full_prompt = (
            f"若仓库存在 AGENTS.md 则先阅读，遵循已安装的 anticx Skill，并阅读交接记录 {rel_handoff} 以及自动上下文快照 {rel_pack}"
            "（需要更多细节时使用 get_checkpoint 或 read_handoff_transcript 核对当前工作区记录）。"
            "核对分支、HEAD 和已有改动，在交接授权的项目范围内继续剩余工作。"
            "保留已有修改，按项目约定执行相关测试，将实际进度、关键决策和验证结果及时写回交接记录与 .anticx/checkpoint.json。"
            "直接使用当前配置的模型执行，避免在接管进程内再次套娃派发其他写入方。"
            "交付前汇总剩余的阻塞和检查结果。"
        )

        if args.target == "codex":
            fresh_cmd, selected_model = build_codex_command(
                parser, env, args.model, args.effort, full_prompt, summary
            )
        else:
            fresh_cmd, selected_model = build_agy_command(
                parser, env, args.model, full_prompt, timeout_seconds=args.timeout
            )

        resume_cmd: list[str] | None = None
        if resume_sid:
            delta_summary = build_delta_summary(root, base_head, current_head)
            delta_prompt = (
                f"写入权已切回当前会话。请结合交接记录 {rel_handoff} 与实时快照 {rel_pack} 继续剩余工作"
                "（如需上一任对话细节可调用 read_handoff_transcript 核对当前工作区记录）。\n\n"
                f"{delta_summary}\n\n"
                "保留已有改动，执行相关测试，将进度与决策更新至交接记录及 .anticx/checkpoint.json，避免套娃派发其他写入方。"
            )
            if args.target == "codex":
                resume_cmd, _ = build_codex_command(
                    parser,
                    env,
                    args.model,
                    args.effort,
                    delta_prompt,
                    summary,
                    resume_session_id=resume_sid,
                )
            else:
                resume_cmd, _ = build_agy_command(
                    parser,
                    env,
                    args.model,
                    delta_prompt,
                    resume_session_id=resume_sid,
                    timeout_seconds=args.timeout,
                )

        result.touch()
        diagnostics.touch()
        progress_log.touch()

        try:
            _, baseline = dirty_snapshot(root, allow_submodules=True)
        except (OSError, ValueError, subprocess.SubprocessError):
            baseline = None
        worker_spec = {
            "wait_for_launcher": True,
            "timeout_seconds": args.timeout,
            "cascade_on_quota": bool(args.cascade_on_quota),
            "baseline": baseline,
            "run_id": run_id,
            "worktree": str(root),
            "branch": branch,
            "start_head": current_head,
            "from_agent": outgoing_agent,
            "model": selected_model,
            "state_dir": str(state),
            "run_dir": str(run_dir),
            "lock_path": str(lock_path),
            "handoff_path": str(handoff),
            "target": args.target,
            "result": str(result),
            "diagnostics": str(diagnostics),
            "progress_log": str(progress_log),
            "resume_session_id": resume_sid,
            "resume_cmd": resume_cmd,
            "fresh_cmd": fresh_cmd,
        }
        spec_path = run_dir / "worker_spec.json"
        atomic_write_json(spec_path, worker_spec)

        popen_kwargs: dict[str, Any] = {
            "cwd": root,
            "env": env,
            "stdin": subprocess.PIPE,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "posix":
            popen_kwargs["start_new_session"] = True
            popen_kwargs["pass_fds"] = (lock.fileno(),)
        elif sys.platform == "win32":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
                subprocess, "DETACHED_PROCESS", 0
            )

        child = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--_worker", str(spec_path)],
            **popen_kwargs,
        )
        if sys.platform == "win32":
            ready_deadline = time.monotonic() + 15
            while not (run_dir / "lock.ready").exists():
                if child.poll() is not None or time.monotonic() >= ready_deadline:
                    child.stdin.close()
                    parser.exit(2, "接力进程未能取得工作区锁，已取消启动。\n")
                time.sleep(0.05)

        mode = "resume" if resume_cmd else "fresh"
        info: dict[str, Any] = {
            "id": run_id,
            "kind": "takeover",
            "task": compact_one_line(args.task or "接管工作区并继续交接任务"),
            "started_at": utc_now_iso(),
            "supports_cancel": True,
            "timeout_seconds": args.timeout,
            "pid": child.pid,
            "from_agent": outgoing_agent,
            "target": args.target,
            "mode": mode,
            "worktree": str(root),
            "branch": branch,
            "start_head": current_head,
            "handoff": str(handoff),
            "context_pack": str(context_pack),
            "handoff_auto_created": packed["handoff_auto_created"],
            "model": selected_model,
            "result": str(result),
            "diagnostics": str(diagnostics),
            "progress_log": str(progress_log),
        }
        if resume_sid:
            info["resume_session_id"] = resume_sid
        if args.target == "codex":
            info["last_message"] = str(summary)

        atomic_write_json(run_dir / "run.json", info)

        append_attribution_event(
            root,
            {
                "event": "handoff_started",
                "run_id": run_id,
                "from_agent": outgoing_agent,
                "target": args.target,
                "model": selected_model,
                "mode": mode,
                "start_head": current_head,
                "dirty_files_at_handoff": sorted(baseline) if baseline is not None else None,
            },
        )

        mode_label = "增量续跑中" if mode == "resume" else "新会话运行中"
        update_active_takeovers_feed(
            {
                "id": run_id,
                "pid": child.pid,
                "worktree": str(root),
                "repo_name": root.name,
                "branch": branch,
                "from_agent": outgoing_agent,
                "target": args.target,
                "model": selected_model,
                "mode": mode,
                "state": "running",
                "exit_code": None,
                "completed_at": None,
                "log_path": str(progress_log),
                "summary": f"{agent_display_name(outgoing_agent)} → {agent_display_name(args.target)}（{mode_label}）",
            }
        )

        ledger["last_handoff"] = {
            "run_id": run_id,
            "target": args.target,
            "mode": mode,
            "head_commit": current_head,
            "run_dir": str(run_dir),
            "timestamp": utc_now_iso(),
        }
        t_sessions = ledger.setdefault("sessions", {})
        t_prev = t_sessions.get(args.target) if isinstance(t_sessions.get(args.target), dict) else {}
        t_updated = dict(t_prev)
        t_updated["last_run_dir"] = str(run_dir)
        t_updated["head_at_handoff"] = current_head
        t_updated["updated_at"] = utc_now_iso()
        if resume_sid:
            t_updated["session_id"] = resume_sid
        t_sessions[args.target] = t_updated
        save_session_ledger(root, ledger, state)

        # A fast child must not finish before the parent publishes "running".
        child.stdin.write(b"1")
        child.stdin.close()
        print(json.dumps(info, ensure_ascii=False), flush=True)

    if args.follow:
        return watch_takeover_run(run_dir, worker=child)
    return 0


def main() -> None:
    if len(sys.argv) >= 3 and sys.argv[1] == "--_worker":
        sys.exit(run_worker(Path(sys.argv[2])))
    if len(sys.argv) >= 2 and sys.argv[1] == "watch":
        if not is_auto_orchestration_enabled():
            sys.exit("AI 额度中的「自动编排」未开启。")
        sys.exit(cmd_watch(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "checkpoint":
        sys.exit(cmd_checkpoint(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "transcript":
        sys.exit(cmd_transcript(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] in {"review-pack", "review_pack"}:
        sys.exit(cmd_review_pack(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "history":
        sys.exit(cmd_history(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] == "pack":
        sys.exit(cmd_pack(sys.argv[2:]))
    if len(sys.argv) >= 2 and sys.argv[1] in {"detect-quota", "detect_quota"}:
        sys.exit(cmd_detect_quota(sys.argv[2:]))
    sys.exit(run_takeover_cli(sys.argv[1:]))


if __name__ == "__main__":
    main()
