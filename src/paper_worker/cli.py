import json
from pathlib import Path

import typer
import yaml

from .config import DEFAULT_CONFIG, load_config
from .markdown import DraftError
from .obsidian import NoteConflict
from .pipeline import fetch_sources, run_pipeline
from .pipeline import lookup as lookup_paper
from .schemas import FetchResult

app = typer.Typer(no_args_is_help=True, help="Local arXiv analysis and archiving")


@app.callback()
def main():
    """Process papers locally."""


@app.command()
def run(
    arxiv_url_or_id: str,
    no_zotero: bool = typer.Option(False, "--no-zotero"),
    no_obsidian: bool = typer.Option(False, "--no-obsidian"),
    config: Path = DEFAULT_CONFIG,
):
    """Analyze one paper and export its results."""
    try:
        result = run_pipeline(
            arxiv_url_or_id,
            load_config(config),
            obsidian=not no_obsidian,
            zotero=not no_zotero,
            log=typer.echo,
        )
        if result.state == "needs_review":
            raise NoteConflict(result.match.detail)
    except Exception as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc


def _agent_command(value, config_path, json_output, *, ensure, zotero=True):
    def log(message):
        typer.echo(message, err=json_output)

    exit_code = 0
    config = None
    try:
        config = load_config(config_path)
        result = (
            run_pipeline(value, config, log=log, zotero=zotero)
            if ensure
            else lookup_paper(value, config)
        )
        report = result.report()
        if result.state == "needs_review":
            exit_code = 2
    except Exception as exc:
        conflict = isinstance(exc, NoteConflict)
        code = (
            "identity_conflict"
            if conflict
            else ("draft_invalid" if isinstance(exc, DraftError) else "execution_failed")
        )
        detail = str(exc)
        if config is not None:
            for secret in (config.github_token, config.zotero.api_key, config.supabase.key):
                if secret.get_secret_value():
                    detail = detail.replace(secret.get_secret_value(), "[REDACTED]")
        report = {
            "schema_version": 1,
            "status": "needs_review" if conflict else "failed",
            "arxiv_id": value,
            "note_version": None,
            "note_path": None,
            "analysis_status": None,
            "reviewed": None,
            "run_id": None,
            "analysis_path": None,
            "error_code": code,
            "detail": detail,
        }
        exit_code = 2 if conflict else 1
    if json_output:
        typer.echo(json.dumps(report, ensure_ascii=True))
    else:
        typer.echo(f"{report['status']}: {report['note_path'] or report['detail'] or value}")
    if exit_code:
        raise typer.Exit(exit_code)


@app.command()
def fetch(
    arxiv_url_or_id: str,
    json_output: bool = typer.Option(False, "--json"),
    config: Path = DEFAULT_CONFIG,
):
    """Fetch arXiv metadata, PDF and extracted text for a downstream reader."""
    try:
        result = fetch_sources(arxiv_url_or_id, load_config(config))
    except Exception as exc:
        # A YAML parser error can quote credentials from the original config line.
        detail = "Invalid configuration YAML" if isinstance(exc, yaml.YAMLError) else str(exc)
        result = FetchResult(arxiv_id=arxiv_url_or_id, error_code="execution_failed", detail=detail)
    if json_output:
        typer.echo(json.dumps(result.model_dump(mode="json"), ensure_ascii=True))
    else:
        typer.echo(f"{result.status}: {result.arxiv_id}")
        for path in (result.metadata_path, result.pdf_path, result.text_path):
            if path is not None:
                typer.echo(path)
        if result.detail:
            typer.echo(result.detail, err=True)
    if result.status == "failed":
        raise typer.Exit(1)


@app.command()
def lookup(
    arxiv_url_or_id: str,
    json_output: bool = typer.Option(False, "--json"),
    config: Path = DEFAULT_CONFIG,
):
    """Look up a note and check its source revision and writing contract."""
    _agent_command(arxiv_url_or_id, config, json_output, ensure=False)


@app.command()
def ensure(
    arxiv_url_or_id: str,
    json_output: bool = typer.Option(False, "--json"),
    no_zotero: bool = typer.Option(False, "--no-zotero"),
    config: Path = DEFAULT_CONFIG,
):
    """Reuse a valid analysis or generate one."""
    _agent_command(arxiv_url_or_id, config, json_output, ensure=True, zotero=not no_zotero)


@app.command()
def poll(limit: int = typer.Option(3, min=1), config: Path = DEFAULT_CONFIG):
    """Process a bounded batch of pending Supabase tasks."""
    from .supabase_queue import poll_queue

    try:
        result = poll_queue(load_config(config), limit, log=typer.echo)
    except Exception as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc
    if result.failed:
        raise typer.Exit(1)


@app.command("sync-zotero")
def sync_zotero_command(arxiv_url_or_id: str, config: Path = DEFAULT_CONFIG):
    """Register bibliography only: no Codex, GitHub, PDF download or note generation."""
    from .zotero_sync import sync_zotero

    try:
        sync_zotero(arxiv_url_or_id, load_config(config), log=typer.echo)
    except Exception as exc:
        typer.echo(f"Zotero error: {exc}", err=True)
        raise typer.Exit(1) from exc


@app.command()
def gui(config: Path = DEFAULT_CONFIG):
    """Open the desktop runner and settings."""
    from .gui import launch_gui

    try:
        launch_gui(config)
    except Exception as exc:
        typer.echo(f"GUI error: {exc}", err=True)
        raise typer.Exit(1) from exc


if __name__ == "__main__":
    app()
