import json
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path

import httpx

from .arxiv_client import (
    PaperNotFound,
    base_id,
    download_pdf,
    extract_text,
    fetch_metadata,
    normalize_arxiv_id,
)
from .codex_runner import run_codex
from .config import Config, check_local_path
from .github_audit import extract_github_urls, fetch_repo_context
from .local_pdf import enrich_journal, read_local_pdf
from .obsidian import NoteMatch, export_note, inspect_note
from .schemas import FetchResult, PaperAnalysis, PaperMetadata
from .vault import Vault, vault_root
from .zotero_api import require_collection
from .zotero_sync import BIBLIOGRAPHY_ONLY, download_for_zotero, register_paper, sync_zotero


@dataclass
class PipelineResult:
    arxiv_id: str
    state: str
    match: NoteMatch
    metadata: PaperMetadata | None = None
    analysis: PaperAnalysis | None = None
    workspace: Path | None = None
    zotero_key: str | None = None
    zotero_uri: str | None = None

    @property
    def note_path(self):
        return self.match.path

    def report(self):
        extra = {}
        if self.metadata and self.metadata.source_sha256:
            extra = {"source_sha256": self.metadata.source_sha256, "doi": self.metadata.doi}
        error_code = "review_required" if self.state == "needs_review" else None
        detail = self.match.detail
        if self.state == "partial":
            error_code, detail = "pdf_unavailable", BIBLIOGRAPHY_ONLY
            extra.update(zotero_key=self.zotero_key, zotero_uri=self.zotero_uri)
        return {
            **extra,
            "schema_version": 1,
            "status": self.state,
            "arxiv_id": self.arxiv_id,
            "note_version": self.match.version,
            "note_path": str(self.note_path) if self.note_path else None,
            "analysis_status": self.match.status,
            "reviewed": {"complete": True, "incomplete": False}.get(self.match.status),
            "run_id": self.workspace.name if self.workspace else None,
            "analysis_path": (
                str(self.workspace / "analysis.md") if self.workspace and self.analysis else None
            ),
            "error_code": error_code,
            "detail": detail,
        }


def _client():
    return httpx.Client(
        timeout=90,
        follow_redirects=True,
        headers={"User-Agent": "paper-worker/0.2 (local research archiver)"},
    )


def _cache_key(arxiv_id, paper=None):
    if not arxiv_id:
        return "pdf-" + paper.source_sha256
    return base_id(arxiv_id).replace("/", "_")


def _saved_index(cache, arxiv_id, match, paper=None):
    if not match.body_digest:
        return None
    folder = cache / _cache_key(arxiv_id, paper)
    for receipt in folder.glob("*/commit-*/body.sha256"):
        try:
            if receipt.read_text(encoding="ascii") == match.body_digest:
                return PaperAnalysis.model_validate_json(
                    (receipt.parents[1] / "analysis.json").read_bytes()
                )
        except (ValueError, OSError):
            continue  # The cached index is optional for a valid vault note.
    return None


def _preflight(value, vault, client, *, for_analysis=False, local=None):
    if not vault.root.is_dir():
        raise ValueError(f"Choose an existing Obsidian vault directory: {vault.root}")
    if local:
        match = inspect_note(vault, "", local.paper)
        return PipelineResult("", match.state, match, metadata=local.paper)
    if base_id(value) != value:
        match = inspect_note(vault, value)
        if match.path and (not for_analysis or match.state in ("available", "needs_review")):
            return PipelineResult(value, match.state, match)
    paper = fetch_metadata(value, client)
    match = inspect_note(vault, paper.arxiv_id, paper)
    return PipelineResult(paper.arxiv_id, match.state, match, metadata=paper)


def lookup(value: str, config: Config) -> PipelineResult:
    local = read_local_pdf(value)
    arxiv_id = "" if local else normalize_arxiv_id(value)
    with _client() as client:
        return _preflight(arxiv_id, Vault(config.obsidian_vault_dir), client, local=local)


def _create_workspace(cache: Path, root: Path, arxiv_id: str, paper=None) -> Path:
    workspace = (cache / _cache_key(arxiv_id, paper) / uuid.uuid4().hex).resolve()
    check_local_path(workspace, root)
    workspace.mkdir(parents=True, exist_ok=False)
    return workspace


def fetch_sources(value: str, config: Config) -> FetchResult:
    result = FetchResult(arxiv_id=value)
    try:
        local = read_local_pdf(value)
        result.arxiv_id = "" if local else normalize_arxiv_id(value)
        if local:
            result.source_sha256 = local.paper.source_sha256
    except ValueError as exc:
        result.error_code, result.detail = "invalid_id", str(exc)
        return result

    root = vault_root(config.obsidian_vault_dir)
    cache = config.cache_dir.expanduser().resolve()
    check_local_path(cache, root)
    with _client() as client:
        try:
            paper = local.paper if local else fetch_metadata(result.arxiv_id, client)
            if not local and paper.arxiv_id == base_id(paper.arxiv_id):
                raise ValueError("arXiv did not identify an exact revision")
        except PaperNotFound as exc:
            result.error_code, result.detail = "paper_not_found", str(exc)
            return result
        except Exception as exc:
            result.error_code, result.detail = "metadata_unavailable", str(exc)
            return result
        result.arxiv_id = paper.arxiv_id
        workspace = _create_workspace(cache, root, paper.arxiv_id, paper)
        metadata_path = workspace / "metadata.json"
        metadata_path.write_text(paper.model_dump_json(indent=2), encoding="utf-8")
        result.metadata_path = metadata_path
        try:
            result.pdf_path = (
                local.stage(workspace) if local else download_pdf(paper, workspace, client)
            )
        except (httpx.HTTPError, ValueError, OSError) as exc:
            result.error_code, result.detail = "pdf_unavailable", str(exc)
            return result

    try:
        full_text, _ = extract_text(result.pdf_path, require_text=True)
        text_path = workspace / "paper.txt"
        text_path.write_text(full_text, encoding="utf-8")
        result.text_path = text_path
    except Exception as exc:
        result.error_code, result.detail = "text_unavailable", str(exc)
    return result


def _register_source(paper, config, workspace, pdf, log):
    registration = register_paper(paper, config.zotero, pdf=pdf, log=log)
    (workspace / "zotero.json").write_text(
        json.dumps(asdict(registration), ensure_ascii=False), encoding="utf-8"
    )
    return registration


def run_pipeline(
    value: str,
    config: Config,
    *,
    obsidian: bool = True,
    zotero: bool = True,
    sync_reused: bool = False,
    log=print,
) -> PipelineResult:
    local = read_local_pdf(value)
    arxiv_id = "" if local else normalize_arxiv_id(value)
    vault = Vault(config.obsidian_vault_dir)
    cache = config.cache_dir.expanduser().resolve()
    check_local_path(cache, vault.root)
    with _client() as client:
        match = NoteMatch()
        paper = None
        if obsidian:
            found = _preflight(arxiv_id, vault, client, for_analysis=True, local=local)
            if found.state == "available":
                found.state = "reused"
                found.analysis = _saved_index(cache, found.arxiv_id, found.match, found.metadata)
                log(f"Reused {found.note_path} (analysis_status={found.match.status})")
                # Interactive imports reconcile Zotero. Agent ensure stays offline on a hit.
                if zotero and sync_reused:
                    reg = sync_zotero(local or found.arxiv_id, config, log=log)
                    found.zotero_key, found.zotero_uri = reg.key, reg.uri
                    if reg.attachment_key is None:
                        found.state = "partial"
                return found
            if found.state == "needs_review":
                return found
            match, paper = found.match, found.metadata
        if zotero:
            require_collection(config.zotero)
        if local:
            paper = local.paper
            enrich_journal(paper, client, log)
            if obsidian and paper.doi:
                match = inspect_note(vault, "", paper)
                if match.state == "needs_review":
                    return PipelineResult("", match.state, match, metadata=paper)
        else:
            paper = paper or fetch_metadata(arxiv_id, client)
        workspace = _create_workspace(cache, vault.root, paper.arxiv_id, paper)
        if obsidian and workspace.stat().st_dev != vault.root.stat().st_dev:
            raise ValueError(
                "Set cache_dir outside the vault on the same volume for atomic note export"
            )
        log("读取本地 PDF" if local else f"Downloading {paper.arxiv_id}")
        if local:
            pdf = local.stage(workspace)
        elif zotero:
            pdf = download_for_zotero(paper, workspace, client, log)
        else:
            pdf = download_pdf(paper, workspace, client)
        (workspace / "metadata.json").write_text(paper.model_dump_json(indent=2), encoding="utf-8")
        if zotero and pdf is None:
            registration = _register_source(paper, config, workspace, None, log)
            log(f"{BIBLIOGRAPHY_ONLY}：{registration.uri}")
            return PipelineResult(
                paper.arxiv_id,
                "partial",
                NoteMatch(),
                metadata=paper,
                workspace=workspace,
                zotero_key=registration.key,
                zotero_uri=registration.uri,
            )
        full_text, link_text = extract_text(pdf, require_text=True)
        (workspace / "paper.txt").write_text(full_text, encoding="utf-8")
        registration = None
        if zotero:
            log("登记 Zotero 书目和 PDF")
            registration = _register_source(paper, config, workspace, pdf, log)
            if obsidian:
                match = inspect_note(vault, paper.arxiv_id, paper, registration)
                if match.state in ("available", "needs_review"):
                    state = "reused" if match.state == "available" else match.state
                    return PipelineResult(
                        paper.arxiv_id,
                        state,
                        match,
                        paper,
                        _saved_index(cache, paper.arxiv_id, match, paper),
                        zotero_key=registration.key,
                        zotero_uri=registration.uri,
                    )
        log("Collecting GitHub evidence")
        candidates = extract_github_urls(paper.abstract + "\n" + link_text) or extract_github_urls(
            full_text
        )
        repo = fetch_repo_context(
            candidates, workspace, client, config.github_token.get_secret_value()
        )
    analysis = run_codex(config, workspace, pdf, repo, log, vault=vault)
    result = PipelineResult(
        paper.arxiv_id,
        "generated",
        NoteMatch(
            status="incomplete",
            version=(paper.arxiv_id[len(base_id(paper.arxiv_id)) :] or None)
            if paper.arxiv_id
            else paper.source_id,
        ),
        paper,
        analysis,
        workspace,
    )
    if registration:
        result.zotero_key, result.zotero_uri = registration.key, registration.uri
    if obsidian:
        result.match.path = export_note(
            paper,
            analysis,
            vault,
            workspace / "analysis.md",
            workspace,
            registration=registration,
            expected=match,
        )
        log(f"Obsidian: {result.note_path}")
    log(f"Finished: code_status={analysis.code_status}, hype_flag={analysis.hype_flag}")
    return result
