"""Find papers across the vault and commit validated Markdown from local staging."""

import errno
import hashlib
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import yaml
from filelock import FileLock

from .arxiv_client import base_id, normalize_arxiv_id
from .defaults.update_analysis import render_update
from .defaults.validate import validate
from .markdown import check_body, managed_body
from .schemas import PaperAnalysis, PaperMetadata
from .vault import Vault, outside_vault


class NoteConflict(ValueError):
    pass


def frontmatter(raw: bytes) -> dict:
    match = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", raw.decode("utf-8-sig"), re.S)
    if not match:
        return {}
    data = yaml.safe_load(match[1])
    if not isinstance(data, dict):
        raise NoteConflict("Paper frontmatter must be a mapping")
    return data


def normalized(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", str(value)).casefold() if c.isalnum())


def normalized_doi(value: str) -> str:
    return re.sub(
        r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", str(value).strip(), flags=re.I
    ).casefold()


def _note_paths(root: Path):
    for directory, folders, names in os.walk(root):
        parent = Path(directory)
        # Prune hidden trees and directory links before descending (including junctions).
        folders[:] = [
            name
            for name in folders
            if not name.startswith(".") and (parent / name).resolve() == parent / name
        ]
        for name in names:
            if not name.startswith(".") and name.lower().endswith(".md"):
                path = parent / name
                if path.resolve() == path:
                    yield path


def find_existing(
    vault: Vault, arxiv_id: str, paper: PaperMetadata | None = None, registration=None
) -> Path | None:
    candidates = []
    digest = paper.source_sha256 if paper and not arxiv_id else ""
    identity = digest or base_id(arxiv_id)
    root = vault.root
    for path in _note_paths(root):
        if path == vault.template or path in vault.rules:
            continue
        raw = path.read_bytes()
        try:
            meta = frontmatter(raw)
        except (ValueError, yaml.YAMLError) as exc:
            content = raw.decode("utf-8-sig", errors="replace")
            if identity in content or (paper and normalized(paper.title) in normalized(content)):
                raise NoteConflict(
                    f"Potential matching note has invalid metadata; review {path}"
                ) from exc
            continue
        matched = bool(digest and meta.get("analysis_source_sha256") == digest)
        if arxiv_id and meta.get("arxiv_id"):
            try:
                matched = base_id(str(meta["arxiv_id"])) == base_id(arxiv_id)
            except ValueError:
                pass
        if paper and paper.doi and meta.get("doi"):
            doi_match = normalized_doi(meta["doi"]) == normalized_doi(paper.doi)
            if matched and not doi_match:
                raise NoteConflict(f"Conflicting DOI/arXiv identity: {path}")
            if doi_match and arxiv_id and meta.get("arxiv_id") and not matched:
                raise NoteConflict(f"Conflicting DOI/arXiv identity: {path}")
            matched = matched or doi_match
        if (
            registration
            and meta.get("zotero_library") == registration.library
            and meta.get("zotero_key") == registration.key
        ):
            if (arxiv_id and meta.get("arxiv_id") and not matched) or (
                paper
                and paper.doi
                and meta.get("doi")
                and normalized_doi(paper.doi) != normalized_doi(meta["doi"])
            ):
                raise NoteConflict(f"Zotero association conflicts with paper identity: {path}")
            matched = True
        title_match = (
            paper is not None
            and bool(meta.get("title"))
            and normalized(meta["title"]) == normalized(paper.title)
        )
        if title_match and not matched:
            authors = meta.get("authors") or []
            if isinstance(authors, str):
                authors = [authors]
            if (
                not paper.published
                or str(meta.get("year", "")) != paper.published[:4]
                or not ({normalized(a) for a in authors} & {normalized(a) for a in paper.authors})
            ):
                raise NoteConflict(f"Title match needs author/year identity review: {path}")
            if meta.get("arxiv_id") or (paper.doi and meta.get("doi")):
                raise NoteConflict(f"Title matches but stable identifiers conflict: {path}")
            matched = True
        if matched:
            candidates.append(path)
    if len(candidates) > 1:
        raise NoteConflict(
            "Multiple notes match this paper; resolve identity before writing: "
            + ", ".join(map(str, candidates))
        )
    return candidates[0] if candidates else None


@dataclass
class NoteMatch:
    state: str = "missing"
    path: Path | None = None
    digest: str | None = None
    status: str | None = None
    version: str | None = None
    detail: str | None = None
    body_digest: str | None = None


def inspect_note(
    vault: Vault, arxiv_id: str, paper: PaperMetadata | None = None, registration=None
) -> NoteMatch:
    path = find_existing(vault, arxiv_id, paper, registration)
    if path is None:
        return NoteMatch()
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig")
    meta = frontmatter(raw)
    if (
        registration
        and meta.get("zotero_key")
        and (
            meta["zotero_key"] != registration.key
            or meta.get("zotero_library") != registration.library
        )
    ):
        raise NoteConflict(f"Existing Zotero association differs: {path}")
    status = meta.get("analysis_status")
    revision = str(meta.get("analysis_version") or "")
    result = NoteMatch("invalid", path, hashlib.sha256(raw).hexdigest(), status, revision)
    try:
        body = managed_body(text)
    except ValueError as exc:
        result.state, result.detail = "needs_review", str(exc)
        return result
    local = bool(paper and paper.source_sha256 and not arxiv_id)
    if local and (
        meta.get("arxiv_id") or meta.get("analysis_source_sha256") != paper.source_sha256
    ):
        result.state, result.detail = (
            "needs_review",
            "已有同名或同 DOI 笔记，但 PDF 来源不同，请核对版本",
        )
        return result
    if not local and revision.startswith("sha256:"):
        result.state, result.detail = "needs_review", "已有本地 PDF 分析，请核对版本"
        return result
    requested = "" if local else arxiv_id[len(base_id(arxiv_id)) :]
    if (
        re.fullmatch(r"v[1-9]\d*", revision)
        and requested
        and int(requested[1:]) < int(revision[1:])
    ):
        result.state, result.detail = (
            "needs_review",
            "Requested revision predates the existing analysis",
        )
        return result
    try:
        if status not in ("complete", "incomplete"):
            raise ValueError("Existing analysis is pending")
        source = str(meta.get("analysis_source", ""))
        if local:
            if revision != paper.source_id or source != paper.pdf_url:
                raise ValueError("PDF source or version mismatch")
        elif not re.fullmatch(r"v[1-9]\d*", revision) or base_id(arxiv_id) + revision != arxiv_id:
            raise ValueError("Different or unresolved source revision")
        elif normalize_arxiv_id(source) != arxiv_id:
            raise ValueError("Source does not identify the requested arXiv revision")
        check_body(body, vault.settings.formatting)
        result.body_digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        issues = validate(text)
        if issues:
            raise ValueError("; ".join(issues))
    except ValueError as exc:
        result.detail = str(exc)
        if status == "complete":
            result.state = "needs_review"
        return result
    result.state = "available"
    return result


def export_note(
    paper: PaperMetadata,
    analysis: PaperAnalysis,
    vault: Vault,
    markdown: Path,
    workspace: Path,
    *,
    registration=None,
    expected: NoteMatch | None = None,
) -> Path:
    outside_vault(workspace, vault.root)
    outside_vault(markdown, vault.root)
    if not vault.root.is_dir():
        raise ValueError(f"Choose an existing Obsidian vault directory: {vault.root}")
    workspace.mkdir(parents=True, exist_ok=True)
    body = markdown.read_bytes().decode("utf-8-sig")
    overview_end = check_body(body, vault.settings.formatting, analysis.non_math_reason)
    # Serialize commits from runs sharing the local worker installation.
    lock_id = hashlib.sha256(os.fsencode(os.path.normcase(str(vault.root)))).hexdigest()[:24]
    lock_root = workspace.parent
    outside_vault(lock_root, vault.root)
    with FileLock(lock_root / f".{lock_id}.lock", timeout=30):
        current = inspect_note(vault, paper.arxiv_id, paper, registration)
        if expected and (current.path, current.digest) != (expected.path, expected.digest):
            raise NoteConflict("Note changed after snapshot; re-read before updating")
        if current.state == "needs_review" or current.status == "complete":
            raise NoteConflict(
                current.detail or "Existing complete analysis requires reviewed replacement"
            )
        original = (current.path or vault.template).read_bytes()
        if current.digest and hashlib.sha256(original).hexdigest() != current.digest:
            raise NoteConflict("Note changed after snapshot")
        meta = frontmatter(original)
        fields = {
            "title": paper.title,
            "authors": paper.authors,
            "year": int(paper.published[:4]) if paper.published[:4].isdigit() else None,
            "arxiv_id": base_id(paper.arxiv_id) if paper.arxiv_id else "",
            "url": paper.url,
            "analysis_status": "incomplete",
            "analysis_source": paper.pdf_url,
            "analysis_version": (
                paper.arxiv_id[len(base_id(paper.arxiv_id)) :] or "unresolved arXiv revision"
            )
            if paper.arxiv_id
            else paper.source_id,
            "analysis_date": datetime.now().astimezone().date().isoformat(),
            "analysis_spec": str(meta.get("analysis_spec") or "1.1"),
        }
        if paper.venue:
            fields["venue"] = paper.venue
        if paper.source_sha256:
            fields["analysis_source_sha256"] = paper.source_sha256
        if meta.get("zotero_attachment_key") and not getattr(registration, "attachment_key", None):
            fields.update(attachment_status="pending", zotero_attachment_key="")
            if not paper.source_sha256:
                fields["analysis_source_sha256"] = ""
        if paper.doi:
            fields["doi"] = paper.doi
        if registration:
            fields.update(registration.note_fields())
        uri = fields.get("zotero_uri") or meta.get("zotero_uri")
        if uri:
            lines = body.splitlines(keepends=True)
            lines.insert(overview_end, f"\n[Open in Zotero]({uri})\n")
            body = "".join(lines)
        # A fresh staging directory avoids following files left behind by the writer.
        stage = Path(tempfile.mkdtemp(prefix="commit-", dir=workspace))
        (stage / "note-before.md").write_bytes(original)
        template = original
        if current.path is None and analysis.paper_type == "survey":
            template = re.sub(
                rb"(?m)^resource_type: paper(\r?)$", rb"resource_type: survey\1", template
            )
        candidate = stage / "note-candidate.md"
        content = render_update(template, body, fields)
        candidate.write_bytes(content)
        region = managed_body(content.decode("utf-8-sig"))
        (stage / "body.sha256").write_text(
            hashlib.sha256(region.encode("utf-8")).hexdigest(), encoding="ascii"
        )
        if current.path:
            shutil.copymode(current.path, candidate)
            if current.path.resolve() != current.path or current.path.read_bytes() != original:
                raise NoteConflict("Concurrent edit detected before commit")
            try:
                os.replace(candidate, current.path)
            except OSError as exc:
                if exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17:
                    raise ValueError(
                        "Set cache_dir outside the vault on the same volume for atomic note updates"
                    ) from exc
                raise
            return current.path
        folder = vault.surveys if analysis.paper_type == "survey" else vault.papers
        if not folder.resolve().is_relative_to(vault.root):
            raise ValueError("Destination escaped the vault")
        folder.mkdir(parents=True, exist_ok=True)
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", paper.title).strip(" .")[:130]
        if not name or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", name):
            name = "Paper-" + (
                base_id(paper.arxiv_id).replace("/", "_")
                if paper.arxiv_id
                else paper.source_sha256[:16]
            )
        destination = folder / (name + ".md")
        try:
            if sys.platform == "win32":
                os.rename(candidate, destination)  # Windows refuses an existing destination.
            else:
                os.link(candidate, destination)
                candidate.unlink()  # Do not leave a writable hard link in the cache.
        except FileExistsError as exc:
            raise NoteConflict(f"An unrelated note already occupies {destination}") from exc
        except OSError as exc:
            if exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17:
                raise ValueError(
                    "Set cache_dir outside the vault on the same volume for atomic note creation"
                ) from exc
            raise
        return destination
