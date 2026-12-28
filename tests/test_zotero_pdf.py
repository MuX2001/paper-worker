import hashlib
import json
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
import pytest
from typer.testing import CliRunner

from paper_worker.cli import app
from paper_worker.config import Config, ZoteroConfig, save_config
from paper_worker.pipeline import run_pipeline
from paper_worker.zotero_api import LOCAL, list_collections
from paper_worker.zotero_sync import BIBLIOGRAPHY_ONLY, register_paper, sync_zotero


class Library:
    def __init__(self, content, *, web=False):
        self.content = content
        self.download = httpx.Response(503)
        self.md5 = hashlib.md5(content, usedforsecurity=False).hexdigest()
        self.web = web
        self.parent = None
        self.children = []
        self.writes = []
        self.upload = 201
        self.auths = 0
        self.path = (
            "https://storage.example.org/transfer" if web else LOCAL + "local/uploads/abc123"
        )

    def __call__(self, request):
        url = str(request.url)
        if request.url.host == "export.arxiv.org":
            return httpx.Response(
                200,
                text='<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                "<id>https://arxiv.org/abs/1706.03762v1</id>"
                "<title>Attention Is All You Need</title></entry></feed>",
            )
        if url == "https://arxiv.org/pdf/1706.03762v1":
            if isinstance(self.download, Exception):
                raise self.download
            return self.download
        path = request.url.path.removeprefix("/api").removeprefix("/users/0")
        if path == "/":
            return httpx.Response(200, headers={"Zotero-Server-ID": "instance"})
        if url == self.path:
            assert "Zotero-API-Key" not in request.headers
            assert request.content == (
                b"before" + self.content + b"after" if self.web else self.content
            )
            return httpx.Response(self.upload)
        if not self.web:
            assert request.headers["Zotero-Server-ID"] == "instance"
        if path == "/local/authorize":
            self.auths += 1
            return httpx.Response(200, json={"key": f"once{self.auths}", "remember": False})
        if self.web:
            assert request.headers["Zotero-API-Key"] == "web"
        if request.method == "GET":
            if path == "/collections":
                return httpx.Response(
                    200,
                    json=[
                        {"key": "SUB1", "data": {"name": "Learning", "parentCollection": "ROOT"}},
                        {"key": "ROOT", "data": {"name": "Robots", "parentCollection": False}},
                        {"key": "SUB2", "data": {"name": "Learning", "parentCollection": False}},
                    ],
                )
            if path == "/collections/COLL1234":
                return httpx.Response(200, json={"key": "COLL1234"})
            if path == "/items/top":
                return httpx.Response(200, json=[self.parent] if self.parent else [])
            if path == "/items/PARENT01":
                return httpx.Response(200, json=self.parent)
            if path == "/items/PARENT01/children":
                return httpx.Response(200, json=self.children)
            if path == "/items/CHILD001":
                return httpx.Response(200, json=self.children[-1])
            return httpx.Response(404)
        self.writes.append((request.method, path))
        if not self.web:
            assert request.headers["Zotero-API-Key"] == f"once{len(self.writes)}"
        if path == "/items":
            payload = json.loads(request.content)[0]
            if payload["itemType"] == "attachment":
                assert payload["linkMode"] == "imported_file"
                assert payload["parentItem"] == "PARENT01"
                assert payload["contentType"] == "application/pdf"
                key = "CHILD001"
                self.children.append({"key": key, "data": payload})
            else:
                key = "PARENT01"
                self.parent = {"key": key, "data": payload, "version": 4}
            return httpx.Response(200, json={"successful": {"0": {"key": key}}})
        if path == "/items/PARENT01" and request.method == "PATCH":
            assert request.headers["If-Unmodified-Since-Version"] == "4"
            self.parent["data"].update(json.loads(request.content))
            return httpx.Response(204)
        if path == "/items/CHILD001/file":
            assert request.headers["If-None-Match"] == "*"
            form = parse_qs(request.content.decode())
            if "upload" in form:
                assert form["upload"] == ["abc123"]
                self.children[-1]["data"]["md5"] = self.md5
                return httpx.Response(204)
            assert form["md5"] == [self.md5] and form["filesize"] == [str(len(self.content))]
            return httpx.Response(
                200,
                json={
                    "url": self.path,
                    "uploadKey": "abc123",
                    "contentType": "application/octet-stream",
                    "prefix": "before" if self.web else "",
                    "suffix": "after" if self.web else "",
                },
            )
        raise AssertionError(request)


@pytest.fixture
def library(paper_pdf, monkeypatch):
    client = httpx.Client
    db = Library(paper_pdf)

    def connect(**kw):
        return client(transport=httpx.MockTransport(db), **kw)

    monkeypatch.setattr(httpx, "Client", connect)
    return db


def test_nested_collections_and_required_target(library, paper, tmp_path):
    config = ZoteroConfig()
    assert list_collections(config) == {
        "Robots": "ROOT",
        "Robots  /  Learning": "SUB1",
        "Learning": "SUB2",
    }
    with pytest.raises(ValueError, match="目标分类"):
        register_paper(paper, config, pdf=tmp_path / "x.pdf")
    config.collection_key = "MISSING0"
    with pytest.raises(httpx.HTTPStatusError):
        register_paper(paper, config, pdf=tmp_path / "x.pdf")
    assert not library.writes


@pytest.mark.parametrize("web", [False, True])
def test_create_parent_and_exact_pdf_once(tmp_path, library, paper, web):
    config = ZoteroConfig(collection_key="COLL1234")
    if web:
        config = ZoteroConfig(collection_key="COLL1234", mode="web", library_id="0", api_key="web")
        library.web = True
        library.path = "https://storage.example.org/transfer"
    pdf = tmp_path / "source.pdf"
    pdf.write_bytes(library.content)
    reg = register_paper(paper, config, pdf=pdf)
    assert reg.attachment_key == "CHILD001"
    assert (
        reg.note_fields()["analysis_source_sha256"] == hashlib.sha256(library.content).hexdigest()
    )
    assert library.parent["data"]["collections"] == ["COLL1234"]
    assert library.parent["data"]["itemType"] == "preprint"
    assert reg == register_paper(paper, config, pdf=pdf)
    assert len(library.children) == 1
    assert len(library.writes) == 4
    assert library.auths == (0 if web else 4)


def test_reconcile_existing_preserve_other_memberships_and_resume(tmp_path, library, paper):
    library.parent = {
        "key": "PARENT01",
        "version": 4,
        "data": {"extra": "arXiv: 1706.03762", "collections": ["OLDKEY01"]},
    }
    library.children = [{"key": "old", "data": {"linkMode": "imported_url", "md5": "different"}}]
    config = ZoteroConfig(collection_key="COLL1234")
    pdf = tmp_path / "source.pdf"
    pdf.write_bytes(library.content)
    library.upload = 500
    with pytest.raises(RuntimeError, match="传输失败"):
        register_paper(paper, config, pdf=pdf)
    assert library.parent["data"]["collections"] == ["OLDKEY01", "COLL1234"]
    library.upload = 201
    assert register_paper(paper, config, pdf=pdf).attachment_key == "CHILD001"
    assert len(library.children) == 2 and library.children[0]["data"]["md5"] == "different"
    assert library.writes.count(("POST", "/items")) == 1


def test_zotero_only_pdf_keeps_source(tmp_path, library):
    source = tmp_path / "期刊 article.pdf"
    source.write_bytes(library.content)
    config = Config(cache_dir=tmp_path / "cache", zotero={"collection_key": "COLL1234"})
    with patch("paper_worker.zotero_sync.fetch_metadata", side_effect=AssertionError):
        sync_zotero(str(source), config)
        sync_zotero(str(source), config)
    assert source.read_bytes() == library.content
    assert library.parent["data"]["itemType"] == "journalArticle"
    assert "archiveID" not in library.parent["data"]
    assert len(library.children) == 1


@pytest.fixture
def import_config(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    return Config(
        obsidian_vault_dir=vault,
        cache_dir=tmp_path / "cache",
        zotero={"collection_key": "COLL1234"},
    )


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(503),
        httpx.ReadTimeout("timeout"),
        httpx.Response(200, text="<html>blocked</html>"),
    ],
)
def test_download_failure_registers_once_then_retry_attaches(library, import_config, failure):
    library.download = failure
    with (
        patch("paper_worker.pipeline.run_codex", side_effect=AssertionError),
        patch("paper_worker.pipeline.extract_text", side_effect=AssertionError),
        patch("paper_worker.pipeline.fetch_repo_context", side_effect=AssertionError),
    ):
        result = run_pipeline("1706.03762", import_config)
        report = result.report()
        assert report["status"] == "partial" and report["error_code"] == "pdf_unavailable"
        assert report["note_path"] is None and report["analysis_path"] is None
        assert report["zotero_uri"].endswith("/PARENT01")
        assert not list(import_config.obsidian_vault_dir.iterdir())
        assert (result.workspace / "metadata.json").is_file()
        saved = json.loads((result.workspace / "zotero.json").read_bytes())
        assert saved["key"] == "PARENT01" and saved["attachment_key"] is None
        assert library.parent["data"]["collections"] == ["COLL1234"]
        assert library.parent["data"]["url"] == "https://arxiv.org/abs/1706.03762v1"
        retry = sync_zotero("1706.03762v1", import_config)
        assert retry.key == result.zotero_key and retry.attachment_key is None
        assert library.writes == [("POST", "/items")] and not library.children
        library.download = httpx.Response(200, content=library.content)
        complete = sync_zotero("1706.03762v1", import_config)
        assert complete.key == retry.key and complete.attachment_key == "CHILD001"
        assert len(library.children) == 1


def test_fallback_respects_opt_out_and_propagates_registration_errors(library, import_config):
    with pytest.raises(httpx.HTTPStatusError) as failure:
        run_pipeline("1706.03762", import_config, zotero=False)
    assert failure.value.response.status_code == 503
    import_config.zotero.collection_key = "MISSING0"
    with pytest.raises(httpx.HTTPStatusError) as failure:
        run_pipeline("1706.03762", import_config)
    assert failure.value.response.status_code == 404
    assert not library.writes


def test_bibliography_only_cli(tmp_path, library, import_config):
    path = tmp_path / "config.yaml"
    save_config(import_config, path)
    args = ["1706.03762", "--config", str(path)]
    runner = CliRunner()
    for cmd in ("run", "sync-zotero"):
        result = runner.invoke(app, [cmd, *args])
        assert result.exit_code == 0 and BIBLIOGRAPHY_ONLY in result.output
    result = runner.invoke(app, ["ensure", *args, "--json"])
    assert result.exit_code == 1
    report = json.loads(result.stdout)
    assert report["status"] == "partial" and report["zotero_key"] == "PARENT01"
    assert report["error_code"] == "pdf_unavailable"
    assert library.writes == [("POST", "/items")]
