import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from paper_worker.cli import app
from paper_worker.config import Config, save_config
from paper_worker.markdown import DraftError
from paper_worker.obsidian import export_note
from paper_worker.pipeline import run_pipeline
from paper_worker.vault import Vault


def config_file(tmp_path, vault):
    path = tmp_path / "worker" / "config.yaml"
    save_config(Config(obsidian_vault_dir=vault, cache_dir=path.parent / "runs"), path)
    return path


def test_external_caller_reuses_unreviewed_and_reviewed(tmp_path, paper, analysis, markdown):
    vault = tmp_path / "vault"
    vault.mkdir()
    config = config_file(tmp_path, vault)
    path = export_note(paper, analysis, Vault(vault), markdown, markdown.parent)
    # Launch from within the vault, as a downstream agent might.
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    args = [
        sys.executable,
        "-m",
        "paper_worker.cli",
        "ensure",
        paper.arxiv_id,
        "--json",
        "--config",
        str(config),
    ]
    for reviewed in [False, True]:
        if reviewed:
            path.write_bytes(
                path.read_bytes().replace(
                    b"analysis_status: incomplete", b"analysis_status: complete"
                )
            )
        result = subprocess.run(
            args, cwd=vault, env=env, capture_output=True, encoding="utf-8", timeout=30
        )
        assert result.returncode == 0, result.stderr
        data = json.loads(result.stdout)
        assert data["status"] == "reused" and data["reviewed"] is reviewed
        assert data["schema_version"] == 1 and data["arxiv_id"] == paper.arxiv_id
        assert data["run_id"] is None and data["note_path"] == str(path)
        assert "Reused" in result.stderr
        assert not (config.parent / "runs").exists()


def test_lookup_missing_and_identity_conflict(tmp_path, paper):
    vault = tmp_path / "vault"
    vault.mkdir()
    config = config_file(tmp_path, vault)
    args = ["lookup", paper.arxiv_id, "--json", "--config", str(config)]
    with (
        patch("paper_worker.pipeline.fetch_metadata", return_value=paper),
        patch("paper_worker.pipeline.download_pdf") as pdf,
    ):
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 0 and json.loads(result.stdout)["status"] == "missing"
        for name in ("a.md", "b.md"):
            (vault / name).write_text("---\narxiv_id: '1706.03762'\n---\n", encoding="utf-8")
        result = CliRunner().invoke(app, args)
        assert (
            result.exit_code == 2 and json.loads(result.stdout)["error_code"] == "identity_conflict"
        )
        pdf.assert_not_called()
    assert not (config.parent / "runs").exists()


def test_ensure_failed_repair_report(tmp_path):
    config = config_file(tmp_path, tmp_path / "vault")

    def fail(*args, **kwargs):
        kwargs["log"]("Repairing draft")
        raise DraftError("Missing mathematical notation")

    with patch("paper_worker.cli.run_pipeline", side_effect=fail):
        result = CliRunner().invoke(
            app, ["ensure", "1706.03762v1", "--json", "--config", str(config)]
        )
    assert result.exit_code == 1 and json.loads(result.stdout)["error_code"] == "draft_invalid"
    assert "Repairing draft" in result.stderr


def test_runtime_paths_rejected_before_work(tmp_path, athena_vault):
    bad = Config(obsidian_vault_dir=athena_vault, cache_dir=athena_vault / "nested/runs")
    with patch("paper_worker.pipeline.fetch_metadata") as fetch:
        with pytest.raises(ValueError, match="outside the vault"):
            run_pipeline("1706.03762", bad, obsidian=False, zotero=False)
        fetch.assert_not_called()
    with pytest.raises(ValueError, match="outside the vault"):
        save_config(Config(obsidian_vault_dir=athena_vault), athena_vault / "local.yaml")
    assert not (athena_vault / "nested").exists()
    assert not (athena_vault / "local.yaml").exists()


def test_atomic_writes_confined_to_run_cache(tmp_path, paper, analysis, markdown):
    root = tmp_path / "bare"
    root.mkdir()
    vault = Vault(root)
    allowed = root / "papers/Attention_ Is All You Need.md"
    observed = []
    active = True

    def audit(event, args):
        if not active:
            return
        if event == "open":
            name, _, flags = args
            if not isinstance(name, (str, bytes)) or not flags & (
                os.O_WRONLY | os.O_RDWR | os.O_CREAT
            ):
                return
            paths = [name]
        elif event in ("os.rename", "os.link"):
            paths = args[:2]
        else:
            return
        for name in paths:
            path = Path(os.fsdecode(name)).resolve()
            if path.is_relative_to(root):
                observed.append(path)

    sys.addaudithook(audit)
    try:
        for _ in range(2):
            assert export_note(paper, analysis, vault, markdown, markdown.parent) == allowed
    finally:
        active = False
    assert set(observed) == {allowed}


def test_symlink_escape_and_unsafe_codex_flags(tmp_path):
    from paper_worker.codex_runner import authoring_args

    for flags in [
        "--add-dir ..",
        "--sandbox danger-full-access",
        "-c sandbox_workspace_write.writable_roots=[]",
        "--dangerously-bypass-approvals-and-sandbox",
    ]:
        with pytest.raises(ValueError):
            authoring_args("codex exec " + flags)
    vault = tmp_path / "vault"
    vault.mkdir()
    external = tmp_path / "external"
    external.mkdir()
    try:
        (vault / "out").symlink_to(external, target_is_directory=True)
    except OSError:
        if sys.platform != "win32":
            raise
        # Directory junctions work on Windows without Developer Mode.
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(vault / "out"), str(external)],
            check=True,
            capture_output=True,
        )
    (vault / ".paper-worker.toml").write_text('papers = "out/papers"', encoding="utf-8")
    with pytest.raises(ValueError, match="outside the vault"):
        Vault(vault)
