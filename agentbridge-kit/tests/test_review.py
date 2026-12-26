"""Offline checks for the CLI and both shipped MCP entry points."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "agentbridge-kit/current/takeover.py"
BRIDGES = [ROOT / f"quota-meter/{os_name}/AgentBridge/bridge.mjs" for os_name in ("macos", "windows")]


def call(name, request_id=1):
    return {"jsonrpc": "2.0", "id": request_id, "method": "tools/call",
            "params": {"name": name, "arguments": {}}}


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.repo = base / "project"
        self.repo.mkdir()
        self.toggle = base / "auto-orchestration"
        # A local stand-in for the optional external provider. Never spawn an agent.
        upstream = base / "upstream.mjs"
        upstream.write_text(r"""
import { createInterface } from 'node:readline';
export function serve({input, output}) {
  createInterface({input}).on('line', line => {
    const request = JSON.parse(line);
    function reply({id, method}) {
      const results = {
        initialize: {capabilities:{resources:{subscribe:true},tools:{}}},
        "resources/list": {resources:[{uri:"fixture://text",name:"fixture"}]},
        "tools/list": {tools:[{name:"check_quota"}]},
      };
      return {jsonrpc:"2.0", id, result:results[method] || {forwarded:true}};
    }
    const response = Array.isArray(request) ? request.map(reply) : reply(request);
    output.write(JSON.stringify(response) + "\n");
  });
}
""", encoding="utf8")
        self.env = dict(os.environ, ANTICX_PREFERENCES_DIR=str(base), AGENTBRIDGE_MCP_JS=str(upstream),
                        PYTHONIOENCODING="utf-8")

    def command(self, *args, data=None):
        return subprocess.run(args, cwd=self.repo, input=data, capture_output=True, check=True,
                              env=self.env, encoding="utf8", timeout=15).stdout

    def rpc(self, bridge, request):
        return json.loads(self.command("node", bridge, data=json.dumps(request) + "\n"))

    def test_disabled_bridge_blocks_upstream_including_batches(self):
        for bridge in BRIDGES:
            for toggle in (None, "off", "invalid"):
                if toggle is None:
                    self.toggle.unlink(missing_ok=True)
                else:
                    self.toggle.write_text(toggle)
                for request in (call("dispatch_agy"), [call("ask_codex"), call("check_quota", 2)]):
                    with self.subTest(bridge=bridge, toggle=toggle, request=request):
                        response = self.rpc(bridge, request)
                        replies = response if isinstance(response, list) else [response]
                        self.assertEqual([r["id"] for r in replies], [1, 2] if isinstance(request, list) else [1])
                        for r in replies:
                            self.assertTrue(r["result"].get("isError"), r)
                            self.assertNotIn("forwarded", r["result"])

    def test_managed_task_batches_and_missing_script_never_reach_upstream(self):
        self.toggle.write_text("on")
        self.env["ANTICX_TASKS_PY"] = str(self.repo / "missing.py")
        for bridge in BRIDGES:
            response = self.rpc(bridge, [call("anticx_ask"), call("check_quota", 2)])
            self.assertTrue(all("error" in result for result in response))
            self.assertTrue(self.rpc(bridge, call("anticx_followup"))["result"]["isError"])

    def test_enabled_quota_request_still_reaches_upstream(self):
        self.toggle.write_text("on")
        for bridge in BRIDGES:
            self.assertTrue(self.rpc(bridge, call("check_quota"))["result"]["forwarded"])

    def test_inline_view_preserves_upstream_resources(self):
        for bridge in BRIDGES:
            for ui in (False, True):
                extensions = {"io.modelcontextprotocol/ui": {}} if ui else {}
                with subprocess.Popen(["node", bridge], cwd=self.repo, env=self.env, stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, encoding="utf8") as process:
                    def request(method, **params):
                        req = dict(jsonrpc="2.0", id=1, method=method, params=params)
                        process.stdin.write(json.dumps(req)+"\n")
                        process.stdin.flush()
                        return json.loads(process.stdout.readline())["result"]
                    init = request("initialize", capabilities={"extensions": extensions})
                    self.assertTrue(init["capabilities"]["resources"]["subscribe"])
                    resources = request("resources/list")["resources"]
                    self.assertEqual(len(resources), 2 if ui else 1)
                    self.assertTrue(request("resources/read", uri=resources[0]["uri"])["forwarded"])
                    tools = {tool["name"]:tool for tool in request("tools/list")["tools"]}
                    self.assertIn("check_quota", tools)
                    self.assertEqual("_meta" in tools["anticx_tasks"], ui)
                    if ui:
                        content, = request("resources/read", uri=resources[1]["uri"])["contents"]
                        self.assertIn("ui/initialize", content["text"])

    def test_standalone_bridge_flushes_large_review_on_eof(self):
        self.toggle.write_text("on")
        self.command("git", "init", "-q")
        (self.repo / "large.txt").write_text("one line of changes\n" * 3800)
        self.command("git", "add", "large.txt")
        self.command("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-qm", "seed")
        (self.repo / "large.txt").write_text("replacement\n")
        standalone = self.repo.parent / "standalone.mjs"
        shutil.copyfile(BRIDGES[0], standalone)
        self.env.pop("AGENTBRIDGE_MCP_JS")
        request = call("prepare_review_pack")
        request["params"]["arguments"]["max_diff_chars"] = 80000
        response = self.rpc(standalone, request)
        self.assertIn("+replacement", response["result"]["content"][0]["text"])

    @unittest.skipUnless(os.name == "posix", "local executable fixture uses sh")
    def test_worker_receives_environment_without_saving_it(self):
        self.toggle.write_text("on")
        self.command("git", "init", "-q")
        base = self.repo.parent
        fake = base / "dummy"
        fake.write_text('#!/bin/sh\ntest "$LOCAL_MARKER" = "FixtureOnly123"\n')
        fake.chmod(0o700)
        self.env.update(CODEX_BIN=str(fake), HOME=str(base), ANTICX_STATE_DIR=str(base / "runs"),
                        ANTIGRAVITY_BRAIN_DIR=str(base / "brain"), CODEX_HOME=str(base / "codex"),
                        LOCAL_MARKER="FixtureOnly123")
        result = self.command(sys.executable, CLI, "--target", "codex", "--follow", "--no-resume")
        info = json.loads(result.splitlines()[0])
        spec = Path(info["result"]).parent / "worker_spec.json"
        self.assertFalse("FixtureOnly123" in spec.read_text(encoding="utf8"), "worker persisted a private variable")

    def test_review_does_not_copy_untracked_content_or_checkpoint_secrets(self):
        self.toggle.write_text("on")
        self.command("git", "init", "-q")
        tracked = self.repo / "sample.txt"
        tracked.write_text("old\n")
        self.command("git", "add", "sample.txt")
        self.command("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-qm", "seed")
        tracked.write_text("reviewable change\n")
        (self.repo / "draft.txt").write_text("UNTRACKED_PRIVATE_NOTE")
        self.command(sys.executable, CLI, "checkpoint", "update", "--status", "TOKEN=CheckpointMarker123")
        for source in [CLI, *BRIDGES]:
            with self.subTest(source=source):
                if source == CLI:
                    pack = self.command(sys.executable, CLI, "review-pack")
                else:
                    pack = self.rpc(source, call("prepare_review_pack"))["result"]["content"][0]["text"]
                self.assertEqual(pack.strip(), (self.repo / ".anticx/review-pack.md").read_text(encoding="utf8").strip())
                self.assertIn("+reviewable change", pack)
                self.assertNotIn("UNTRACKED_PRIVATE_NOTE", pack)
                self.assertNotIn("CheckpointMarker123", pack)

    def test_redacts_json_secrets_hyphenated_headers_and_oauth_tokens(self):
        self.toggle.write_text("on")
        self.command("git", "init", "-q")
        tracked = self.repo / "config.json"
        tracked.write_text("{}\n")
        self.command("git", "add", "config.json")
        self.command("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-qm", "seed")
        tracked.write_text(
            '{"api_key": "JsonApiSecret9999", "password": "JsonPassword8888", '
            '"access_token": "ya29.a0AfH6SMBx0123456789ABCDEF"}\n'
            'X-API-Key: HeaderSecret7777\n'
        )
        for source in [CLI, *BRIDGES]:
            with self.subTest(source=source):
                if source == CLI:
                    pack = self.command(sys.executable, CLI, "review-pack")
                else:
                    pack = self.rpc(source, call("prepare_review_pack"))["result"]["content"][0]["text"]
                for secret in ("JsonApiSecret9999", "JsonPassword8888", "a0AfH6SMBx0123456789ABCDEF", "HeaderSecret7777"):
                    self.assertNotIn(secret, pack)
                self.assertIn("REDACTED", pack)

    @unittest.skipUnless(os.name == "posix", "SIGTERM check uses posix signal")
    def test_merged_bridge_exits_on_sigterm(self):
        self.toggle.write_text("on")
        for bridge in BRIDGES:
            with self.subTest(bridge=bridge):
                proc = subprocess.Popen(["node", bridge], cwd=self.repo, env=self.env,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                try:
                    proc.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode() + b"\n")
                    proc.stdin.flush()
                    proc.stdout.readline()
                    proc.terminate()
                    proc.wait(timeout=5)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait(timeout=5)
                    proc.stdin.close()
                    proc.stdout.close()
                    proc.stderr.close()
