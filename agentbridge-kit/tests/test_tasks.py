"""Task lifecycle against temporary repositories and local fixture executables."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

KIT = Path(__file__).resolve().parents[1] / "current"
TASK = KIT / "tasks.py"
TAKEOVER = KIT / "takeover.py"


class TaskTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "demo"
        self.root.mkdir()
        self.state = self.home / "runs"
        self.toggle = self.home / "auto-orchestration"
        self.toggle.write_text("on")
        self.fake = self.home / "stub"
        self.env = dict(os.environ, HOME=str(self.home), CODEX_BIN=str(self.fake), AGY_BIN=str(self.fake),
                        ANTICX_PREFERENCES_DIR=str(self.home), ANTICX_STATE_DIR=str(self.state),
                        ANTIGRAVITY_BRAIN_DIR=str(self.home / "brain"), CODEX_HOME=str(self.home / "codex"),
                        PYTHONIOENCODING="utf-8")
        self.command("git", "init", "-q")
        (self.root / "private").write_text("do not include")
        self.state.mkdir()

    def command(self, *cmd, check=True, data=None):
        return subprocess.run(cmd, cwd=self.root, env=self.env, capture_output=True, check=check,
                              encoding="utf8", input=data, timeout=18)

    def task(self, *args, **kwargs):
        return self.command(sys.executable, TASK, *args, **kwargs)

    def record(self, *args, **kwargs):
        return json.loads(self.task(*args, "--json", **kwargs).stdout)

    def fake_cli(self, body):
        self.fake.write_text("#!/bin/sh\nset -eu\n" + body + "\n")
        self.fake.chmod(0o700)

    def seed(self, uid, **extra):
        folder = self.state / uid
        folder.mkdir()
        info = dict(id=uid, worktree=str(self.root), target="codex", from_agent="agy",
                    completed_at="2026-06-12T12:00:03Z", exit_code=0)
        info.update(extra)
        (folder / "run.json").write_text(json.dumps(info))
        return folder

    def test_gate_and_scope(self):
        a = self.seed("a"*32)
        self.seed("b"*32, worktree=str(self.home))
        (a / "progress.log").write_text("[12:00:02] [Run] TOKEN=SecretValue12345\n")
        self.assertEqual([row["id"] for row in self.record("list")], [a.name])
        self.assertIn("REDACTED", self.task("replay", "aaaaaaaa").stdout)
        for value in ("bbbbbbbb", "../runs/"+a.name, "a"):
            self.assertNotEqual(self.task("status", value, check=False).returncode, 0)
        self.seed("a"*31+"b")
        self.assertNotEqual(self.task("cancel", "aaaaaaaa", check=False).returncode, 0)
        self.assertFalse((a / "cancel.request").exists())
        self.toggle.write_text("off")
        for args in [("list",), ("ask","codex","hello"), ("followup", a.name, "why"), ("replay",a.name)]:
            self.assertIn("自动编排", self.task(*args, check=False).stderr)
        self.assertEqual(len(list(self.state.iterdir())), 3)

    def test_history_and_no_external_log_file(self):
        d = self.seed("c"*32, progress_log=str(self.home/"secret"), last_message=str(self.home/"secret"))
        (self.home/"secret").write_text("must not appear")
        (d/"progress.log").write_text("first\nsecond\n")
        self.assertNotIn("must not appear", self.task("replay", d.name).stdout)
        self.assertEqual(self.record("replay", d.name)["events"], ["first","second"])
        self.assertNotEqual(self.task("cancel",d.name,check=False).returncode,0)
        self.assertFalse((d / "cancel.request").exists())

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_readonly_and_followup(self):
        self.fake_cli("""
test ! -e private
case " $* " in *" --sandbox read-only "*) ;; *) exit 22 ;; esac
echo "$*" >> "$HOME/calls"
echo '{"type":"item.completed","item":{"type":"agent_message","text":"Review finished TOKEN=Private00001"}}'
""")
        first = self.record("ask", "codex", "-", "--follow", data="check lock TOKEN=Private12345")
        self.assertEqual(first["state"],"completed")
        self.assertIn("Review finished", first["answer"])
        second = self.record("followup", first["id"][:8], "why?", "--follow")
        self.assertEqual(second["parent_id"],first["id"])
        self.assertEqual(second["target"],"codex")
        self.assertEqual(self.record("replay", second["id"])["previous"][0]["id"], first["id"])
        for path in (self.state / first["id"]).iterdir():
            self.assertNotIn("Private", path.read_text(encoding="utf8"))
        calls = (self.home/"calls").read_text()
        self.assertEqual(calls.count("Review finished"),1)
        self.assertNotIn("Private", calls)
        self.assertNotIn("do not include",calls)
        self.assertNotIn("Private", self.task("replay",second["id"]).stdout)
        self.assertFalse((self.root/".anticx").exists())
        self.assertEqual(len(self.record("list")),2)

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_gemini(self):
        (self.home/"gemini-model").write_text("gemini-test")
        self.fake_cli("""
if [ "$1" = models ]; then echo gemini-test; exit 0; fi
case " $* " in *" --mode plan "*" --model gemini-test "*) ;; *) exit 23 ;; esac
echo '{"event":"step_update","step_update":{"step_type":"review","state":"RUNNING"}}'
echo '{"event":"result","result":{"response":"test response"}}'
""")
        row = self.record("ask","gemini","check","--follow")
        self.assertEqual(row["model"], "gemini-test")
        self.assertEqual(row["answer"],"test response")
        log = self.task("replay",row["id"]).stdout
        self.assertIn("Gemini",log)
        self.assertIn("review",log)

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_cancel_both_kinds(self):
        self.fake_cli("""
echo '{"type":"item.completed","item":{"type":"agent_message","text":"working"}}'
touch "$HOME/ready"
sleep 12
touch "$HOME/orphan"
""")
        for kind in ("review","takeover"):
            if kind == "review":
                uid = self.record("ask","codex","check")["id"]
            else:
                uid = json.loads(self.command(sys.executable,TAKEOVER,"--target","codex","--no-resume").stdout)["id"]
            for _ in range(80):
                if (self.home/"ready").is_file():
                    break
                time.sleep(.05)
            (self.home/"ready").unlink()
            self.assertEqual(self.record("status",uid)["state"], "running")
            self.assertEqual(self.record("cancel",uid)["state"],"cancelled")
            self.assertEqual(self.record("status",uid)["exit_code"],130)
            self.assertIn("working",self.task("replay",uid).stdout)
            self.assertFalse((self.home/"orphan").exists())
        self.assertEqual(json.loads((self.home/"active-takeovers.json").read_text())["items"][0]["state"],"cancelled")
        self.assertEqual(self.record("list")[0]["kind"],"takeover")

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_failure_timeout_and_empty_result(self):
        for body, state in [("echo 'TOKEN=SecretValue12345' >&2; exit 3","failed"),("sleep 8","timed_out"),("exit 0","failed")]:
            self.fake_cli(body)
            proc = self.task("ask","codex","review","--follow","--timeout","1","--json",check=False)
            self.assertNotEqual(proc.returncode,0)
            self.assertEqual(json.loads(proc.stdout)["state"],state)
            self.assertNotIn("SecretValue12345",proc.stdout)

    def rpc(self, name=None, platform="macos", **args):
        bridge = KIT.parents[1] / "quota-meter" / platform / "AgentBridge/bridge.mjs"
        self.env["ANTICX_PYTHON"] = sys.executable
        req = {"jsonrpc":"2.0", "id":1, "method":"tools/list" if not name else "tools/call"}
        if name:
            req["params"] = {"name":name, "arguments":args}
        raw = self.command("node",bridge,data=json.dumps(req)+"\n")
        return json.loads(raw.stdout)["result"]

    def test_bridge_scope_gate_and_query(self):
        self.seed("e"*32)
        for platform in ("macos","windows"):
            tools = self.rpc(platform=platform)["tools"]
            self.assertLessEqual({"anticx_tasks","anticx_ask","anticx_followup","anticx_cancel"},
                                 {tool["name"] for tool in tools})
            row = self.rpc("anticx_tasks",platform,action="status",id="eeeeeeee")
            self.assertEqual(json.loads(row["content"][0]["text"])["state"],"completed")
            self.assertTrue(self.rpc("anticx_tasks",platform,action="cancel",id="eeeeeeee")["isError"])
        self.toggle.write_text("off")
        self.assertTrue(self.rpc("anticx_tasks",action="list")["isError"])

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_bridge_managed_review_and_cancel_followup(self):
        self.fake_cli("""
case " $* " in *"why?"*) sleep 10 ;; esac
echo '{"type":"item.completed","item":{"type":"agent_message","text":"检查完成"}}'
""")
        def invoke(name, **args):
            result = self.rpc(name,**args)
            self.assertNotIn("isError",result)
            return json.loads(result["content"][0]["text"])
        row = invoke("anticx_ask",host="agy",target="codex",question="检查样例")
        self.assertIn("检查完成", invoke("anticx_tasks",action="watch",id=row["id"])["answer"])
        again = invoke("anticx_followup",id=row["id"],question="why?")
        self.assertEqual(again["parent_id"],row["id"])
        self.assertEqual(invoke("anticx_cancel",id=again["id"])["state"],"cancelled")
        self.assertIn("检查完成",str(invoke("anticx_tasks",action="replay",id=row["id"])))

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_bounded_watch_and_takeover_followup_is_readonly(self):
        self.fake_cli("""
case " $* " in
*" --approve-for-me "*) sleep 2 ;;
*" --sandbox read-only "*) test ! -f private ;;
*) exit 22 ;;
esac
echo '{"type":"item.completed","item":{"type":"agent_message","text":"all good"}}'
""")
        uid = json.loads(self.command(sys.executable,TAKEOVER,"--target","codex","--no-resume").stdout)["id"]
        self.assertEqual(self.record("watch",uid,"--seconds","1")["state"],"running")
        self.assertEqual(self.record("watch",uid)["answer"],"all good")
        self.assertEqual(self.record("followup",uid,"what changed?","--follow")["kind"],"review")

    def test_no_cross_project_parent_or_symlink_replay(self):
        first = self.seed("d"*32, worktree=str(self.home), answer="other project")
        later = self.seed("f"*32, parent_id=first.name)
        if os.name == "posix":
            (first / "private.log").write_text("other project")
            (later / "progress.log").symlink_to(first / "private.log")
        replay = self.record("replay",later.name)
        self.assertEqual(replay["previous"],[])
        self.assertNotIn("other project",str(replay))

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_concurrent_reviews_cancel_one_only(self):
        self.fake_cli("""
case "$*" in
*slow*) sleep 12 ;;
*) sleep 2 ;;
esac
echo '{"type":"item.completed","item":{"type":"agent_message","text":"separate answer"}}'
""")
        slow = self.record("ask","codex","slow")
        fast = self.record("ask","codex","fast")
        self.assertEqual(len(self.record("list")),2)
        self.assertEqual(self.record("cancel",slow["id"])["state"],"cancelled")
        self.assertEqual(self.record("watch",fast["id"])["answer"],"separate answer")
        self.assertNotEqual(self.task("followup",slow["id"],"retry?",check=False).returncode,0)
        self.assertEqual(len(self.record("list")),2)
