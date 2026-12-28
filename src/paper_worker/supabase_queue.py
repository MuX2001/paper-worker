import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from .arxiv_client import normalize_arxiv_id
from .config import Config
from .pipeline import run_pipeline


@dataclass
class PollResult:
    done: int = 0
    failed: int = 0
    skipped: int = 0


def poll_queue(
    config: Config,
    limit: int = 3,
    *,
    log=print,
    client=None,
    runner=run_pipeline,
    obsidian=True,
    zotero=True,
) -> PollResult:
    if not config.supabase.enabled:
        raise ValueError("Supabase URL and key are not configured")
    if limit < 1:
        raise ValueError("limit must be positive")
    if client is None:
        try:
            from supabase import create_client
        except ImportError as exc:
            raise RuntimeError(
                'Install queue support with pip install "paper-worker[queue]"'
            ) from exc
        client = create_client(config.supabase.url, config.supabase.key.get_secret_value())
    tasks = (
        client.table("paper_tasks")
        .select("*")
        .eq("status", "pending")
        .order("created_at")
        .limit(limit)
        .execute()
        .data
    )
    summary = PollResult()
    for task in tasks:
        claim = str(uuid.uuid4())
        claimed = (
            client.table("paper_tasks")
            .update(
                {
                    "status": "processing",
                    "worker_token": claim,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                    "error_msg": None,
                }
            )
            .eq("id", task["id"])
            .eq("status", "pending")
            .execute()
            .data
        )
        if not claimed:
            summary.skipped += 1
            continue
        log(f"Queue task: {task['id']}")
        try:
            # Remote queue entries may identify an arXiv PDF, never a local file.
            value = task["arxiv_input"]
            if str(value).strip().strip('"').lower().endswith(".pdf"):
                value = normalize_arxiv_id(value)
            result = runner(value, config, obsidian=obsidian, zotero=zotero, log=log)
            if getattr(result, "state", None) == "needs_review":
                raise ValueError(result.match.detail)
            if getattr(result, "state", None) == "partial":
                # A bibliography alone cannot satisfy a queued analysis request.
                raise ValueError(result.report()["detail"])
            index = result.analysis
            update = {
                "status": "done",
                "code_status": index.code_status if index else None,
                "hype_flag": index.hype_flag if index else None,
                "result_json": index.model_dump(mode="json") if index else result.report(),
                "error_msg": None,
            }
        except Exception as exc:
            message = str(exc)
            for secret in (
                config.github_token.get_secret_value(),
                config.zotero.api_key.get_secret_value(),
                config.supabase.key.get_secret_value(),
            ):
                if secret:
                    message = message.replace(secret, "[REDACTED]")
            update = {"status": "failed", "error_msg": message[:2000]}
            log(f"Task failed: {message[:2000]}")
        update["finished_at"] = datetime.now(timezone.utc).isoformat()
        updated = (
            client.table("paper_tasks")
            .update(update)
            .eq("id", task["id"])
            .eq("worker_token", claim)
            .eq("status", "processing")
            .execute()
            .data
        )
        if not updated:
            raise RuntimeError(f"Lost queue claim while finalizing task {task['id']}")
        if update["status"] == "done":
            summary.done += 1
        else:
            summary.failed += 1
    log(f"Queue finished: done={summary.done}, failed={summary.failed}, skipped={summary.skipped}")
    return summary
