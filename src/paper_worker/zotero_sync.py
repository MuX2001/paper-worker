"""Synchronize a bibliographic item, its target collection, and the exact source PDF."""

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .arxiv_client import NotPDF, base_id, download_pdf, fetch_metadata, normalize_arxiv_id
from .config import Config, ZoteroConfig, check_local_path
from .local_pdf import LocalPDF, enrich_journal, read_local_pdf
from .schemas import PaperMetadata
from .vault import vault_root
from .zotero_api import connect, require_collection

BIBLIOGRAPHY_ONLY = "PDF 下载失败，仅同步了 Zotero 书目"


def download_for_zotero(
    paper: PaperMetadata, workspace: Path, client: httpx.Client, log
) -> Path | None:
    """Only a failed remote download permits registering without the source file."""
    try:
        return download_pdf(paper, workspace, client)
    except (httpx.HTTPError, NotPDF) as exc:
        log(f"arXiv PDF 下载失败，尝试仅登记书目：{exc}")
        return None


@dataclass
class ZoteroRegistration:
    library: str
    key: str
    uri: str
    bibliography: dict = field(default_factory=dict)

    attachment_key: str | None = None
    source_sha256: str | None = None

    def note_fields(self) -> dict:
        fields = {
            **self.bibliography,
            "zotero_library": self.library,
            "zotero_key": self.key,
            "zotero_uri": self.uri,
            "zotero_status": "linked",
        }
        if self.attachment_key:
            fields.update(
                zotero_attachment_key=self.attachment_key,
                attachment_status="stored_verified",
                analysis_source_sha256=self.source_sha256,
            )
        return fields


def _normal(value: str) -> str:
    return "".join(c for c in str(value).casefold() if c.isalnum())


def _doi(value: str) -> str:
    return re.sub(
        r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", str(value).strip(), flags=re.I
    ).casefold()


def _matches(item: dict, paper: PaperMetadata) -> bool:
    data = item.get("data", {})
    if data.get("deleted") or data.get("itemType") in {"attachment", "note", "annotation"}:
        return False
    text = " ".join(str(data.get(k, "")) for k in ("url", "archiveID", "extra", "DOI"))
    arxiv_match = bool(
        paper.arxiv_id
        and re.search(
            r"(?<![\w.])" + re.escape(base_id(paper.arxiv_id)) + r"(?:v\d+)?(?![\d.])", text
        )
    )
    doi_match = bool(paper.doi and _doi(data.get("DOI", "")) == _doi(paper.doi))
    title_match = _normal(data.get("title", "")) == _normal(paper.title)
    if paper.source_sha256 and f"Paper Worker SHA256: {paper.source_sha256}" in text:
        return True
    if (title_match or arxiv_match) and paper.doi and data.get("DOI") and not doi_match:
        raise ValueError("Zotero 中存在 DOI 冲突，请核对已有条目")
    if title_match and not (arxiv_match or doi_match):
        names = [
            c.get("name") or (c.get("firstName", "") + " " + c.get("lastName", "")).strip()
            for c in data.get("creators", [])
            if c.get("creatorType") == "author"
        ]
        years = re.search(r"\b\d{4}\b", data.get("date", ""))
        if (
            not years
            or years[0] != paper.published[:4]
            or not ({_normal(a) for a in names} & {_normal(a) for a in paper.authors})
        ):
            raise ValueError(
                "Zotero title match has ambiguous author/year identity; no new item created"
            )
    return arxiv_match or doi_match or title_match


def _registration(item: dict, config: ZoteroConfig) -> ZoteroRegistration:
    data = item["data"]
    key = item["key"]
    library_id = str(item.get("library", {}).get("id", config.library_id or "0"))
    library = ("users/" if config.library_type == "user" else "groups/") + library_id
    uri = (
        f"zotero://select/library/items/{key}"
        if config.library_type == "user"
        else f"zotero://select/groups/{library_id}/items/{key}"
    )
    fields = {}
    if data.get("title"):
        fields["title"] = data["title"]
    names = [
        c.get("name") or (c.get("firstName", "") + " " + c.get("lastName", "")).strip()
        for c in data.get("creators", [])
        if c.get("creatorType") == "author"
    ]
    if names:
        fields["authors"] = names
    year = re.search(r"\b\d{4}\b", data.get("date", ""))
    if year:
        fields["year"] = int(year[0])
    for source, target in (("DOI", "doi"), ("url", "url"), ("publicationTitle", "venue")):
        if data.get(source):
            fields[target] = data[source]
    return ZoteroRegistration(library, key, uri, fields)


def _payload(paper: PaperMetadata, config: ZoteroConfig, template: dict) -> dict:
    template.update(
        {
            "title": paper.title,
            "abstractNote": paper.abstract,
            "url": paper.url,
            "date": paper.published[:10],
            "creators": [{"creatorType": "author", "name": name} for name in paper.authors],
            "tags": [],
        }
    )
    if paper.arxiv_id:
        identity = base_id(paper.arxiv_id)
        template.update(
            itemType="preprint", repository="arXiv", archiveID=identity, extra=f"arXiv: {identity}"
        )
    else:
        template.update(
            itemType="journalArticle",
            publicationTitle=paper.venue,
            extra=f"Paper Worker SHA256: {paper.source_sha256}",
        )
    if paper.doi:
        template["DOI"] = paper.doi
    if config.collection_key:
        template["collections"] = [config.collection_key]
    return template


def register_paper(
    paper: PaperMetadata, config: ZoteroConfig, *, pdf: Path | None = None, log=print
) -> ZoteroRegistration:
    collection = require_collection(config) if pdf is not None or config.collection_key else ""
    with connect(config, log) as api:
        if collection:
            target = api.get(f"collections/{collection}")
            if target.get("key") != collection:
                raise ValueError("所选 Zotero 分类已失效，请刷新后重新选择")
        if api.local:
            items = api.pages("items/top")
        else:
            queries = [
                paper.title,
                paper.doi,
                base_id(paper.arxiv_id) if paper.arxiv_id else paper.source_sha256,
            ]
            items = (
                item
                for q in queries
                if q
                for item in api.pages("items/top", q=q, qmode="everything")
            )
        found = {item["key"]: item for item in items if _matches(item, paper)}
        if len(found) > 1:
            raise ValueError("Multiple Zotero items match this paper; no duplicate created")
        if found:
            item = next(iter(found.values()))
            log(f"复用 Zotero 条目 {item['key']}")
            if collection:
                api.add_collection(item, collection)
        else:
            key = api.create(_payload(paper, config, {}))
            item = api.get(f"items/{key}")
        registration = _registration(item, config)
        if pdf is not None:
            registration.attachment_key, registration.source_sha256 = api.store_pdf(
                registration.key, pdf
            )
        return registration


def _register_web(
    paper: PaperMetadata, config: ZoteroConfig, log, client=None
) -> ZoteroRegistration:
    """Compatibility path for callers supplying their own Pyzotero client."""
    # Query identifiers separately; existing older registrations may use a title only.
    candidates = {}
    for query in (
        base_id(paper.arxiv_id) if paper.arxiv_id else paper.source_sha256,
        paper.doi,
        paper.title,
    ):
        if query:
            for item in client.everything(client.items(q=query, qmode="everything")):
                if _matches(item, paper):
                    candidates[item["key"]] = item
    if len(candidates) > 1:
        raise ValueError("Multiple Zotero items match this paper; no duplicate created")
    if candidates:
        item = next(iter(candidates.values()))
        if config.collection_key and config.collection_key not in item["data"].get(
            "collections", []
        ):
            client.addto_collection(config.collection_key, item)
        log(f"Reusing Zotero item {item['key']}")
    else:
        result = client.create_items(
            [
                _payload(
                    paper,
                    config,
                    client.item_template("preprint" if paper.arxiv_id else "journalArticle"),
                )
            ]
        )
        if result.get("failed"):
            raise RuntimeError(f"Zotero rejected bibliography: {result['failed']}")
        key = result.get("success", {}).get("0") or result.get("successful", {}).get("0", {}).get(
            "key"
        )
        if not key:
            raise RuntimeError("Zotero creation response is uncertain; rerun to reconcile")
        item = client.item(key)
    return _registration(item, config)


def sync_zotero(value: str | LocalPDF, config: Config, *, log=print) -> ZoteroRegistration:
    require_collection(config.zotero)
    cache = config.cache_dir.expanduser().resolve()
    check_local_path(cache, vault_root(config.obsidian_vault_dir))
    local = value if isinstance(value, LocalPDF) else read_local_pdf(value)
    cache.mkdir(parents=True, exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=cache) as folder,
        httpx.Client(timeout=90, follow_redirects=True) as client,
    ):
        if local:
            paper = local.paper
            enrich_journal(paper, client, log)
            pdf = local.stage(Path(folder))
        else:
            arxiv_id = normalize_arxiv_id(value)
            log(f"获取 arXiv {arxiv_id} 的书目与 PDF")
            paper = fetch_metadata(arxiv_id, client)
            pdf = download_for_zotero(paper, Path(folder), client, log)
        result = register_paper(paper, config.zotero, pdf=pdf, log=log)
    if pdf is None:
        log(BIBLIOGRAPHY_ONLY)
    log(f"Zotero: {result.uri}")
    return result
