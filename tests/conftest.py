import io
import shutil
from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from paper_worker.schemas import PaperAnalysis, PaperMetadata

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def paper_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(width=600, height=800)
    page[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject(
                {
                    NameObject("/F1"): DictionaryObject(
                        {
                            NameObject("/Type"): NameObject("/Font"),
                            NameObject("/Subtype"): NameObject("/Type1"),
                            NameObject("/BaseFont"): NameObject("/Helvetica"),
                        }
                    )
                }
            )
        }
    )
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 40 740 Td (Code: https://github.com/example/research) Tj ET")
    page[NameObject("/Contents")] = content
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.fixture
def analysis():
    return PaperAnalysis(
        paper_type="empirical",
        code_status="no_repo",
        hype_flag=False,
        mathematical_content="mathematical",
        hype_reason="",
        non_math_reason="",
    )


@pytest.fixture
def markdown(tmp_path):
    run = tmp_path / "runtime" / "run"
    run.mkdir(parents=True)
    return Path(shutil.copy(FIXTURES / "rich.md", run / "analysis.md"))


@pytest.fixture
def paper():
    return PaperMetadata(
        arxiv_id="1706.03762v1",
        title="Attention: Is All You Need",
        authors=["A. Author"],
        abstract="Abstract",
        published="2017-06-12",
        url="https://arxiv.org/abs/1706.03762v1",
        pdf_url="https://arxiv.org/pdf/1706.03762v1",
    )


@pytest.fixture
def athena_vault(tmp_path):
    vault = tmp_path / "Athena"
    shutil.copytree(Path(__file__).parent / "fixtures/athena", vault)
    shutil.copy(FIXTURES.parents[1] / "examples/athena/.paper-worker.toml", vault)
    for name in (
        "AGENTS.md",
        ".agents/skills/paper-analysis/SKILL.md",
        ".agents/skills/paper-analysis/references/analysis-spec.md",
    ):
        path = vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"Writing instructions from {name}", encoding="utf-8")
    return vault
