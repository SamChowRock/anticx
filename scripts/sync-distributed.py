"""Generate self-contained copies used by the installable plugins and Windows bundle."""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = ("antigravity-plugin/anticx", "codex-plugin/plugins/anticx")
SOURCES = {
    "agentbridge-kit/current/task-view.html": "task-view.html",
    "agentbridge-kit/current/tasks.py": "tasks.py",
    "agentbridge-kit/current/gemini_web.mjs": "gemini_web.mjs",
    "agentbridge-kit/current/takeover.py": "takeover.py",
    "agentbridge-kit/current/check_quota_meter.py": "check_quota_meter.py",
    "quota-meter/windows/AgentBridge/Start-Antigravity.ps1": "Start-Antigravity.ps1",
}


def copies():
    yield ("quota-meter/macos/AgentBridge/bridge.mjs", "quota-meter/windows/AgentBridge/bridge.mjs")
    yield (
        "antigravity-plugin/anticx/skills/anticx/SKILL.md",
        "codex-plugin/plugins/anticx/skills/anticx/SKILL.md",
    )
    for source, name in SOURCES.items():
        for plugin in PLUGINS:
            yield source, f"{plugin}/skills/anticx/scripts/{name}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Report missing or stale distributed files.")
    check = parser.parse_args().check
    stale = []
    for source, destination in copies():
        expected = (ROOT / source).read_bytes()
        path = ROOT / destination
        if path.exists() and path.read_bytes() == expected:
            continue
        if check:
            stale.append(destination)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(expected)
    if stale:
        print("Run python3 scripts/sync-distributed.py to regenerate:", *stale, sep="\n", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
