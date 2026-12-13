from unittest.mock import patch

import pytest

from paper_worker.arxiv_client import normalize_arxiv_id
from paper_worker.config import Config
from paper_worker.github_audit import extract_github_urls
from paper_worker.pipeline import run_pipeline
from paper_worker.schemas import PaperAnalysis


@pytest.mark.parametrize(
    "value,expected",
    [
        ("1706.03762", "1706.03762"),
        ("https://arxiv.org/pdf/1706.03762v2.pdf", "1706.03762v2"),
        ("https://arxiv.org/abs/hep-th/9901001", "hep-th/9901001"),
    ],
)
def test_arxiv(value, expected):
    assert normalize_arxiv_id(value) == expected


@pytest.mark.parametrize(
    "value",
    [
        "https://evil.test/1706.03762",
        "../../secret",
        "123",
        "https://arxiv.org.evil.test/abs/1706.03762",
    ],
)
def test_invalid_arxiv(value):
    with pytest.raises(ValueError):
        normalize_arxiv_id(value)


def test_github_extraction():
    assert extract_github_urls(
        "(https://github.com/owner/repo.git). https://github.com/owner/repo/tree/main https://evilgithub.com/o/r"
    ) == ["https://github.com/owner/repo"]


def test_github_pdf_line_wrap():
    assert extract_github_urls("https://github.com/\ntensorflow/tensor2tensor.") == [
        "https://github.com/tensorflow/tensor2tensor"
    ]


def test_short_index(analysis):
    assert PaperAnalysis.model_validate_json(analysis.model_dump_json()) == analysis
    with pytest.raises(ValueError, match="hype_reason"):
        PaperAnalysis.model_validate({**analysis.model_dump(), "hype_flag": True})
    with pytest.raises(ValueError, match="note_body"):
        PaperAnalysis.model_validate({**analysis.model_dump(), "note_body": "long-form Markdown"})


def test_core_pipeline(tmp_path, paper, analysis, markdown):
    def fake_codex(config, workspace, *args, **kwargs):
        (workspace / "analysis.md").write_bytes(markdown.read_bytes())
        (workspace / "analysis.json").write_text(analysis.model_dump_json(), encoding="utf-8")
        return analysis

    with (
        patch("paper_worker.pipeline.fetch_metadata", return_value=paper),
        patch("paper_worker.pipeline.download_pdf", return_value=tmp_path / "paper.pdf"),
        patch("paper_worker.pipeline.extract_text", return_value=("full text", "link text")),
        patch("paper_worker.pipeline.fetch_repo_context", return_value=None),
        patch("paper_worker.pipeline.run_codex", side_effect=fake_codex),
    ):
        result = run_pipeline(
            paper.arxiv_id, Config(cache_dir=tmp_path), obsidian=False, zotero=False
        )
    assert result.analysis == analysis
    assert (result.workspace / "analysis.json").exists()
    assert (result.workspace / "paper.txt").read_text() == "full text"
