"""Read the signed-in Codex account's weekly window without starting a turn."""

import json
import subprocess
import sys
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .codex_runner import command_args


@dataclass(frozen=True)
class WeeklyQuota:
    used: int
    reset: datetime | None


def weekly_window(result: dict) -> WeeklyQuota | None:
    bucket = (
        (result.get("rateLimitsByLimitId") or {}).get("codex") or result.get("rateLimits") or {}
    )
    if bucket.get("limitId") not in (None, "codex"):
        return None
    for name in ("primary", "secondary"):
        window = bucket.get(name) or {}
        percent = window.get("usedPercent")
        if (
            window.get("windowDurationMins") == 7 * 24 * 60
            and isinstance(percent, (int, float))
            and 0 <= percent <= 100
        ):
            stamp = window.get("resetsAt")
            return WeeklyQuota(round(percent), datetime.fromtimestamp(stamp) if stamp else None)
    return None


def read_weekly_quota(command: str) -> WeeklyQuota | None:
    args = command_args(command)
    if Path(args[0]).stem.lower() != "codex" or "--oss" in args:
        return None
    with subprocess.Popen(
        [args[0], "app-server", "--listen", "stdio://"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
    ) as proc:
        timer = threading.Timer(12, proc.kill)
        timer.start()
        try:
            for request in [
                {
                    "id": 1,
                    "method": "initialize",
                    "params": {"clientInfo": {"name": "paper_worker", "version": "0.2"}},
                },
                {"method": "initialized"},
                {"id": 2, "method": "account/rateLimits/read"},
            ]:
                proc.stdin.write(json.dumps(request) + "\n")
                proc.stdin.flush()
                if "id" not in request:
                    continue
                for line in proc.stdout:
                    reply = json.loads(line)
                    if reply.get("id") == request["id"]:
                        if "error" in reply:
                            return None
                        break
                else:
                    return None
            return weekly_window(reply["result"])
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
            timer.cancel()
