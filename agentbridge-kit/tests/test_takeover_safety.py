"""Offline regression tests using throwaway Git repositories and agent transcripts."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "agentbridge-kit/current/takeover.py"
BRIDGES = [ROOT / f"quota-meter/{platform}/AgentBridge/bridge.mjs" for platform in ("macos", "windows")]


class SafetyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.repo = self.base / "项目 demo"
        self.repo.mkdir()
        (self.base / "auto-orchestration").write_text("on")
        self.env = dict(os.environ, ANTICX_PREFERENCES_DIR=str(self.base), HOME=str(self.base),
                        CODEX_HOME=str(self.base / "codex"), ANTIGRAVITY_BRAIN_DIR=str(self.base / "brain"),
                        ANTICX_STATE_DIR=str(self.base / "state"), PYTHONIOENCODING="utf-8")
        self.env.pop("AGENTBRIDGE_MCP_JS", None)
        self.git("init", "-q")
        self.tracked = self.repo / "file with space"
        self.tracked.write_text("base")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=t@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "seed")
        self.cache = self.repo / ".anticx"
        self.cache.mkdir()
        (self.repo / ".git/info/exclude").write_text("/.anticx/\n")
        spec = importlib.util.spec_from_file_location("takeover", CLI)
        self.t = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.t)

    def command(self, *args, data=None, check=True):
        return subprocess.run(args, cwd=self.repo, input=data, capture_output=True, check=check,
                              env=self.env, encoding="utf8", timeout=20)

    def git(self, *args):
        return self.command("git", *args).stdout.strip()

    def test_same_status_dirty_and_untracked_edits_block_replay(self):
        new = self.repo / "draft.txt"
        new.write_text("first")
        self.tracked.write_text("start")
        for path in (self.tracked, new, self.repo / "created", self.cache / "handoff.md"):
            with self.subTest(path=path.name):
                before = self.t.worktree_fingerprint(self.repo)
                path.write_text("other")
                after = self.t.worktree_fingerprint(self.repo)
                self.assertNotEqual(before, after)
                self.assertFalse(self.t.should_fallback_to_fresh(1, "session not found", before, after))

    def test_staging_another_version_blocks_replay(self):
        self.tracked.write_text("one")
        self.git("add", ".")
        before = self.t.worktree_fingerprint(self.repo)
        self.tracked.write_text("two")
        self.git("add", ".")
        after = self.t.worktree_fingerprint(self.repo)
        self.assertNotEqual(before, after)
        self.assertFalse(self.t.should_fallback_to_fresh(1, "context_length_exceeded", before, after))

    def test_only_preflight_resume_failures_can_retry(self):
        fp = self.t.worktree_fingerprint(self.repo)
        self.assertIsNotNone(fp)
        for error in ("session not found", "context_length_exceeded", "Error: no such session",
                      '{"type":"turn.failed","error":{"message":"context_length_exceeded"}}'):
            self.assertTrue(self.t.should_fallback_to_fresh(1, error, fp, fp), error)
        for error in ("", "runtime error", "429 session not found", "failed to load plugin",
                      "permission denied", "invalid session\nquota exceeded",
                      '{"type":"item.started","item":{"type":"command_execution"}}\nsession not found',
                      '{"event":"step_update","step_update":{"step_type":"run_command"}}\ncontext_length_exceeded',
                      '{"type":"item.completed","item":{"text":"no such session"}}'):
            self.assertFalse(self.t.should_fallback_to_fresh(1, error, fp, fp), error)
        self.assertFalse(self.t.should_fallback_to_fresh(0, "unknown session", fp, fp))
        self.assertFalse(self.t.should_fallback_to_fresh(-9, "unknown session", fp, fp))
        missing = self.t.worktree_fingerprint(self.base / "absent")
        self.assertFalse(self.t.should_fallback_to_fresh(1, "session not found", missing, missing))

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_real_worker_preserves_failure_after_edit_and_retries_clean_start_once(self):
        fake = self.base / "codex-stub"
        fake.write_text("""#!/bin/sh
case " $* " in
  *" resume "*)
    echo resume >> "$HOME/calls"
    if [ "$EDIT" = yes ]; then printf after > "file with space"; fi
    echo "session not found" >&2
    exit 7 ;;
  *) echo fresh >> "$HOME/calls" ;;
esac
""")
        fake.chmod(0o700)
        for edit, expected, code in [("yes", ["resume"], 7), ("no", ["resume", "fresh"], 0)]:
            with self.subTest(edit=edit):
                self.tracked.write_text("prior")
                calls = self.base / "calls"
                calls.write_text("")
                self.env.update(CODEX_BIN=str(fake), EDIT=edit)
                p = self.command(sys.executable, CLI, "--target", "codex", "--resume-session", "test",
                                 "--follow", check=False)
                self.assertEqual(calls.read_text().splitlines(), expected, p.stderr)
                self.assertEqual(p.returncode, code, p.stdout)

    def log(self, source, *events):
        if source == "agy":
            path = self.base / "brain" / "11111111-1111-1111-1111-111111111111/.system_generated/logs/transcript.jsonl"
        else:
            path = self.base / "codex/sessions/test.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events), encoding="utf8")
        return path

    def check_transcript(self, source, expected=None, forbidden="FOREIGN"):
        for tool in [CLI, *BRIDGES]:
            with self.subTest(tool=str(tool), source=source, expected=expected):
                if tool == CLI:
                    out = self.command(sys.executable, tool, "transcript", "--source", source).stdout
                else:
                    req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": "read_handoff_transcript", "arguments": {"source": source}}}
                    reply = json.loads(self.command("node", tool, data=json.dumps(req)+"\n").stdout)
                    self.assertFalse(reply["result"].get("isError"), reply)
                    out = reply["result"]["content"][0]["text"]
                self.assertNotIn(forbidden, out)
                if expected:
                    self.assertIn(expected, out)

    def test_agy_requires_metadata_not_a_path_in_text(self):
        message = {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": f"FOREIGN {self.repo}"}
        for cwd in (None, str(self.repo)+"-other", ".", str(self.repo/"missing")):
            self.log("agy", dict(message, cwd=cwd))
            self.check_transcript("agy")
        self.log("agy", dict(message, cwd=str(self.repo), content="LOCAL"))
        self.check_transcript("agy", "LOCAL")
        self.log("agy", dict(message, cwd=str(self.repo)), dict(message, cwd=str(self.base)))
        self.check_transcript("agy")

    def test_nested_repos_mixed_sessions_and_valid_subdirectory(self):
        sub = self.repo / "sub"
        sub.mkdir()
        meta = {"type": "session_meta", "payload": {"cwd": str(sub)}}
        msg = {"type": "event_msg", "payload": {"type": "user_message", "message": "LOCAL"}}
        self.log("codex", meta, msg)
        self.check_transcript("codex", "LOCAL")
        msg["payload"]["message"] = "FOREIGN"
        self.log("codex", meta, msg, {"type":"turn_context", "payload":{"cwd":str(self.base)}})
        self.check_transcript("codex")
        self.git("init", "-q", "sub")
        self.log("codex", meta, msg)
        self.check_transcript("codex")
        self.log("agy", {"type":"USER_INPUT","source":"USER_EXPLICIT","cwd":str(sub),"content":"FOREIGN"})
        self.check_transcript("agy")

    def test_ledger_and_run_both_belong_to_current_worktree(self):
        run = self.base / "run"
        run.mkdir()
        (run / "last_message.txt").write_text("FOREIGN")
        for owner, recorded in [(self.base, self.repo), (self.repo, self.base), (self.repo, self.repo)]:
            ledger = {"worktree":str(owner), "sessions":{}, "last_handoff":{"target":"agy","run_dir":str(run)}}
            (self.cache/"sessions.json").write_text(json.dumps(ledger))
            (run/"run.json").write_text(json.dumps({"worktree":str(recorded),"target":"agy"}))
            valid = owner == recorded == self.repo
            if valid:
                (run / "last_message.txt").write_text("LOCAL")
            self.check_transcript("last_run", "LOCAL" if valid else None)

    def test_cached_transcripts_must_be_bound_to_worktree(self):
        cached = self.cache / "last-transcript.md"
        cached.write_text("FOREIGN")
        self.check_transcript("auto")
        self.check_transcript("cached")
        native = self.log("codex", {"type":"session_meta","payload":{"cwd":str(self.repo)}},
                          {"type":"event_msg","payload":{"type":"user_message","message":"LOCAL"}})
        self.command(sys.executable, CLI, "pack")
        native.unlink()
        self.check_transcript("cached", "LOCAL")
        self.check_transcript("agy", forbidden="LOCAL")
        # Querying cached transcript preserves turn headings consistently across CLI and bridge.
        (self.cache / "last-transcript.md").write_text(
            "Worktree: " + json.dumps(str(self.repo)) + "\n"
            "### Conversation Slice (Source: codex-native)\n\n"
            "#### Initial User Goal\nfirst turn\n\n"
            "#### Turn #2 (assistant)\nmatched NeedleValue here\nsecond line\n",
            encoding="utf8",
        )
        cli_q = self.command(sys.executable, CLI, "transcript", "--source", "cached", "--query", "NeedleValue").stdout
        self.assertIn("### Conversation Slice", cli_q)
        self.assertIn("#### Turn #2 (assistant)", cli_q)
        self.assertIn("second line", cli_q)
        for bridge in BRIDGES:
            req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": "read_handoff_transcript", "arguments": {"source": "cached", "query": "NeedleValue"}}}
            out = json.loads(self.command("node", bridge, data=json.dumps(req) + "\n").stdout)["result"]["content"][0]["text"]
            self.assertIn("### Conversation Slice", out)
            self.assertIn("#### Turn #2 (assistant)", out)
            self.assertIn("second line", out)
        moved = self.base / "renamed"
        self.repo.rename(moved)
        self.repo = moved
        self.check_transcript("auto", forbidden="LOCAL")

    def test_nested_repo_keeps_attribution_while_fingerprint_fails_closed(self):
        nested = self.repo / "nested-repo"
        nested.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=nested, env=self.env, check=True)
        (nested / "inner.txt").write_text("inner")
        # Strict worktree_fingerprint still fails closed on untracked nested repo directories.
        self.assertIsNone(self.t.worktree_fingerprint(self.repo))
        # Attribution baseline skips nested repo directory so normal file changes are still counted.
        _, baseline = self.t.dirty_snapshot(self.repo, allow_submodules=True)
        self.tracked.write_text("updated")
        head = self.git("rev-parse", "HEAD")
        touched = self.t.collect_touched_files(self.repo, head, head, baseline)
        self.assertEqual(touched, ["file with space"])

    def test_prune_stale_run_dirs_preserves_active_and_recent(self):
        state = self.base / "state"
        state.mkdir(parents=True, exist_ok=True)
        old_dir = state / ("a" * 32)
        recent_dir = state / ("b" * 32)
        active_dir = state / ("c" * 32)
        for d in (old_dir, recent_dir, active_dir):
            d.mkdir()
        (old_dir / "run.json").write_text(json.dumps({"id": old_dir.name, "completed_at": "2020-01-01T00:00:00Z"}))
        (recent_dir / "run.json").write_text(json.dumps({"id": recent_dir.name, "completed_at": self.t.utc_now_iso()}))
        (active_dir / "run.json").write_text(json.dumps({"id": active_dir.name, "pid": os.getpid()}))
        self.t.prune_stale_run_dirs(state, max_age_seconds=3600)
        self.assertFalse(old_dir.exists())
        self.assertTrue(recent_dir.exists())
        self.assertTrue(active_dir.exists())

    def test_legacy_unverified_session_is_not_resumed(self):
        ledger = {"worktree":str(self.repo), "sessions":{"agy":{"session_id":"stale"}}}
        (self.cache/"sessions.json").write_text(json.dumps(ledger))
        loaded = self.t.load_session_ledger(self.repo)
        self.assertNotIn("session_id", loaded["sessions"].get("agy", {}))
        self.t.save_session_ledger(self.repo, ledger)
        self.assertEqual(self.t.load_session_ledger(self.repo)["sessions"]["agy"]["session_id"], "stale")
        ledger["worktree"] = str(self.base)
        (self.cache/"sessions.json").write_text(json.dumps(ledger))
        self.assertFalse(self.t.load_session_ledger(self.repo)["sessions"])

    def test_copied_checkpoint_is_ignored(self):
        (self.cache / "checkpoint.json").write_text(json.dumps({"worktree":str(self.base),"status":"FOREIGN"}))
        self.assertNotIn("FOREIGN", self.command(sys.executable, CLI, "checkpoint", "get").stdout)
        for bridge in BRIDGES:
            req = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_checkpoint","arguments":{}}}
            self.assertNotIn("FOREIGN", self.command("node", bridge, data=json.dumps(req)+"\n").stdout)

    def test_foreign_run_is_not_followed_by_watch(self):
        state = self.base / "state"
        run = state / "other"
        run.mkdir(parents=True)
        (run / "run.json").write_text(json.dumps({"worktree":str(self.base), "target":"agy"}))
        self.assertIsNone(self.t.resolve_watch_run_dir("other", self.repo, state))
        (run / "run.json").write_text(json.dumps({"worktree":str(self.repo), "target":"agy"}))
        self.assertEqual(self.t.resolve_watch_run_dir("other", self.repo, state), run)

    def test_copied_handoff_does_not_enter_a_new_pack(self):
        (self.cache / "checkpoint.json").write_text(json.dumps({"worktree":str(self.base)}))
        (self.cache / "handoff.md").write_text("FOREIGN")
        (self.cache / "last-test.log").write_text("FOREIGN")
        proc = self.command(sys.executable, CLI, "pack", check=False)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse((self.cache / "context-pack.md").exists())
        self.assertEqual((self.cache / "handoff.md").read_text(), "FOREIGN")

    def test_history_must_match_the_worktree(self):
        other = {"worktree":str(self.base), "event":"handoff_started", "run_id":"FOREIGN"}
        (self.cache / "history.jsonl").write_text(json.dumps(other)+"\n")
        self.t.append_attribution_event(self.repo, {"event":"handoff_started", "run_id":"LOCAL"})
        out = self.command(sys.executable, CLI, "checkpoint", "get").stdout
        self.assertNotIn("FOREIGN", out)
        self.assertIn("LOCAL", out)
        for bridge in BRIDGES:
            req = {"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"get_checkpoint","arguments":{}}}
            out = self.command("node", bridge, data=json.dumps(req)+"\n").stdout
            self.assertNotIn("FOREIGN", out)
            self.assertIn("LOCAL", out)

    def test_relevance_scoring_retains_middle_constraints_errors_and_focus_files(self):
        self.tracked.write_text("changed-content")
        events = [
            {"type": "session_meta", "payload": {"cwd": str(self.repo)}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "INITIAL_GOAL: refactor payment flow"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "ok"}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "MIDDLE_CONSTRAINT: 不要修改 file with space 的导出签名"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "MIDDLE_ERROR: Traceback AssertionError: order total mismatch"}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "好的"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "NOISE_TURN_6"}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "继续"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "NOISE_TURN_8"}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "ok"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "NOISE_TURN_10"}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "RECENT_USER_TURN"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "RECENT_ASSISTANT_TURN"}},
        ]
        self.log("codex", *events)
        cli_out = self.command(sys.executable, CLI, "transcript", "--source", "codex", "--tail-turns", "6").stdout
        self.assertIn("INITIAL_GOAL", cli_out)
        self.assertIn("MIDDLE_CONSTRAINT", cli_out)
        self.assertIn("MIDDLE_ERROR", cli_out)
        self.assertIn("RECENT_ASSISTANT_TURN", cli_out)
        self.assertNotIn("NOISE_TURN_6", cli_out)
        for bridge in BRIDGES:
            req = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "read_handoff_transcript", "arguments": {"source": "codex", "tail_turns": 6}},
            }
            out = json.loads(self.command("node", bridge, data=json.dumps(req) + "\n").stdout)["result"]["content"][0]["text"]
            self.assertIn("INITIAL_GOAL", out)
            self.assertIn("MIDDLE_CONSTRAINT", out)
            self.assertIn("MIDDLE_ERROR", out)
            self.assertIn("RECENT_ASSISTANT_TURN", out)
            self.assertNotIn("NOISE_TURN_6", out)

    def test_detect_quota_scopes_to_worktree_and_identifies_429(self):
        # Must fail closed when auto-orchestration is off.
        (self.base / "auto-orchestration").write_text("off")
        gated = self.command(sys.executable, CLI, "detect-quota", check=False)
        self.assertEqual(gated.returncode, 2)
        (self.base / "auto-orchestration").write_text("on")

        # Foreign worktree 429 must be ignored.
        self.log(
            "codex",
            {"type": "session_meta", "payload": {"cwd": str(self.base)}},
            {"type": "turn.failed", "error": {"message": "HTTP 429 rate_limit_exceeded"}},
        )
        foreign = json.loads(self.command(sys.executable, CLI, "detect-quota").stdout)
        self.assertFalse(foreign["quota_exhausted"])
        self.assertEqual(foreign["source"], "none")

        # Discussing HTTP 429 / rate_limit.py in prose must NOT be flagged as quota exhaustion.
        self.log(
            "codex",
            {"type": "session_meta", "payload": {"cwd": str(self.repo)}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "fix HTTP 429 in rate_limit.py"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "Updated rate_limit.py to return 429 Too Many Requests"}},
        )
        prose = json.loads(self.command(sys.executable, CLI, "detect-quota").stdout)
        self.assertFalse(prose["quota_exhausted"])

        # Matching worktree trailing 429 is detected and suggests opposite agent.
        self.log(
            "codex",
            {"type": "session_meta", "payload": {"cwd": str(self.repo)}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "continue"}},
            {"type": "turn.failed", "error": {"message": "HTTP 429 rate_limit_exceeded"}},
        )
        local = json.loads(self.command(sys.executable, CLI, "detect-quota").stdout)
        self.assertTrue(local["quota_exhausted"])
        self.assertEqual(local["source"], "codex")
        self.assertEqual(local["suggested_target"], "agy")
        self.assertIn("429", local["evidence"])

        # Historical 429 followed by a recovered turn must NOT remain flagged.
        self.log(
            "codex",
            {"type": "session_meta", "payload": {"cwd": str(self.repo)}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "continue"}},
            {"type": "turn.failed", "error": {"message": "HTTP 429 rate_limit_exceeded"}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "retry after reset"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "All tests pass now."}},
        )
        recovered = json.loads(self.command(sys.executable, CLI, "detect-quota").stdout)
        self.assertFalse(recovered["quota_exhausted"])
        self.assertIsNone(recovered["suggested_target"])

    def test_focus_file_boundary_and_initial_goal_offset(self):
        # Bare extensionless filename 'source' must not match prose "open source", only explicit path/code delimiters.
        self.assertFalse(self.t.matches_focus_file("this is an open source library for the user", "source"))
        self.assertTrue(self.t.matches_focus_file("updated `./source` and verified", "source"))

        # Initial User Goal heading still applies when turn 0 is an assistant greeting (first_user_idx == 1).
        self.log(
            "codex",
            {"type": "session_meta", "payload": {"cwd": str(self.repo)}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "Welcome!"}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "REAL_INITIAL_GOAL"}},
            {"type": "event_msg", "payload": {"type": "agent_message", "message": "Working on it."}},
        )
        cli_out = self.command(sys.executable, CLI, "transcript", "--source", "codex").stdout
        self.assertIn("#### Initial User Goal\nREAL_INITIAL_GOAL", cli_out)
        for bridge in BRIDGES:
            req = {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "read_handoff_transcript", "arguments": {"source": "codex"}},
            }
            out = json.loads(self.command("node", bridge, data=json.dumps(req) + "\n").stdout)["result"]["content"][0]["text"]
            self.assertIn("#### Initial User Goal\nREAL_INITIAL_GOAL", out)
