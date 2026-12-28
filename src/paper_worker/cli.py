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

app = typer.Typer(no_args_is_help=True, help="Archive arXiv papers and local PDFs")


@app.callback()
def main():
    """Process papers locally."""


def _settings(config: Path, collection: str = ""):
    settings = load_config(config)
    if collection:
        settings.zotero.collection_key = collection.strip()
    return settings


@app.command()
def collections(config: Path = DEFAULT_CONFIG):
    """List Zotero collection keys and their full paths."""
    from .zotero_api import list_collections

    try:
        for name, key in list_collections(load_config(config).zotero).items():
            typer.echo(f"{key}  {name}")
    except Exception as exc:
        typer.echo(f"Zotero error: {exc}", err=True)
        raise typer.Exit(1) from exc


@app.command()
def run(
    source: str,
    no_zotero: bool = typer.Option(False, "--no-zotero"),
    collection: str = typer.Option("", "--collection", help="Zotero target collection key."),
    no_obsidian: bool = typer.Option(False, "--no-obsidian"),
    config: Path = DEFAULT_CONFIG,
):
    """Analyze an arXiv ID, URL or local PDF and export the results."""
    try:
        result = run_pipeline(
            source,
            _settings(config, collection),
            obsidian=not no_obsidian,
            sync_reused=True,
            zotero=not no_zotero,
            log=typer.echo,
        )
        if result.state == "needs_review":
            raise NoteConflict(result.match.detail)
    except Exception as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(1) from exc


def _agent_command(value, config_path, json_output, *, ensure, zotero=True, collection=""):
    def log(message):
        typer.echo(message, err=json_output)

    exit_code = 0
    config = None
    try:
        config = _settings(config_path, collection)
        result = (
            run_pipeline(value, config, log=log, zotero=zotero)
            if ensure
            else lookup_paper(value, config)
        )
        report = result.report()
        if result.state == "needs_review":
            exit_code = 2
        elif result.state == "partial":
            # The bibliography is available, but ensure did not produce an analysis.
            exit_code = 1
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
    source: str,
    json_output: bool = typer.Option(False, "--json"),
    config: Path = DEFAULT_CONFIG,
):
    """Read an arXiv ID, URL or local PDF and return metadata, PDF and extracted text for a downstream reader."""
    try:
        result = fetch_sources(source, load_config(config))
    except Exception as exc:
        # A YAML parser error can quote credentials from the original config line.
        detail = "Invalid configuration YAML" if isinstance(exc, yaml.YAMLError) else str(exc)
        result = FetchResult(arxiv_id=source, error_code="execution_failed", detail=detail)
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
    source: str,
    json_output: bool = typer.Option(False, "--json"),
    config: Path = DEFAULT_CONFIG,
):
    """Look up a note and check its source revision and writing contract."""
    _agent_command(source, config, json_output, ensure=False)


@app.command()
def ensure(
    source: str,
    json_output: bool = typer.Option(False, "--json"),
    no_zotero: bool = typer.Option(False, "--no-zotero"),
    collection: str = typer.Option("", "--collection", help="Zotero target collection key."),
    config: Path = DEFAULT_CONFIG,
):
    """Reuse a valid analysis or generate one."""
    _agent_command(
        source, config, json_output, ensure=True, zotero=not no_zotero, collection=collection
    )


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
def sync_zotero_command(source: str, config: Path = DEFAULT_CONFIG, collection: str = ""):
    """Sync bibliography, collection and PDF without running Codex or editing notes."""
    from .zotero_sync import sync_zotero

    try:
        sync_zotero(source, _settings(config, collection), log=typer.echo)
    except Exception as exc:
        typer.echo(f"Zotero error: {exc}", err=True)
        raise typer.Exit(1) from exc


@app.command()
def gui(source: str = typer.Argument(""), config: Path = DEFAULT_CONFIG):
    """Open the desktop runner and settings."""
    from .gui import launch_gui

    try:
        launch_gui(config, source)
    except Exception as exc:
        typer.echo(f"GUI error: {exc}", err=True)
        raise typer.Exit(1) from exc


if __name__ == "__main__":
    app()
