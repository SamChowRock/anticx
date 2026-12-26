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
    def test_gemini_ansi_spaced_models_and_clean_unavailable_error(self):
        (self.home / "gemini-model").write_text("gemini-test")
        self.fake_cli(r"""
if [ "$1" = models ]; then
  printf '\033[32mgemini-test\033[0m   Gemini Test Model\n'
  exit 0
fi
echo '{"event":"result","result":{"response":"ansi ok"}}'
""")
        row = self.record("ask", "gemini", "check", "--follow")
        self.assertEqual(row["answer"], "ansi ok")
        bad = self.task("ask", "gemini", "check", "--model", "gemini-missing", check=False)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("AntiCX:", bad.stderr)
        self.assertNotIn("usage:", bad.stderr)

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

    def test_live_bounded_and_redacted(self):
        folder = self.seed("b"*32, completed_at=None, pid=os.getpid(), question="Q"*1000)
        log = folder/"progress.log"
        log.write_bytes(("TOKEN=" + "A"*38000 + "\n" + "step\n"*120 +
                         "[12:30:01] [Run] TOKEN=private12345\npartial").encode())
        row = self.record("live", folder.name[:8])
        self.assertEqual(row["state"], "running")
        self.assertNotIn("question", row)
        self.assertNotIn("private12345", str(row))
        self.assertEqual(len(row["events"]), 100)
        self.assertIn("REDACTED", row["events"][-1])
        self.assertNotIn("partial", str(row))
        log.write_bytes(("TOKEN=" + "A"*38000 + "\nnew\n").encode())
        self.assertEqual(self.record("live", folder.name)["events"], ["new"])
        self.seed("d"*32, worktree=str(self.home))
        self.assertNotEqual(self.task("live", "dddddddd", check=False).returncode, 0)
        self.toggle.write_text("off")
        self.assertNotEqual(self.task("live", folder.name, check=False).returncode, 0)

    @unittest.skipUnless(os.name == "posix", "fixture uses sh")
    def test_observer_attaches_without_redispatch(self):
        self.fake_cli("""
echo dispatch >> "$HOME/calls"
echo '{"type":"item.completed","item":{"type":"agent_message","text":"review started"}}'
while [ ! -f "$HOME/finish" ]; do sleep .1; done
echo '{"type":"item.completed","item":{"type":"agent_message","text":"review finished"}}'
""")
        task = self.record("ask", "codex", "sample", "--host", "agy", "--timeout", "12")
        uid = task["id"]
        record = self.state / uid / "task.json"
        lines = []
        cursor = []
        try:
            for _ in range(6):
                delta = self.record("observe", uid, "--seconds", "1", *cursor)
                self.assertEqual(delta["state"], "running")
                cursor = ["--cursor", delta["cursor"]]
                lines.extend(delta["events"])
                if "review started" in str(lines):
                    break
            self.assertIn("review started", str(lines))
            self.assertTrue(record.exists())
        finally:
            (self.home/"finish").touch()
        for _ in range(6):
            delta = self.record("observe", uid, "--seconds", "1", *cursor)
            cursor = ["--cursor", delta["cursor"]]
            lines.extend(delta["events"])
            if delta["state"] != "running":
                break
        self.assertEqual(delta["state"], "completed")
        self.assertEqual(str(lines).count("review started"), 1)
        self.assertEqual(str(lines).count("review finished"), 1)
        self.assertEqual((self.home/"calls").read_text().splitlines(), ["dispatch"])
        self.assertEqual([p.name for p in self.state.iterdir()], [uid])

    def test_observer_deltas_bound_to_task_and_worktree(self):
        a = self.seed("a"*32, completed_at=None, pid=os.getpid(), task="do not copy",
                      question="do not copy", answer="do not copy", error="do not copy")
        b = self.seed("b"*32)
        foreign = self.seed("f"*32, worktree=str(self.home))
        log = a/"progress.log"
        log.write_bytes("[11:00:00] [Run] 检查\r\n[11:00:01] TOKEN=Private".encode())
        first = self.record("observe", a.name[:8])
        self.assertEqual(first["observer_name"], "anticx_codex_aaaaaaaa")
        self.assertEqual(first["events"], ["[11:00:00] [Run] 检查"])
        self.assertNotIn("do not copy", str(first))
        self.assertNotIn(str(self.root), str(first))
        self.assertNotIn("Private", str(first))
        with log.open("ab") as f:
            f.write(b"123456\n[11:00:02] [Cmd exit=0] done\n")
        update = self.record("observe", a.name, "--cursor", first["cursor"])
        self.assertEqual(len(update["events"]), 2)
        self.assertIn("REDACTED", update["events"][0])
        self.assertNotIn("Private", str(update))
        self.assertEqual(self.record("observe", a.name, "--cursor", update["cursor"], "--seconds", "0")["events"], [])
        for uid, cursor in [(b.name, first["cursor"]), (a.name, "../secret"), (foreign.name, foreign.name+":0")]:
            self.assertNotEqual(self.task("observe", uid, "--cursor", cursor, check=False).returncode, 0)
        log.write_bytes(b"new\n")
        reset = self.record("observe", a.name, "--cursor", update["cursor"])
        self.assertTrue(reset["truncated"])
        self.assertEqual(reset["events"], ["new"])
        self.assertFalse((a/"cancel.request").exists())

    def test_observer_terminal_and_bounds(self):
        folder = self.seed("c"*32, cancelled=True, exit_code=130, answer="secret answer")
        log = folder/"progress.log"
        log.write_bytes(b"TOKEN=Private12345\nlast")
        row = self.record("observe", folder.name, "--cursor", folder.name+":6")
        self.assertTrue(row["truncated"])
        self.assertEqual(row["state"], "cancelled")
        self.assertEqual(row["events"], ["last"])
        self.assertNotIn("secret answer", str(row))
        log.write_bytes(b"line\n"*90 + b"last")
        final = self.record("observe", folder.name)
        self.assertTrue(final["truncated"])
        self.assertEqual(len(final["events"]), 60)
        self.assertEqual(final["events"][-1], "last")
        result = self.rpc("anticx_tasks", action="observe", id=folder.name, cursor=final["cursor"])
        self.assertEqual(json.loads(result["content"][0]["text"])["events"], [])
        self.assertTrue(self.rpc("anticx_tasks",action="observe",id=folder.name,cursor="--help")["isError"])
        self.assertTrue(self.rpc("anticx_tasks",action="observe",id=folder.name,cursor="d"*32+":0")["isError"])
        self.assertTrue(self.rpc("anticx_tasks",action="watch",id=folder.name,cursor=final["cursor"])["isError"])
        self.toggle.write_text("off")
        self.assertTrue(self.rpc("anticx_tasks", action="observe", id=folder.name)["isError"])

    def test_observer_stops_on_gate_change(self):
        folder = self.seed("e"*32, completed_at=None, pid=os.getpid())
        cursor = self.record("observe", folder.name)["cursor"]
        with subprocess.Popen([sys.executable, TASK, "observe", folder.name, "--cursor", cursor],
                              cwd=self.root, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              encoding="utf8") as proc:
            time.sleep(.5)
            self.assertIsNone(proc.poll())
            self.toggle.write_text("off")
            stdout, stderr = proc.communicate(timeout=6)
            self.assertNotEqual(proc.returncode, 0)
            self.assertFalse(stdout)
            self.assertIn("自动编排", stderr)
        self.assertFalse((folder/"cancel.request").exists())

    def test_watch_notifications(self):
        folder = self.seed("a"*32, completed_at=None, pid=os.getpid())
        (folder/"progress.log").write_text("older\n[12:00:01] [Run] TOKEN=Private00001\n")
        bridge = KIT.parents[1] / "quota-meter/macos/AgentBridge/bridge.mjs"
        req = {"jsonrpc":"2.0", "id":1, "method":"tools/call", "params":{
            "name":"anticx_tasks", "arguments":{"action":"watch","id":folder.name}, "_meta":{"progressToken":0}}}
        self.env["ANTICX_PYTHON"] = sys.executable
        with subprocess.Popen(["node", bridge], cwd=self.root, env=self.env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, encoding="utf8") as process:
            process.stdin.write(json.dumps(req)+"\n")
            process.stdin.flush()
            progress = json.loads(process.stdout.readline())
            with (folder/"progress.log").open("a") as log:
                log.write("[12:00:02] [Cmd exit=0] pytest\n")
            meta = folder/"run.json"
            tmp = folder/"updated.json"
            tmp.write_text(json.dumps(dict(json.loads(meta.read_text()), completed_at="2026-12-25T12:00:02Z")))
            tmp.replace(meta)
            raw, _ = process.communicate(timeout=18)
        update, result = map(json.loads, raw.splitlines())
        self.assertEqual(progress["method"], "notifications/progress")
        self.assertEqual(progress["params"]["progressToken"], 0)
        self.assertIn("REDACTED", progress["params"]["message"])
        self.assertEqual(update["params"]["progress"], 2)
        self.assertIn("pytest", update["params"]["message"])
        self.assertNotIn("Private00001", raw)
        self.assertEqual(result["id"], 1)
        self.assertNotIn("structuredContent", result["result"])

    def test_inline_view_refresh(self):
        folder = self.seed("31f5ea62"*4, completed_at=None, pid=os.getpid(), task="检查订单重试逻辑，补充回归测试")
        self.seed("b"*32, worktree=str(self.home))
        log = folder/"progress.log"
        log.write_text("[11:05:01] [Codex] 已定位订单超时后的重试分支\n", encoding="utf8")
        bridge = KIT.parents[1] / "quota-meter/macos/AgentBridge/bridge.mjs"
        self.env["ANTICX_PYTHON"] = sys.executable
        with subprocess.Popen(["node", bridge], cwd=self.root, env=self.env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, encoding="utf8") as process:
            def request(method, **params):
                req = {"jsonrpc":"2.0", "id":1, "method":method, "params":params}
                process.stdin.write(json.dumps(req)+"\n")
                process.stdin.flush()
                return json.loads(process.stdout.readline())["result"]

            def query(**args):
                return request("tools/call", name="anticx_tasks", arguments=args)

            mime = "text/html;profile=mcp-app"
            init = request("initialize", capabilities={"extensions":{"io.modelcontextprotocol/ui":{"mimeTypes":[mime]}}})
            self.assertIn("resources", init["capabilities"])
            tools = {t["name"]:t for t in request("tools/list")["tools"]}
            resource, = request("resources/list")["resources"]
            self.assertEqual(resource["mimeType"], mime)
            for name in ("anticx_tasks","anticx_ask","anticx_followup"):
                self.assertEqual(tools[name]["_meta"]["ui"]["resourceUri"], resource["uri"])
            self.assertTrue(tools["anticx_tasks"]["annotations"]["readOnlyHint"])
            content, = request("resources/read", uri=resource["uri"])["contents"]
            self.assertEqual(content["text"], (KIT/"task-view.html").read_text(encoding="utf8"))
            observer = query(action="observe", id=folder.name)
            self.assertIn("observation", observer["structuredContent"])
            self.assertNotIn("_meta", observer)
            self.assertNotIn("tasks", observer["structuredContent"])
            initial = query(action="list", worktree=str(self.root))
            row, = initial["structuredContent"]["tasks"]
            self.assertEqual(row["id"], folder.name)
            self.assertNotIn(str(self.root), str(initial))
            view = initial["_meta"]["anticx/view"]
            self.assertTrue(query(action="live", id="b"*32, view=view)["isError"])
            self.assertTrue(query(action="live", id=folder.name, view=view, worktree=str(self.root))["isError"])
            self.assertTrue(query(action="replay", id=folder.name, view=view)["isError"])
            first = query(action="live", id=folder.name, view=view)
            with log.open("a", encoding="utf8") as f:
                f.write("[11:05:07] [Files] tests/test_orders.py\n[11:05:08] [Run] pytest -q tests/test_orders.py\n")
            second = query(action="live", id=folder.name, view=view)
            self.assertEqual(len(first["structuredContent"]["tasks"][0]["events"]), 1)
            self.assertEqual(len(second["structuredContent"]["tasks"][0]["events"]), 3)
            meta = folder/"run.json"
            meta.write_text(json.dumps(dict(json.loads(meta.read_text()), completed_at="2026-12-25T11:05:10Z",
                                            answer="2 项回归测试已通过。")))
            last = query(action="live", id=folder.name, view=view)
            self.assertEqual(last["structuredContent"]["tasks"][0]["state"], "completed")
            self.toggle.write_text("off")
            self.assertTrue(query(action="live", id=folder.name, view=view)["isError"])
        if os.environ.get("ANTICX_TEST_BROWSER"):
            self.check_browser(content["text"], [initial, first, second, last, observer])

    def check_browser(self, app, results):
        """Optional offline integration test with an isolated Chromium profile."""
        host = Path(__file__).with_name("task-view-host.html").read_text(encoding="utf8")
        page = self.home/"host.html"
        data = json.dumps([app, results]).replace("<", "\\u003c")
        page.write_text(host.replace("/* fixtures */ null", data), encoding="utf8")
        chrome = [os.environ["ANTICX_TEST_BROWSER"], "--headless", "--no-first-run", "--disable-gpu",
                  "--use-mock-keychain", "--password-store=basic", "--disable-breakpad",
                  "--disable-background-networking", "--disable-extensions", "--disable-sync",
                  "--user-data-dir="+str(self.home/"profile")]
        output = self.command(*chrome, "--virtual-time-budget=17000", "--dump-dom", page.as_uri(), check=False)
        self.assertIn("<title>Passed</title>", output.stdout[:400], output.stdout[:400])
        if os.environ.get("ANTICX_TEST_SCREENSHOT"):
            self.command(*chrome, "--virtual-time-budget=2500", "--window-size=600,393",
                         "--force-device-scale-factor=2", "--screenshot="+os.environ["ANTICX_TEST_SCREENSHOT"], page.as_uri())
        self.assertEqual(output.returncode, 0, output.stderr[-560:])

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
