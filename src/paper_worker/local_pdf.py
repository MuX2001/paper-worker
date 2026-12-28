"""Local paper input. Only a detected publication DOI is sent to Crossref."""

import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import httpx
from pypdf import PdfReader

from .schemas import PaperMetadata


@dataclass
class LocalPDF:
    paper: PaperMetadata
    content: bytes

    def stage(self, workspace: Path) -> Path:
        path = workspace / "paper.pdf"
        path.write_bytes(self.content)
        return path


def _doi(info: dict, first_page: str) -> str:
    # Do not turn a DOI in references or a list of cited works into the article's identity.
    doi = r"(10\.\d{4,9}/[-._;()/:A-Z0-9]+)"
    for field in ("/doi", "/DOI", "/Subject"):
        match = re.fullmatch(
            r"(?:https?://(?:dx\.)?doi.org/|doi:\s*)?" + doi, str(info.get(field, "")).strip(), re.I
        )
        if match:
            return match[1].rstrip(".,;").lower()
    front = re.split(r"(?im)^\s*(?:references|bibliography)\s*$", first_page)[0]
    matches = re.findall(
        r"(?:\bdoi\s*[:：]\s*|(?:https?://)?(?:dx\.)?doi\.org/|digital object identifier\s+)" + doi,
        front,
        re.I,
    )
    ids = {m.rstrip(".,;").lower() for m in matches}
    return ids.pop() if len(ids) == 1 else ""


def _front_page(page) -> tuple[str, str]:
    # Common journal exports have no /Title. Prefer a prominent heading to "paper.pdf".
    headings = []

    def visit(text, cm, tm, font, size):
        points = round(abs(size * cm[0] * tm[0]), 1)
        if text.strip() and points >= 14 and len(headings) < 16:
            headings.append((points, text.strip()))

    text = page.extract_text(visitor_text=visit) or ""
    largest = max((size for size, _ in headings), default=0)
    candidate = " ".join(part for size, part in headings if size == largest)
    title = " ".join(candidate.split())
    return text, title if 8 <= len(title) <= 320 else ""


def read_local_pdf(value: str) -> LocalPDF | None:
    name = str(value).strip().strip('"')
    if name.lower().startswith(("http://", "https://")) or not name.lower().endswith(".pdf"):
        return None
    path = Path(name).expanduser()
    if not path.is_file():
        # Preserve bare arXiv inputs like 1706.03762.pdf.
        if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?\.pdf", name):
            return None
        raise ValueError(f"PDF 文件不存在：{path}")
    content = path.read_bytes()
    if b"%PDF-" not in content[:1024]:
        raise ValueError("所选文件不是有效的 PDF")
    try:
        reader = PdfReader(io.BytesIO(content))
        info = reader.metadata or {}
        first, heading = _front_page(reader.pages[0])
    except Exception as exc:
        raise ValueError("无法读取 PDF，请检查文件是否损坏或受密码保护") from exc
    title = " ".join(str(info.get("/Title") or "").split())
    if title.casefold() in {"", "untitled", "unknown", "untitled document"}:
        title = heading or path.stem
    authors = [a.strip() for a in str(info.get("/Author") or "").split(";") if a.strip()]
    digest = hashlib.sha256(content).hexdigest()
    doi = _doi(info, first)
    paper = PaperMetadata(
        arxiv_id="",
        source_sha256=digest,
        title=title,
        authors=authors,
        abstract="",
        published="",
        doi=doi,
        url=f"https://doi.org/{doi}" if doi else "",
        pdf_url=f"urn:sha256:{digest}",
    )
    return LocalPDF(paper, content)


def enrich_journal(paper: PaperMetadata, client: httpx.Client, log=print) -> None:
    if not paper.doi:
        return
    log(f"Crossref · {paper.doi}")
    try:
        response = client.get(
            "https://api.crossref.org/works/" + quote(paper.doi, safe="/"), timeout=10
        )
        response.raise_for_status()
        data = response.json()["message"]
        if data["DOI"].casefold() != paper.doi.casefold():
            raise ValueError("Crossref DOI mismatch")
        title = " ".join(data["title"][0].split())
        authors = [
            author.get("name")
            or " ".join(filter(None, (author.get("given"), author.get("family"))))
            for author in data.get("author", [])
        ]
        published = data.get("published") or data.get("issued") or {}
        parts = published.get("date-parts", [[]])[0]
        date = "-".join(f"{n:02d}" for n in parts if n)
        venue = (data.get("container-title") or [""])[0]
    except (httpx.HTTPError, KeyError, TypeError, ValueError, IndexError, AttributeError):
        log("Crossref 未返回可核对的书目信息，沿用 PDF 属性")
        return
    paper.title = title or paper.title
    paper.authors = [a for a in authors if a] or paper.authors
    paper.published = date if re.match(r"^\d{4}\b", date) else ""
    paper.venue = venue or ""
