"""Exercise the real supervisor against a local dummy CLI, never a model."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import time
import unittest

CLI = Path(__file__).resolve().parents[1] / "current/takeover.py"


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "project"
        self.root.mkdir()
        self.feed = self.home / "active-takeovers.json"
        (self.home / "auto-orchestration").write_text("on")
        self.fake = self.home / "dummy"
        self.env = dict(os.environ, HOME=str(self.home), CODEX_BIN=str(self.fake),
                        ANTICX_PREFERENCES_DIR=str(self.home), ANTICX_STATE_DIR=str(self.home / "runs"),
                        ANTIGRAVITY_BRAIN_DIR=str(self.home / "brain"), CODEX_HOME=str(self.home / "codex"),
                        PYTHONIOENCODING="utf-8")
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "Test")
        self.git("config", "commit.gpgsign", "false")
        (self.root / "source").write_text("base")
        self.git("add", ".")
        self.git("commit", "-qm", "seed")

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True)

    def run_cli(self, body, *args):
        self.fake.write_text("#!/bin/sh\nset -e\n"+body+"\n")
        self.fake.chmod(0o700)
        proc = subprocess.run([sys.executable, CLI, "--target", "codex", "--follow", *args],
                              cwd=self.root, env=self.env, timeout=18, text=True, capture_output=True)
        self.assertTrue(proc.stdout, proc.stderr)
        cmd = json.loads(proc.stdout.splitlines()[0])
        run = json.loads((Path(cmd["result"]).parent / "run.json").read_text())
        self.assertEqual(run["exit_code"], proc.returncode)
        self.assertTrue(run.get("completed_at"))
        return run

    @staticmethod
    def stop_worker(worker):
        if worker.poll() is None:
            worker.kill()
        worker.wait(timeout=5)

    def test_pid_probe_recognizes_live_and_exited_process(self):
        is_alive = runpy.run_path(str(CLI))["is_pid_alive"]
        worker = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(self.stop_worker, worker)
        self.assertTrue(is_alive(worker.pid))
        self.stop_worker(worker)
        self.assertFalse(is_alive(worker.pid))

    def test_simultaneous_progress_updates_keep_all_active_runs(self):
        script = """
import os, runpy, sys, time
update = runpy.run_path(sys.argv[1])['update_active_takeovers_feed']
while not os.path.exists('go'): time.sleep(.01)
for i in range(12):
    update(dict(id=sys.argv[2], state='running', pid=int(sys.argv[3]), summary=str(i)))
"""
        workers = []
        for i in range(12):
            worker = subprocess.Popen([sys.executable, "-c", script, str(CLI), str(i), str(os.getpid())],
                                      cwd=self.root, env=self.env)
            # Always release the temporary working directory before cleanup,
            # including when another worker times out or fails to start.
            self.addCleanup(self.stop_worker, worker)
            workers.append(worker)
        (self.root / "go").touch()
        for worker in workers:
            self.assertEqual(worker.wait(timeout=12), 0)
        self.assertEqual({x["id"]:x["summary"] for x in json.loads(self.feed.read_text())["items"]},
                         {str(i):"11" for i in range(12)})

    def test_terminal_state_does_not_regress(self):
        script = """
import runpy, sys
update = runpy.run_path(sys.argv[1])['update_active_takeovers_feed']
update(dict(id='x', state='completed', exit_code=0))
update(dict(id='x', state='running', exit_code=None))
"""
        subprocess.run([sys.executable, "-c", script, str(CLI)], env=self.env, check=True)
        self.assertEqual(json.loads(self.feed.read_text())["items"][0]["state"], "completed")

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_net_changes_exclude_existing_user_edits(self):
        (self.root / "source").write_text("edited by user")
        (self.root / "staged").write_text("staged")
        self.git("add", "staged")
        (self.root / "draft").write_text("mine")
        (self.root / "草稿 2").write_text("mine")
        run = self.run_cli("echo changed > source; echo changed > '草稿 2'; echo hello > new")
        self.assertEqual(set(run["files_touched"]), {"source", "草稿 2", "new"})
        events = (self.root / ".anticx/history.jsonl").read_text().splitlines()
        self.assertEqual(set(json.loads(events[0])["dirty_files_at_handoff"]), {"source","staged","draft","草稿 2"})
        self.assertEqual(json.loads(events[-1])["files_touched"], run["files_touched"])

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_commit_and_many_new_files_not_truncated(self):
        run = self.run_cli("echo changed > source; git commit -qam updated; for i in $(seq 1 56); do touch file$i; done")
        self.assertEqual(len(run["files_touched"]), 57)
        self.assertIn("source", run["files_touched"])

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_timeout_cleans_up_process_group_and_releases_lock(self):
        start = time.monotonic()
        run = self.run_cli("""
echo attempt >> "$HOME/calls"
trap '' TERM
(sleep 5; echo orphan > "$HOME/orphan") &
echo $! > "$HOME/child"
wait
""", "--timeout", "1", "--resume-session", "test")
        self.assertLess(time.monotonic()-start, 8)
        self.assertEqual(run["exit_code"], 124)
        self.assertTrue(run["timed_out"])
        self.assertEqual((self.home / "calls").read_text().splitlines(), ["attempt"])
        item = json.loads(self.feed.read_text())["items"][0]
        self.assertEqual(item["state"], "failed")
        self.assertIn("超时", item["summary"])
        self.assertEqual(self.run_cli("exit 0", "--no-resume")["exit_code"], 0)
        self.assertFalse((self.home / "orphan").exists())
        with self.assertRaises(ProcessLookupError):
            os.kill(int((self.home / "child").read_text()), 0)

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_unlaunchable_agent_leaves_terminal_status(self):
        self.fake.write_text("#!/nonexistent/interpreter\n")
        self.fake.chmod(0o700)
        proc = subprocess.run([sys.executable, CLI, "--no-resume", "--target", "codex"],
                              cwd=self.root, env=self.env, capture_output=True, check=True, text=True, timeout=6)
        path = Path(json.loads(proc.stdout)["result"]).parent / "run.json"
        for _ in range(40):
            info = json.loads(path.read_text())
            if info.get("completed_at"):
                break
            time.sleep(.1)
        self.assertTrue(info.get("completed_at"))
        self.assertNotEqual(info["exit_code"], 0)
        self.assertEqual(json.loads(self.feed.read_text())["items"][0]["state"], "failed")

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_agy_override_and_shared_fallback_deadline(self):
        self.fake.write_text("""#!/bin/sh
echo "$*" >> "$HOME/args"
case " $* " in
  *" --resume "*) sleep 1; echo 'unknown session' >&2; exit 2 ;;
  *) sleep 3.5; echo late > "$HOME/late" ;;
esac
""")
        self.fake.chmod(0o700)
        self.env["AGY_BIN"] = str(self.fake)
        proc = subprocess.run([sys.executable, CLI, "--target", "agy", "--follow", "--timeout", "4",
                               "--resume-session", "session"], cwd=self.root, env=self.env, capture_output=True,
                               timeout=15, text=True)
        args = (self.home / "args").read_text()
        self.assertEqual(args.count("--print-timeout 4s"), 2)
        self.assertEqual(proc.returncode, 124, proc.stdout)
        self.assertFalse((self.home / "late").exists())

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_preexisting_staged_file_committed_unchanged_is_not_attributed(self):
        (self.root / "source").write_text("user edit")
        self.git("add", "source")
        run = self.run_cli("git commit -qm staged")
        self.assertEqual(run["files_touched"], [])

    @unittest.skipUnless(sys.platform == "win32", "requires native Windows process management")
    def test_windows_supervisor_stops_child_tree(self):
        import runpy

        monitor = runpy.run_path(str(CLI))["run_monitored_command"]
        marker = self.home / "orphan"
        child = f"import time; from pathlib import Path; time.sleep(5); Path({str(marker)!r}).touch()"
        parent = f"import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
        code = monitor([sys.executable, "-c", parent], cwd=self.root, env=self.env,
                       stdout_path=self.home / "stdout", stderr_path=self.home / "stderr",
                       stderr_mode="w", target="codex", progress_log_path=self.home / "progress",
                       on_summary=lambda _: None, deadline=time.monotonic() + 2)
        self.assertEqual(code, 124)
        time.sleep(4)
        self.assertFalse(marker.exists())

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_quota_failure_records_suggestion_without_cascade_by_default(self):
        run = self.run_cli("echo 'Error: HTTP 429 rate_limit_exceeded' >&2\nexit 1")
        self.assertEqual(run["exit_code"], 1)
        self.assertTrue(run.get("quota_exhausted"))
        self.assertEqual(run.get("suggested_target"), "agy")
        self.assertNotIn("cascaded_from", run)
        item = json.loads(self.feed.read_text())["items"][0]
        self.assertTrue(item.get("quota_exhausted"))
        self.assertEqual(item.get("suggested_target"), "agy")
        self.assertIn("额度不足", item["summary"])

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_ordinary_business_429_failure_does_not_trigger_quota_cascade(self):
        fake_codex = self.home / "dummy-codex"
        fake_agy = self.home / "dummy-agy"
        fake_codex.write_text("""#!/bin/sh
echo codex >> "$HOME/biz_calls"
echo 'AssertionError: expected 429 != 200 in rate_limit.py (diff @@ -429,7 +429,7)' >&2
exit 1
""")
        fake_agy.write_text("#!/bin/sh\necho agy >> \"$HOME/biz_calls\"\n")
        fake_codex.chmod(0o700)
        fake_agy.chmod(0o700)
        self.env.update(CODEX_BIN=str(fake_codex), AGY_BIN=str(fake_agy))
        proc = subprocess.run(
            [sys.executable, CLI, "--target", "codex", "--cascade-on-quota", "--follow"],
            cwd=self.root,
            env=self.env,
            timeout=18,
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 1)
        cmd = json.loads(proc.stdout.splitlines()[0])
        run = json.loads((Path(cmd["result"]).parent / "run.json").read_text())
        self.assertEqual((self.home / "biz_calls").read_text().splitlines(), ["codex"])
        self.assertFalse(run.get("quota_exhausted"))
        self.assertNotIn("cascaded_from", run)

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_cascade_on_quota_repacks_and_hands_off_once(self):
        tasks_cli = CLI.with_name("tasks.py")
        custom_handoff = self.root / "docs/custom-handoff.md"
        custom_handoff.parent.mkdir(parents=True, exist_ok=True)
        custom_handoff.write_text("# Custom Handoff Plan\nKeep custom handoff path across cascade.\n")

        fake_codex = self.home / "dummy-codex"
        fake_agy = self.home / "dummy-agy"
        fake_codex.write_text("""#!/bin/sh
echo codex >> "$HOME/cascade_calls"
echo partial_from_codex > source
echo 'insufficient_quota: HTTP 429' >&2
exit 1
""")
        fake_agy.write_text("""#!/bin/sh
echo agy >> "$HOME/cascade_calls"
echo "$*" > "$HOME/agy_last_args"
echo finished_by_agy >> source
if [ "$FAIL_AGY" = quota ]; then
  echo 'quota_exceeded' >&2
  exit 1
fi
if [ "$FAIL_AGY" = syntax ]; then
  echo 'SyntaxError: unexpected token' >&2
  exit 1
fi
echo '{"conversationId":"11111111-2222-3333-4444-555555555555","response":"FINAL_CASCADE_ANSWER"}'
""")
        fake_codex.chmod(0o700)
        fake_agy.chmod(0o700)
        self.env.update(CODEX_BIN=str(fake_codex), AGY_BIN=str(fake_agy))

        # Case 1: Codex hits 429 after partial edit -> cascades once to Antigravity -> full downstream chain works
        proc = subprocess.run(
            [sys.executable, CLI, str(custom_handoff), "--target", "codex", "--cascade-on-quota", "--follow"],
            cwd=self.root,
            env=self.env,
            timeout=18,
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("FINAL_CASCADE_ANSWER", proc.stdout)
        self.assertIn("docs/custom-handoff.md", (self.home / "agy_last_args").read_text())
        cmd = json.loads(proc.stdout.splitlines()[0])
        run = json.loads((Path(cmd["result"]).parent / "run.json").read_text())
        self.assertEqual((self.home / "cascade_calls").read_text().splitlines(), ["codex", "agy"])
        self.assertEqual(run["mode"], "quota_cascade")
        self.assertEqual(run["from_agent"], "codex")
        self.assertEqual(run["target"], "agy")
        self.assertEqual(run["cascaded_from"], "codex")
        self.assertEqual(run["cascaded_to"], "agy")
        self.assertEqual(run["session_id"], "11111111-2222-3333-4444-555555555555")
        self.assertFalse(run.get("quota_exhausted"))
        self.assertIn("partial_from_codex", (self.root / "source").read_text())
        self.assertIn("finished_by_agy", (self.root / "source").read_text())

        feed_item = json.loads(self.feed.read_text())["items"][0]
        self.assertEqual(feed_item["from_agent"], "codex")
        self.assertEqual(feed_item["target"], "agy")

        shown = subprocess.run(
            [sys.executable, tasks_cli, "replay", run["id"][:12]],
            cwd=self.root,
            env=self.env,
            timeout=10,
            text=True,
            capture_output=True,
            check=True,
        ).stdout
        self.assertIn("Codex → Antigravity", shown)
        self.assertIn("FINAL_CASCADE_ANSWER", shown)

        last_run_tx = subprocess.run(
            [sys.executable, CLI, "transcript", "--source", "last_run"],
            cwd=self.root,
            env=self.env,
            timeout=10,
            text=True,
            capture_output=True,
            check=True,
        ).stdout
        self.assertIn("FINAL_CASCADE_ANSWER", last_run_tx)

        # Case 2: Second leg fails with ordinary SyntaxError -> must NOT inherit first leg's 429 from stderr
        (self.home / "cascade_calls").write_text("")
        proc_syntax = subprocess.run(
            [sys.executable, CLI, "--target", "codex", "--cascade-on-quota", "--follow"],
            cwd=self.root,
            env=dict(self.env, FAIL_AGY="syntax"),
            timeout=18,
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc_syntax.returncode, 1)
        cmd_syn = json.loads(proc_syntax.stdout.splitlines()[0])
        run_syn = json.loads((Path(cmd_syn["result"]).parent / "run.json").read_text())
        self.assertEqual((self.home / "cascade_calls").read_text().splitlines(), ["codex", "agy"])
        self.assertFalse(run_syn.get("quota_exhausted"))
        self.assertNotIn("suggested_target", run_syn)

        # Case 3: Both Codex and Antigravity hit 429 -> cascades at most once, no infinite loop
        (self.home / "cascade_calls").write_text("")
        env_both = dict(self.env, FAIL_AGY="quota")
        proc2 = subprocess.run(
            [sys.executable, CLI, "--target", "codex", "--cascade-on-quota", "--follow"],
            cwd=self.root,
            env=env_both,
            timeout=18,
            text=True,
            capture_output=True,
        )
        self.assertEqual(proc2.returncode, 1, proc2.stdout + proc2.stderr)
        cmd2 = json.loads(proc2.stdout.splitlines()[0])
        run2 = json.loads((Path(cmd2["result"]).parent / "run.json").read_text())
        self.assertEqual((self.home / "cascade_calls").read_text().splitlines(), ["codex", "agy"])
        self.assertTrue(run2.get("quota_exhausted"))
        self.assertEqual(run2.get("suggested_target"), "codex")
