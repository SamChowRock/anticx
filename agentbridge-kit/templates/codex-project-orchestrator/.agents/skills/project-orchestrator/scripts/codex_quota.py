"""Read the main Codex usage windows without starting a model turn."""

import argparse
import asyncio
from contextlib import suppress
import json
import time


async def read_limits():
    server = await asyncio.create_subprocess_exec(
        "codex", "app-server",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )

    async def send(message):
        server.stdin.write((json.dumps(message) + "\n").encode("utf-8"))
        await server.stdin.drain()

    async def result_for(request_id):
        while line := await server.stdout.readline():
            message = json.loads(line)
            if message.get("id") == request_id:
                if "error" in message:
                    raise ValueError("App Server rejected the usage query")
                return message["result"]
        raise ValueError("App Server closed before replying")

    try:
        await send({
            "id": 1,
            "method": "initialize",
            "params": {"clientInfo": {
                "name": "project_orchestrator",
                "title": "Project Orchestrator",
                "version": "1.1.0",
            }},
        })
        await result_for(1)
        await send({"method": "initialized"})
        await send({"id": 2, "method": "account/rateLimits/read"})
        return await result_for(2)
    finally:
        if server.returncode is None:
            with suppress(ProcessLookupError):
                server.kill()
        await server.wait()


def summarize(result, threshold, now):
    buckets = result.get("rateLimitsByLimitId") or {}
    main = buckets.get("codex") or result.get("rateLimits") or {}
    if main.get("limitId") not in (None, "codex"):
        return {"state": "unknown", "reason": "main_bucket_unavailable"}

    windows = []
    for key in ("primary", "secondary"):
        window = main.get(key) or {}
        used = window.get("usedPercent")
        duration = window.get("windowDurationMins")
        reset = window.get("resetsAt")
        if duration not in (300, 10080) or type(used) not in (int, float):
            continue
        if isinstance(reset, (int, float)) and reset <= now:
            continue
        windows.append({
            "durationMinutes": duration,
            "remainingPercent": max(0, min(100, 100 - used)),
            "resetsAt": reset,
        })

    if not windows:
        return {"state": "unknown", "reason": "no_current_5h_or_weekly_window"}

    remaining = min(window["remainingPercent"] for window in windows)
    if remaining == 0:
        state = "exhausted"
    elif remaining <= threshold:
        state = "low"
    else:
        state = "normal"
    return {"state": state, "threshold": threshold, "windows": windows}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--threshold", type=int, default=10)
    args = parser.parse_args()
    if not 1 <= args.threshold < 100:
        parser.error("--threshold must be from 1 to 99")
    try:
        result = await asyncio.wait_for(read_limits(), timeout=10)
        status = summarize(result, args.threshold, time.time())
    except (OSError, ValueError, KeyError, asyncio.TimeoutError):
        status = {"state": "unknown", "reason": "app_server_usage_unavailable"}
    print(json.dumps(status))


if __name__ == "__main__":
    asyncio.run(main())
