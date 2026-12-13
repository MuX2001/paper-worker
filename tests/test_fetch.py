import io
import json
from pathlib import Path

import httpx
import pytest
from pypdf import PdfWriter
from typer.testing import CliRunner

from paper_worker import pipeline
from paper_worker.cli import app

FEED = '<feed xmlns="http://www.w3.org/2005/Atom">{}</feed>'
ENTRY = "<entry><id>https://arxiv.org/abs/1706.03762v2</id><title>论文</title></entry>"


@pytest.fixture
def invoke_fetch(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("fetch entered the analysis or registration workflow")

    for name in ("run_codex", "register_paper", "fetch_repo_context", "Vault", "export_note"):
        monkeypatch.setattr(pipeline, name, forbidden)

    def invoke(value, responses):
        requests = []
        responses = iter(responses)

        def handle(request):
            requests.append(str(request.url))
            response = next(responses, None)
            if response is None:
                pytest.fail(f"Unexpected request to {request.url}")
            return response

        monkeypatch.setattr(
            pipeline, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handle))
        )
        result = CliRunner().invoke(
            app, ["fetch", value, "--json", "--config", str(tmp_path / "config.yaml")]
        )
        report = json.loads(result.stdout)
        assert report["schema_version"] == 1
        assert result.exit_code == (1 if report["status"] == "failed" else 0)
        assert not (tmp_path / "output").exists()
        assert next(responses, None) is None
        return report, requests

    return invoke


def test_fetch_delivers_readable_sources(invoke_fetch, tmp_path, paper_pdf):
    report, requests = invoke_fetch(
        "https://arxiv.org/abs/1706.03762",
        [httpx.Response(200, text=FEED.format(ENTRY)), httpx.Response(200, content=paper_pdf)],
    )
    assert requests == [
        "https://export.arxiv.org/api/query?id_list=1706.03762",
        "https://arxiv.org/pdf/1706.03762v2",
    ]
    assert report["status"] == "fetched" and report["arxiv_id"] == "1706.03762v2"
    assert report["error_code"] is None and report["detail"] is None
    metadata, pdf, text = (Path(report[k]) for k in ("metadata_path", "pdf_path", "text_path"))
    assert all(
        p.is_absolute() and p.is_relative_to(tmp_path / ".cache") for p in (metadata, pdf, text)
    )
    data = json.loads(metadata.read_bytes())
    assert data["arxiv_id"] == report["arxiv_id"] and data["title"] == "论文"
    assert pdf.read_bytes() == paper_pdf
    assert "github.com/example/research" in text.read_text(encoding="utf-8")


@pytest.mark.parametrize("pdf_available", [True, False])
def test_fetch_preserves_partial_sources(invoke_fetch, pdf_available):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    pdf = io.BytesIO()
    writer.write(pdf)
    report, _ = invoke_fetch(
        "1706.03762v2",
        [
            httpx.Response(200, text=FEED.format(ENTRY)),
            httpx.Response(200, content=pdf.getvalue()) if pdf_available else httpx.Response(503),
        ],
    )
    assert report["status"] == "partial" and report["text_path"] is None
    metadata = Path(report["metadata_path"])
    assert json.loads(metadata.read_bytes())["arxiv_id"] == "1706.03762v2"
    assert not (metadata.parent / "paper.txt").exists()
    if pdf_available:
        assert report["error_code"] == "text_unavailable"
        assert Path(report["pdf_path"]).read_bytes() == pdf.getvalue()
    else:
        assert report["error_code"] == "pdf_unavailable" and report["pdf_path"] is None


@pytest.mark.parametrize(
    ("value", "responses", "code"),
    [
        ("invalid", [], "invalid_id"),
        ("1706.03762", [httpx.Response(200, text=FEED.format(""))], "paper_not_found"),
        ("1706.03762", [httpx.Response(503)], "metadata_unavailable"),
        ("1706.03762v1", [httpx.Response(200, text=FEED.format(ENTRY))], "metadata_unavailable"),
        (
            "1706.03762",
            [httpx.Response(200, text=FEED.format(ENTRY.replace("v2", "")))],
            "metadata_unavailable",
        ),
    ],
)
def test_fetch_reports_failure_without_artifacts(invoke_fetch, tmp_path, value, responses, code):
    report, _ = invoke_fetch(value, responses)
    assert report["status"] == "failed" and report["error_code"] == code
    assert report["detail"]
    assert report["metadata_path"] is report["pdf_path"] is report["text_path"] is None
    assert not (tmp_path / ".cache").exists()
