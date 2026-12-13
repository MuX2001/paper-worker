import base64
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest

from paper_worker.arxiv_client import fetch_paper
from paper_worker.codex_runner import run_codex
from paper_worker.config import Config, load_config, save_config
from paper_worker.github_audit import fetch_repo_context
from paper_worker.visual_evidence import render_figures


def test_public_snapshot_on_rate_limit(tmp_path):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.comment = b"a" * 40
        archive.writestr("repo-head/model.py", "class Model: pass")

    def handler(request):
        if request.url.host == "api.github.com":
            return httpx.Response(403, headers={"x-ratelimit-remaining": "0"})
        assert "Authorization" not in request.headers
        return httpx.Response(200, content=data.getvalue())

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        path = fetch_repo_context(["https://github.com/org/repo"], tmp_path, client, "token")
    repo = json.loads(path.read_text(encoding="utf-8"))["candidate_repositories"][0]
    assert repo["commit"] == "a" * 40
    assert repo["sources"][0]["text"] == "class Model: pass"
    assert "unavailable" in repo["open_issues_status"]


def test_figure_pages_follow_caption_priority(tmp_path, monkeypatch):
    def render(args, **kwargs):
        Path(args[-1]).with_suffix(".png").touch()
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr("paper_worker.visual_evidence.shutil.which", lambda _: "pdftoppm")
    monkeypatch.setattr("paper_worker.visual_evidence.subprocess.run", render)
    text = "".join(f"--- PDF page {i} ---\nFigure 1: caption\n" for i in range(1, 8))
    text += "Table 2: another caption"
    images = render_figures(tmp_path / "paper.pdf", text)
    assert [image.stem for image in images] == [f"visual-page-{i}" for i in [1, 2, 3, 4, 5, 7]]


def test_arxiv_http(tmp_path):
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/1706.03762v1</id><title>Title\n text</title><author><name>Author</name></author><summary>Abstract</summary><published>2017-06-12</published></entry></feed>"""

    def handler(request):
        if "api/query" in str(request.url):
            assert request.url.params["id_list"] == "1706.03762"
            return httpx.Response(200, text=atom)
        return httpx.Response(200, content=b"%PDF-1.4 fixture")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        paper, pdf = fetch_paper("1706.03762", tmp_path, client)
    assert paper.title == "Title text"
    assert pdf.read_bytes().startswith(b"%PDF")


@pytest.mark.parametrize("empty", [False, True])
def test_github_http(tmp_path, empty):
    def handler(request):
        assert request.headers["Authorization"] == "Bearer token"
        path = request.url.path
        if path.endswith("/readme"):
            return httpx.Response(200, json={"content": base64.b64encode(b"# Repo").decode()})
        if path.endswith("/issues"):
            return httpx.Response(
                200, json=[{"title": "PR", "pull_request": {}}, {"title": "Cannot reproduce"}]
            )
        if "/git/trees/" in path:
            if empty:
                return httpx.Response(409)
            return httpx.Response(200, json={"tree": [{"path": "model.py"}], "truncated": False})
        return httpx.Response(200, json={"default_branch": "main"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        path = fetch_repo_context(["https://github.com/o/r"], tmp_path, client, "token")
    repo = json.loads(path.read_text())["candidate_repositories"][0]
    assert repo["open_issues"] == ["Cannot reproduce"]
    assert repo["tree"] == ([] if empty else ["model.py"])


@pytest.mark.parametrize("repair_succeeds", [True, False])
def test_codex_repair_gate(tmp_path, athena_vault, analysis, markdown, repair_succeeds):
    from paper_worker.markdown import DraftError

    flat = (Path(__file__).parent / "fixtures/flattened.md").read_bytes()
    workspace = markdown.parent
    rich = markdown.read_bytes()
    markdown.unlink()
    prompts = []

    def write_attempt(args, **kwargs):
        prompts.append(kwargs["input"])
        assert args[args.index("--sandbox") + 1] == "workspace-write"
        assert kwargs["cwd"] == workspace
        assert kwargs.get("shell", False) is False
        if len(prompts) == 2:
            assert "Missing mathematical notation" in prompts[-1]
            assert "Missing semantic admonition" in prompts[-1]
        markdown.write_bytes(rich if len(prompts) == 2 and repair_succeeds else flat)
        (workspace / "analysis.json").write_text(analysis.model_dump_json(), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    config = Config(codex_command="codex exec --full-auto", obsidian_vault_dir=athena_vault)
    with patch("paper_worker.codex_runner.subprocess.run", side_effect=write_attempt):
        if repair_succeeds:
            assert run_codex(config, workspace, workspace / "paper.pdf", None) == analysis
        else:
            with pytest.raises(DraftError, match="Repair failed"):
                run_codex(config, workspace, workspace / "paper.pdf", None)
    assert len(prompts) == 2
    assert not list(athena_vault.glob("notes-literature/**/*.md"))


def test_config_roundtrip_and_secret_errors(tmp_path):
    config = Config(github_token="token", obsidian_vault_dir="notes")
    path = tmp_path / "config.yaml"
    save_config(config, path)
    restored = load_config(path)
    assert restored.github_token.get_secret_value() == "token"
    assert restored.obsidian_vault_dir == tmp_path / "notes"
    with pytest.raises(ValueError) as caught:
        Config(zotero={"mode": "web", "api_key": "super-secret"})
    assert "super-secret" not in str(caught.value)


def test_github_rate_limit(tmp_path):
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1795515757"}
            )
        )
    ) as client:
        output = fetch_repo_context(["https://github.com/o/r"], tmp_path, client)
    repo = json.loads(output.read_text())["candidate_repositories"][0]
    assert repo["url"] == "https://github.com/o/r"
    assert "403" in repo["archive_status"]
    assert "rate limit" in repo["open_issues_status"]
