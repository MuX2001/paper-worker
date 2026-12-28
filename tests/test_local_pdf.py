import hashlib
import io
import json
import shutil
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from pypdf import PdfReader, PdfWriter
from typer.testing import CliRunner

from paper_worker import pipeline
from paper_worker.cli import app
from paper_worker.config import Config
from paper_worker.local_pdf import _doi
from paper_worker.obsidian import frontmatter
from paper_worker.quota import weekly_window
from paper_worker.zotero_sync import ZoteroRegistration


def journal_pdf(paper_pdf, title):
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(paper_pdf)))
    writer.add_metadata({"/DOI": "10.1234/journal.12", "/Title": title})
    stream = io.BytesIO()
    writer.write(stream)
    return stream.getvalue()


def test_local_journal_to_vault_exact_pdf_and_reuse(
    tmp_path, paper_pdf, analysis, markdown, athena_vault
):
    file = tmp_path / "甲 乙.pdf"
    original = journal_pdf(paper_pdf, "Manuscript")
    file.write_bytes(original)
    digest = hashlib.sha256(original).hexdigest()
    cfg = Config(
        cache_dir=tmp_path / "cache",
        obsidian_vault_dir=athena_vault,
        zotero={"collection_key": "NEWLIB01"},
    )

    def meta(req):
        assert str(req.url) == "https://api.crossref.org/works/10.1234/journal.12"
        return httpx.Response(
            200,
            json={
                "message": {
                    "DOI": "10.1234/journal.12",
                    "title": ["Journal paper"],
                    "author": [{"given": "Wei", "family": "Lin"}],
                    "published": {"date-parts": [[2025, 2, 3]]},
                    "container-title": ["Journal of Robotics"],
                }
            },
        )

    def codex(config, workspace, pdf, *args, **kw):
        assert pdf != file and pdf.read_bytes() == original
        (workspace / "analysis.md").write_bytes(markdown.read_bytes())
        (workspace / "analysis.json").write_text(analysis.model_dump_json(), encoding="utf-8")
        return analysis

    def register(paper, config, *, pdf, log):
        assert paper.arxiv_id == "" and pdf.read_bytes() == original
        return ZoteroRegistration(
            "users/1",
            "ITEM",
            "zotero://select/library/items/ITEM",
            attachment_key="FILE",
            source_sha256=digest,
        )

    with (
        patch.object(
            pipeline,
            "_client",
            side_effect=lambda: httpx.Client(transport=httpx.MockTransport(meta)),
        ),
        patch.object(pipeline, "register_paper", side_effect=register) as zotero,
        patch.object(pipeline, "run_codex", side_effect=codex) as runner,
        patch.object(pipeline, "fetch_metadata", side_effect=AssertionError),
        patch.object(pipeline, "download_pdf", side_effect=AssertionError),
        patch.object(pipeline, "fetch_repo_context", return_value=None),
    ):
        result = pipeline.run_pipeline(str(file), cfg)
        assert result.report()["source_sha256"] == digest
        raw = result.note_path.read_bytes()
        data = frontmatter(raw)
        assert data["title"] == "Journal paper" and data["authors"] == ["Wei Lin"]
        assert (data["year"], data["venue"]) == (2025, "Journal of Robotics")
        assert data["analysis_source_sha256"] == digest and data["arxiv_id"] == ""
        assert (
            data["attachment_status"] == "stored_verified"
            and data["zotero_attachment_key"] == "FILE"
        )
        assert file.read_bytes() == original
        other = tmp_path / "renamed.PDF"
        shutil.copy(file, other)
        assert pipeline.lookup(str(other), cfg).state == "available"
        reused = pipeline.run_pipeline(str(other), cfg)
        assert reused.state == "reused" and reused.analysis == analysis
        other.write_bytes(journal_pdf(paper_pdf, "Other revision"))
        assert pipeline.run_pipeline(str(other), cfg).state == "needs_review"
        assert result.note_path.read_bytes() == raw
        runner.assert_called_once()
        zotero.assert_called_once()


def test_local_fetch_and_missing_metadata(tmp_path, paper_pdf):
    pdf = tmp_path / "A paper.pdf"
    pdf.write_bytes(paper_pdf)
    with patch.object(pipeline, "fetch_metadata", side_effect=AssertionError):
        result = CliRunner().invoke(
            app, ["fetch", str(pdf), "--json", "--config", str(tmp_path / "config.yaml")]
        )
    assert result.exit_code == 0
    report = json.loads(result.stdout)
    assert report["status"] == "fetched" and report["arxiv_id"] == ""
    assert Path(report["pdf_path"]).read_bytes() == paper_pdf
    meta = json.loads(Path(report["metadata_path"]).read_bytes())
    assert meta["title"] == "A paper" and not meta["published"]
    assert "github.com/example" in Path(report["text_path"]).read_text(encoding="utf-8")


def test_invalid_and_scanned_pdf_before_registration(tmp_path):
    pdf = tmp_path / "bad.pdf"
    cfg = Config(cache_dir=tmp_path / "runs", zotero={"collection_key": "NEWLIB01"})
    with (
        patch.object(pipeline, "run_codex") as run,
        patch.object(pipeline, "register_paper") as register,
    ):
        pdf.write_bytes(b"hello")
        with pytest.raises(ValueError, match="PDF"):
            pipeline.run_pipeline(str(pdf), cfg, obsidian=False)
        w = PdfWriter()
        w.add_blank_page(width=100, height=100)
        w.write(str(pdf))
        with pytest.raises(ValueError, match="extractable text"):
            pipeline.run_pipeline(str(pdf), cfg, obsidian=False)
        run.assert_not_called()
        register.assert_not_called()


def test_pdf_doi_detection():
    assert _doi({}, "DOI: 10.1234/FOO.\nReferences\nhttps://doi.org/10.5555/bar") == "10.1234/foo"
    assert not _doi({}, "DOI: 10.1234/p1\nDOI: 10.1234/p2")
    assert not _doi({}, "References\nhttps://doi.org/10.1234/p1")


@pytest.mark.parametrize("slot", ["primary", "secondary"])
def test_quota_window_by_duration(slot):
    data = {
        "primary": {"windowDurationMins": 300, "usedPercent": 67},
        slot: {"windowDurationMins": 10080, "usedPercent": 14, "resetsAt": 1798457400},
    }
    result = weekly_window({"rateLimitsByLimitId": {"codex": data}})
    assert result.used == 14 and result.reset.timestamp() == 1798457400
    assert (
        weekly_window({"rateLimits": {"primary": {"windowDurationMins": 300, "usedPercent": 10}}})
        is None
    )


def test_interactive_reuse_syncs_zotero_without_another_codex_call(
    tmp_path, paper, analysis, markdown
):
    from paper_worker.obsidian import export_note
    from paper_worker.vault import Vault

    root = tmp_path / "vault"
    root.mkdir()
    cfg = Config(
        obsidian_vault_dir=root, cache_dir=tmp_path / "cache", zotero={"collection_key": "COLL1234"}
    )
    note = export_note(paper, analysis, Vault(root), markdown, markdown.parent)
    original = note.read_bytes()
    registration = ZoteroRegistration("users/1", "ITEM", "zotero://select/library/items/ITEM")
    with (
        patch.object(pipeline, "sync_zotero", return_value=registration) as sync,
        patch.object(pipeline, "run_codex", side_effect=AssertionError),
        patch.object(pipeline, "fetch_metadata", side_effect=AssertionError),
    ):
        assert pipeline.run_pipeline(paper.arxiv_id, cfg).state == "reused"
        sync.assert_not_called()
        result = pipeline.run_pipeline(paper.arxiv_id, cfg, sync_reused=True)
        assert result.zotero_key == "ITEM" and result.state == "partial"
        assert result.note_path == note
        sync.assert_called_once()
        registration.attachment_key = "CHILD001"
        assert pipeline.run_pipeline(paper.arxiv_id, cfg, sync_reused=True).state == "reused"
        assert note.read_bytes() == original
