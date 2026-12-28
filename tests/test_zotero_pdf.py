import hashlib
import json
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
import pytest

from paper_worker.config import ZoteroConfig
from paper_worker.zotero_api import LOCAL, list_collections
from paper_worker.zotero_sync import register_paper


class Library:
    def __init__(self, content, *, web=False):
        self.content = content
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
    from paper_worker.config import Config
    from paper_worker.zotero_sync import sync_zotero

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
