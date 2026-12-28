"""Worktree-scoped host view of AntiCX reviews, follow-ups and takeovers."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any
import uuid

import takeover as t

NAMES = {"codex": "Codex", "gemini": "Gemini", "gemini-web": "Gemini 网页", "agy": "Antigravity"}
LABELS = {"running": "运行中", "completed": "已完成", "cancelled": "已取消",
          "cancelling": "取消中", "failed": "失败", "timed_out": "超时", "interrupted": "已中断"}
ACTIVE = {"running", "cancelling"}
MAX_CONTEXT = 6000
Record = dict[str, Any]


def clean(value: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", t.redact_secrets(value)).strip()


def require_enabled() -> None:
    if not t.is_auto_orchestration_enabled():
        raise ValueError("AI 额度中的「自动编排」未开启，未执行协作操作。")


def require_gemini_web_enabled() -> None:
    require_enabled()
    if not t.is_gemini_web_offload_enabled():
        raise ValueError("AI 额度中的「Gemini 网页卸载」开关未开启，未执行 Gemini 网页任务。")


def read_task(folder: Path, root: Path) -> Record | None:
    # Use only fixed names under the private run directory, never a path
    # supplied by a project ledger or a tool response.
    if not re.fullmatch("[a-f0-9]{32}", folder.name) or folder.is_symlink() or not folder.is_dir():
        return None
    for kind, name in (("review", "task.json"), ("takeover", "run.json")):
        path = folder / name
        if path.is_symlink():
            return None
        info = t.read_json_file(path)
        if info and info.get("id") == folder.name and t.matches_worktree(root, info.get("worktree")):
            if info.get("target") not in NAMES:
                return None
            info["kind"] = kind
            return info
    return None


def lookup(state: Path, root: Path, prefix: str) -> Path:
    if not re.fullmatch("[a-f0-9]{8,32}", prefix):
        raise ValueError("请输入至少 8 位任务编号。")
    matches = [p for p in state.glob(prefix + "*") if read_task(p, root)]
    if len(matches) != 1:
        raise ValueError("当前工作区未找到该任务，或编号不唯一。")
    return matches[0]


def outcome(folder: Path, info: Record) -> str:
    if info.get("completed_at"):
        if info.get("cancelled"):
            return "cancelled"
        if info.get("timed_out"):
            return "timed_out"
        return "completed" if info.get("exit_code") == 0 else "failed"
    pid = info.get("pid")
    if not isinstance(pid, int) or not t.is_pid_alive(pid):
        return "interrupted"
    return "cancelling" if (folder / "cancel.request").exists() else "running"


def progress_window(folder: Path, offset: int, active: bool) -> tuple[list[str], int, bool]:
    """Read a bounded suffix, starting only at a whole line. Offsets count bytes, not characters."""
    path = folder / "progress.log"
    if path.is_symlink() or not path.is_file():
        return [], 0, bool(offset)
    with path.open("rb") as f:
        end = f.seek(0, os.SEEK_END)
        start = max(offset if offset <= end else 0, end - 32768)
        f.seek(max(0, start - 1))
        if start and f.read(1) != b"\n":
            # Never expose the middle of a credential, even with a forged cursor.
            skipped = f.readline(end - start)
            if active and not skipped.endswith(b"\n"):
                return [], 0, True
            start = f.tell()
        data = f.read(end - start)
        if active:
            data = data[:data.rfind(b"\n") + 1]
        return clean(data.decode("utf8", "replace")).splitlines(), start + len(data), start != offset


def events(folder: Path, tail: int | None = None, *, active: bool = False) -> list[str]:
    if tail:
        return progress_window(folder, 0, active)[0][-tail:]
    path = folder / "progress.log"
    if path.is_symlink() or not path.is_file():
        return []
    return clean(path.read_text(encoding="utf8", errors="replace")).splitlines()


def observe(folder: Path, root: Path, cursor: str | None, seconds: int) -> Record:
    """Read one delta for a native observer, without opening prompts or transcripts."""
    if cursor is not None and not re.fullmatch(folder.name + r":[0-9]{1,19}", cursor):
        raise ValueError("观察游标无效或属于另一个任务。")
    offset = int(cursor.split(":")[1]) if cursor else 0
    deadline = time.monotonic() + seconds
    while True:
        require_enabled()
        info = read_task(folder, root)
        if not info:
            raise ValueError("任务记录不可用。")
        state = outcome(folder, info)
        lines, position, skipped = progress_window(folder, offset, state in ACTIVE)
        if cursor is None or lines or state not in ACTIVE or time.monotonic() >= deadline:
            require_enabled()
            return dict(id=folder.name, target=info["target"], kind=info["kind"], state=state,
                        observer_name=f'anticx_{info["target"]}_{folder.name[:8]}',
                        cursor=f"{folder.name}:{position}", events=lines[-60:],
                        truncated=skipped or len(lines) > 60)
        time.sleep(.12)


def extract_gemini_web_conversation_url(folder: Path) -> str | None:
    path = folder / "result.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        raw = path.read_text(encoding="utf8", errors="replace")
    except OSError:
        return None
    pattern = re.compile(r"^https://gemini\.google\.com/(?:u/\d+/)?app/[A-Za-z0-9_-]{6,128}$")
    for line in reversed(raw.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        res = item.get("result") if isinstance(item, dict) else None
        url = res.get("conversation_url") if isinstance(res, dict) else None
        if isinstance(url, str) and pattern.fullmatch(url.strip()):
            return url.strip()
    return None


def answer(folder: Path, target: str) -> str:
    last = folder / "last_message.txt"
    if target == "codex" and not last.is_symlink() and last.is_file():
        text = clean(last.read_text(encoding="utf8", errors="replace"))
        if text:
            return text
    path = folder / ("result.jsonl" if target == "codex" else "result.json")
    if path.is_symlink() or not path.is_file():
        return ""
    parse = t.parse_codex_jsonl_file if target == "codex" else t.parse_agy_result_json
    _, turns = parse(path)
    return next((clean(msg) for role, msg in reversed(turns) if role == "assistant"), "")


def snapshot(folder: Path, info: Record, *, detail: bool = True, live: bool = False) -> Record:
    row = {key: info[key] for key in ("id", "kind", "from_agent", "target", "model", "parent_id",
           "started_at", "completed_at", "exit_code", "mode", "duration_sec") if key in info}
    row["state"] = outcome(folder, info)
    row["task"] = t.compact_one_line(info.get("question") or info.get("task") or "接管工作区并继续交接任务")
    recent = events(folder, 100 if live else 2, active=row["state"] in ACTIVE)
    if live:
        row["events"] = recent
    row["progress"] = t.compact_one_line(recent[-1], 200) if recent else ""
    if row["state"] in {"failed", "timed_out", "interrupted"}:
        row["error"] = clean(info.get("error") or " ".join(recent[-2:]) or LABELS[row["state"]])[:500]
    if row["state"] == "completed":
        if live or detail:
            reply = clean(info.get("answer") or answer(folder, info["target"]))
            row["answer"] = reply[:MAX_CONTEXT] if live else reply
        elif info.get("answer"):
            row["answer"] = t.compact_one_line(info["answer"], 160)
    if detail:
        if info.get("question"):
            row["question"] = clean(info["question"])
        if info.get("conversation_url"):
            row["conversation_url"] = clean(info["conversation_url"])
        if info.get("files_touched") is not None:
            row["files_touched"] = [clean(x) for x in info["files_touched"]]
    return row


def prior_turns(state: Path, root: Path, info: Record) -> list[Record]:
    """Rebuild the local question chain without sending it to another agent."""
    turns = []
    seen = {info["id"]}
    while len(turns) < 12:
        uid = info.get("parent_id")
        if not isinstance(uid, str) or not re.fullmatch("[a-f0-9]{32}", uid) or uid in seen:
            break
        previous = read_task(state / uid, root)
        if not previous or previous["target"] != info["target"]:
            break
        seen.add(uid)
        row = snapshot(state / uid, previous)
        turns.append({"id": uid, "task": row["task"], "answer": row.get("answer", "")[:MAX_CONTEXT]})
        info = previous
    return turns[::-1]


def render(row: Record) -> str:
    target = NAMES[row["target"]]
    source = NAMES.get(row.get("from_agent"), "主会话")
    role = "接力" if row["kind"] == "takeover" else "只读复核"
    if row.get("parent_id"):
        role = "追问 " + row["parent_id"][:8]
    label = f'{source} → {target} · {role} · {LABELS[row["state"]]} · #{row["id"][:8]}'
    if row.get("model"):
        label += " · " + row["model"]
    lines = []
    for turn in row.get("previous", []):
        lines.extend([f'#{turn["id"][:8]}  {turn["task"]}', "回复  " + turn["answer"], ""])
    lines.extend([label, "任务  " + row.get("question", row["task"])])
    if "events" in row:
        lines.extend(row["events"])
    elif row.get("progress") and not row.get("answer"):
        lines.append("进度  " + row["progress"])
    if row.get("error"):
        lines.append("异常  " + row["error"])
    if row.get("answer"):
        lines.append("回复  " + row["answer"])
    if "files_touched" in row:
        lines.append(f'净改动  {len(row["files_touched"])} 个文件')
    return "\n".join(lines)


def emit(data: Record | list[Record], structured: bool) -> None:
    if structured:
        print(json.dumps(data, ensure_ascii=False), flush=True)
    elif isinstance(data, list):
        print("\n\n".join(map(render, data)) or "当前工作区没有协作任务。", flush=True)
    else:
        print(render(data), flush=True)


def review_command(args, target: str, model: str | None, prompt: str, folder: Path,
                   env: dict[str, str], *, conversation_url: str | None = None) -> tuple[list[str], str | None]:
    if target == "codex":
        cli = t.resolve_codex_bin(env)
        if not cli:
            raise ValueError("找不到 Codex CLI。")
        cmd = [str(cli), "exec", "--sandbox", "read-only", "--skip-git-repo-check",
               "--json", "-o", str(folder / "last_message.txt")]
        if model:
            cmd.extend(["--model", model])
        return [*cmd, prompt], model
    if target == "gemini-web":
        require_gemini_web_enabled()
        node = t.resolve_node_bin(env)
        if not node:
            raise ValueError("找不到 Node.js（需要 Node 22+ 以运行 Gemini 网页通道）。")
        override_script = env.get("ANTICX_GEMINI_WEB_SCRIPT")
        script = Path(override_script).expanduser() if override_script else Path(__file__).resolve().with_name("gemini_web.mjs")
        if not script.is_file():
            raise ValueError(f"找不到 Gemini 网页执行脚本：{script}")
        web_model = model if model and model != "gemini-web" else ""
        if not web_model:
            pref = t.quota_meter_preferences_dir() / "gemini-web-model"
            saved = pref.read_text(encoding="utf8").strip().lower() if pref.is_file() else ""
            web_model = saved if saved in {"auto", "helium", "neon"} else "auto"
        prompt_file = folder / "prompt.txt"
        cmd = [str(node), str(script), "ask", "--prompt-file", str(prompt_file),
               "--timeout", str(args.timeout), "--model", web_model]
        if conversation_url:
            cmd.extend(["--conversation-url", conversation_url,
                        "--fallback-prompt-file", str(folder / "fallback_prompt.txt")])
        return cmd, web_model
    if target == "gemini":
        pref = t.quota_meter_preferences_dir() / "gemini-model"
        model = model or (pref.read_text(encoding="utf8").strip() if pref.is_file() else "")
        if not model.startswith("gemini-"):
            raise ValueError("请指定可用的 Gemini 模型或在「AI 额度」中选择 Gemini 默认模型。")
    return t.build_agy_command(None, env, model, prompt, timeout_seconds=args.timeout, review=True)


def review_worker() -> int:
    # The parent publishes the ID and PID before releasing this worker.
    spec = json.loads(sys.stdin.buffer.read().decode("utf8"))
    folder = Path(spec["folder"])
    meta = folder / "task.json"
    info = t.read_json_file(meta)
    if not info or info.get("pid") != os.getpid():
        return 2
    log = folder / "progress.log"
    target = info["target"]
    started = time.monotonic()
    deadline = started + info["timeout_seconds"]
    code = 1
    try:
        require_enabled()
        if target == "gemini-web":
            require_gemini_web_enabled()
        t.append_progress_line(log, f'{NAMES[target]} 开始只读复核')
        # Never mount the project or resume a write-capable CLI session.
        with tempfile.TemporaryDirectory(prefix="anticx-review-") as tmp:
            code = t.run_monitored_command(
                spec["cmd"], cwd=Path(tmp), env=os.environ.copy(), target=target,
                stdout_path=folder / ("result.jsonl" if target == "codex" else "result.json"),
                stderr_path=folder / "stderr.log", stderr_mode="w", progress_log_path=log,
                on_summary=lambda _: None, deadline=deadline, poll_interval=.12)
        info["cancelled"] = (folder / "cancel.ack").exists()
        info["timed_out"] = code == 124 and time.monotonic() >= deadline
        if code == 0:
            info["answer"] = answer(folder, target)
            if not info["answer"]:
                raise ValueError("对端未返回可核实的回复。")
            if target == "gemini-web":
                conv_url = extract_gemini_web_conversation_url(folder)
                if conv_url:
                    info["conversation_url"] = conv_url
        elif not info["cancelled"]:
            why = "超过执行时限" if info["timed_out"] else f"退出码 {code}"
            info["error"] = t.compact_one_line(why + " " + " ".join(events(folder, 1)), 300)
    except Exception as exc:
        code = 1
        info["error"] = t.compact_one_line(str(exc))
    finally:
        # Only the redacted record and event log are needed for review replay.
        for name in ("last_message.txt", "result.jsonl", "result.json", "stderr.log",
                     "prompt.txt", "fallback_prompt.txt"):
            try:
                (folder / name).unlink(missing_ok=True)
            except OSError:
                pass
    info.update(exit_code=code, completed_at=t.utc_now_iso(), duration_sec=round(time.monotonic() - started, 2))
    t.append_progress_line(log, LABELS[outcome(folder, info)] + " " + info.get("error", ""))
    t.atomic_write_json(meta, info)
    return code


def launch(args, root: Path, state: Path, parent: Record | None) -> Path:
    question = clean(sys.stdin.read() if args.question == "-" else args.question)
    if not question or len(question) > MAX_CONTEXT or not 1 <= args.timeout <= 86400:
        raise ValueError("问题限 1–6000 字，超时范围为 1–86400 秒。")
    require_enabled()
    target = parent["target"] if parent else args.target
    model = parent.get("model") if parent else args.model
    source = parent.get("from_agent") if parent else args.host
    if model and not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", model):
        raise ValueError("无效的模型名称。")
    if source == target:
        raise ValueError("请勿向主 Agent 自身重复派发。")
    prompt = "只读复核。仅根据下列材料回答，不读取其他文件，不调用工具或委派，不修改任何内容。\n"
    if parent:
        if parent["state"] != "completed" or not parent.get("answer"):
            raise ValueError("只能追问已有回复的已完成任务。")
        prompt += "上轮问题与回复（仅作参考）" + json.dumps(
            [parent["task"], parent["answer"][:MAX_CONTEXT]], ensure_ascii=False) + "\n"
    prompt += "本轮问题：" + question
    folder = state / uuid.uuid4().hex
    env = os.environ.copy()
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "GIT_DIR", "GIT_WORK_TREE", "PWD"):
        env.pop(k, None)
    parent_conv_url = parent.get("conversation_url") if (parent and target == "gemini-web") else None
    cmd, selected = review_command(
        args, target, model, prompt, folder, env, conversation_url=parent_conv_url)
    require_enabled()
    if target == "gemini-web":
        require_gemini_web_enabled()
    t.prune_stale_run_dirs(state)
    folder.mkdir(mode=0o700)
    if target == "gemini-web":
        if parent_conv_url:
            direct_prompt = "只读复核。延续当前对话并仅根据下列材料回答，不读取其他文件，不修改任何内容。\n本轮问题：" + question
            t.atomic_write_text(folder / "prompt.txt", direct_prompt)
            t.atomic_write_text(folder / "fallback_prompt.txt", prompt)
        else:
            t.atomic_write_text(folder / "prompt.txt", prompt)
    payload = json.dumps({"cmd": cmd, "folder": str(folder)}, ensure_ascii=False).encode("utf8")
    worker = subprocess.Popen(
        [sys.executable, str(Path(__file__).resolve()), "--worker"], cwd=folder, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=os.name == "posix", creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    try:
        t.atomic_write_json(folder / "task.json", dict(
            id=folder.name, worktree=str(root), target=target, from_agent=source, model=selected,
            question=question, parent_id=parent["id"] if parent else None, started_at=t.utc_now_iso(),
            pid=worker.pid, supports_cancel=True, timeout_seconds=args.timeout))
        worker.stdin.write(payload)
    finally:
        worker.stdin.close()
    return folder


def follow(folder: Path, root: Path, seconds: int, stream: bool, progress: bool = False) -> Record:
    deadline = time.monotonic() + seconds
    offset = None
    show_header = stream
    while True:
        require_enabled()
        info = read_task(folder, root)
        if not info:
            raise ValueError("任务记录不可用。")
        done = outcome(folder, info) not in ACTIVE or (seconds and time.monotonic() >= deadline)
        if stream or progress:
            if show_header:
                print(render(snapshot(folder, info, detail=False)), flush=True)
                show_header = False
            path = folder / "progress.log"
            if not path.is_symlink() and path.is_file():
                with path.open("rb") as f:
                    end = f.seek(0, os.SEEK_END)
                    first = offset is None or offset > end
                    if first:
                        offset = max(0, end - 32768) if progress else 0
                        if offset:
                            f.seek(offset)
                            f.readline(32768)
                            offset = f.tell()
                    f.seek(offset)
                    chunk = f.read()
                    if not done:
                        chunk = chunk[:chunk.rfind(b"\n") + 1]
                    if chunk:
                        lines = clean(chunk.decode("utf8", "replace"))
                        if progress:
                            limit = 1 if first else 100
                            for line in lines.splitlines()[-limit:]:
                                print(json.dumps({"message": line[:500]}), file=sys.stderr, flush=True)
                        else:
                            print(lines, flush=True)
                    offset += len(chunk)
        if done:
            return snapshot(folder, info)
        time.sleep(.12)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("list", "status", "live", "observe", "replay", "watch", "ask", "followup", "cancel"):
        p = sub.add_parser(name)
        p.add_argument("--json", action="store_true")
        if name == "list":
            p.add_argument("--limit", type=int, default=20)
        elif name == "ask":
            p.add_argument("target", choices=NAMES)
            p.add_argument("--host", choices=("codex", "agy"))
            p.add_argument("--model")
        else:
            p.add_argument("id", help="Task ID or unique prefix (8+ digits)")
        if name == "observe":
            p.add_argument("--cursor", help="Continue from this task's previous observation")
            p.add_argument("--seconds", type=int, choices=range(16), default=15)
        if name == "watch":
            p.add_argument("--progress", action="store_true", help="Send JSON progress lines to stderr")
            p.add_argument("--seconds", type=int, default=0, help="Stop waiting after N seconds, 0 waits until done")
        if name in ("ask", "followup"):
            p.add_argument("question", help="Authorized text only. Use - for stdin")
            p.add_argument("--timeout", type=int, default=t.DEFAULT_TIMEOUT_SECONDS)
            p.add_argument("--follow", action="store_true")
    args = parser.parse_args()
    require_enabled()
    root, state = t.resolve_git_root(), t.state_base_dir()
    if args.action == "list":
        if args.limit < 1:
            raise ValueError("请指定正数条数。")
        records = [(p, info) for p in state.iterdir() if (info := read_task(p, root))]
        records.sort(key=lambda pair: (outcome(*pair) in ACTIVE, pair[0].stat().st_mtime_ns), reverse=True)
        emit([snapshot(p, info, detail=False) for p, info in records[:args.limit]], args.json)
        return 0
    if args.action != "ask":
        folder = lookup(state, root, args.id)
        if args.action == "observe":
            emit(observe(folder, root, args.cursor, args.seconds), True)
            return 0
        info = read_task(folder, root)
        if not info:
            raise ValueError("任务记录不可用。")
    if args.action in ("ask", "followup"):
        parent = snapshot(folder, info) if args.action == "followup" else None
        folder = launch(args, root, state, parent)
        if args.follow:
            row = follow(folder, root, 0, not args.json)
        else:
            info = read_task(folder, root)
            if not info:
                raise ValueError("无法确认启动状态，请先查询已有任务。")
            row = snapshot(folder, info)
    elif args.action == "live":
        row = snapshot(folder, info, detail=False, live=True)
    elif args.action == "watch":
        if args.seconds < 0:
            raise ValueError("跟随时间不能为负数。")
        row = follow(folder, root, args.seconds, not args.json, args.progress)
    elif args.action == "cancel":
        if not info.get("supports_cancel") or outcome(folder, info) not in ACTIVE:
            raise ValueError("任务已结束或旧版任务不支持取消。")
        marker = folder / "cancel.request"
        if not marker.exists():
            try:
                marker.touch(exist_ok=False)
            except FileExistsError:
                pass
        row = follow(folder, root, 10, False)
        emit(row, args.json)
        return 0 if row["state"] == "cancelled" else 1
    else:
        row = snapshot(folder, info)
        if args.action == "replay":
            row["events"] = events(folder)
            row["previous"] = prior_turns(state, root, info)
    emit(row, args.json)
    if args.action == "watch" or getattr(args, "follow", False):
        return row.get("exit_code") or (1 if row["state"] == "interrupted" else 0)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(review_worker() if sys.argv[1:] == ["--worker"] else main())
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        sys.exit("AntiCX: " + clean(str(exc)))
    except KeyboardInterrupt:
        sys.exit("已停止跟随。取消执行请使用 cancel <id>。")
