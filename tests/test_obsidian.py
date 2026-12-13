import json
from pathlib import Path

import pytest

from paper_worker.markdown import BEGIN, END, DraftError, check_body, managed_body
from paper_worker.obsidian import NoteConflict, export_note, frontmatter, inspect_note
from paper_worker.vault import Formatting, Vault
from paper_worker.writing_context import writing_context


def test_bare_vault(tmp_path, paper, analysis, markdown):
    root = tmp_path / "Research"
    root.mkdir()
    vault = Vault(root)
    path = export_note(paper, analysis, vault, markdown, markdown.parent)
    assert path == root / "papers/Attention_ Is All You Need.md"
    assert "Literature MOC" not in path.read_text(encoding="utf-8")
    assert "## Shared note structure" in writing_context(vault)
    assert [f for f in root.rglob("*") if f.is_file()] == [path]
    assert managed_body(path.read_text(encoding="utf-8")).removeprefix("\n") == markdown.read_text(
        encoding="utf-8"
    )


def test_manifest_and_protected_update(athena_vault, paper, analysis, markdown):
    vault = Vault(athena_vault)
    assert vault.template == athena_vault / "_template/_template_paper.md"
    assert vault.settings.formatting.require_math and vault.settings.formatting.require_admonition
    assert vault.examples == [athena_vault / "notes-literature/papers/Attention Is All You Need.md"]
    assert "Writing instructions from AGENTS.md" in writing_context(vault)
    sample = vault.examples[0]
    sample.parent.mkdir(parents=True)
    sample.write_text(
        f"private bibliography\n{BEGIN}\nStyle sample\n{END}\nPersonal secret", encoding="utf-8"
    )
    context = writing_context(vault)
    assert (
        "Style sample" in context
        and "Personal secret" not in context
        and "private bibliography" not in context
    )
    analysis.paper_type = "survey"
    path = export_note(paper, analysis, vault, markdown, markdown.parent)
    assert path.parent == athena_vault / "notes-literature/surveys"
    moved = path.rename(path.with_name("My existing filename.md"))
    raw = (
        moved.read_bytes()
        .replace(b"status: unread", b"status: reading")
        .replace(b"topics: []", b"topics: [robotics]\naliases: [mine]\nunknown: keep")
    )
    raw += b"Personal text stays byte-for-byte.\n"
    raw = b"\xef\xbb\xbf" + raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    moved.write_bytes(raw)
    markdown.write_bytes(markdown.read_bytes() + b"Hard break  \n  Indented line  \n")
    expected = inspect_note(vault, paper.arxiv_id, paper)
    assert expected.state == "available"
    assert (
        export_note(paper, analysis, vault, markdown, markdown.parent, expected=expected) == moved
    )
    updated = moved.read_bytes()
    assert updated.startswith(b"\xef\xbb\xbf")
    assert updated.split(END.encode())[1] == raw.split(END.encode())[1]
    assert b"Hard break  \r\n  Indented line  \r\n" in updated
    assert any(p.read_bytes() == raw for p in markdown.parent.glob("commit-*/note-before.md"))
    meta = frontmatter(updated)
    assert (meta["status"], meta["unknown"], meta["topics"], meta["aliases"]) == (
        "reading",
        "keep",
        ["robotics"],
        ["mine"],
    )
    with pytest.raises(NoteConflict, match="changed after snapshot"):
        export_note(paper, analysis, vault, markdown, markdown.parent, expected=expected)


def test_legacy_duplicate_and_reviewed(athena_vault, paper, analysis, markdown):
    vault = Vault(athena_vault)
    legacy = athena_vault / "legacy.md"
    raw = b"---\narxiv_id: '1706.03762'\n---\n# Personal legacy note\n"
    legacy.write_bytes(raw)
    with pytest.raises(NoteConflict, match="migration"):
        export_note(paper, analysis, vault, markdown, markdown.parent)
    assert legacy.read_bytes() == raw
    other = athena_vault / "second.md"
    other.write_bytes(raw)
    with pytest.raises(NoteConflict, match="Multiple notes"):
        inspect_note(vault, paper.arxiv_id)
    other.unlink()
    legacy.unlink()
    path = export_note(paper, analysis, vault, markdown, markdown.parent)
    raw = path.read_bytes().replace(b"analysis_status: incomplete", b"analysis_status: complete")
    path.write_bytes(raw)
    with pytest.raises(NoteConflict, match="reviewed replacement"):
        export_note(paper, analysis, vault, markdown, markdown.parent)
    assert inspect_note(vault, "1706.03762v2").state == "needs_review"
    assert path.read_bytes() == raw


@pytest.mark.parametrize(
    "relative", ["../outside", "/outside", "C:/outside", r"C:relative", r"\\server\share"]
)
def test_manifest_paths(tmp_path, relative):
    (tmp_path / ".paper-worker.toml").write_text(
        "papers = " + json.dumps(relative), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="papers"):
        Vault(tmp_path)


def test_missing_example_and_required_rule(tmp_path):
    manifest = tmp_path / ".paper-worker.toml"
    manifest.write_text('examples = ["absent.md"]', encoding="utf-8")
    assert "## Shared note structure" in writing_context(Vault(tmp_path))
    manifest.write_text('rules = ["absent.md"]', encoding="utf-8")
    with pytest.raises(ValueError, match="Missing rules"):
        Vault(tmp_path)


@pytest.mark.parametrize("body", ["# Heading", "## Personal Notes", BEGIN, "tags:: example"])
def test_disallowed_content(body):
    with pytest.raises(DraftError):
        check_body("## Overview\n\nText.\n\n## Paper Analysis\n\n" + body, Formatting())


def test_format_gate_and_explicit_bypass():
    flat = (Path(__file__).parent / "fixtures/flattened.md").read_text(encoding="utf-8")
    rules = Formatting(require_math=True, require_admonition=True)
    fake = "\n\n````md\n```ad-def\n$$x$$\n> [!note]\n```\n````\n\nCosts $5 and $8. The literal is `$x$`."
    with pytest.raises(
        DraftError, match="Missing mathematical notation.*Missing semantic admonition"
    ):
        check_body(flat + fake, rules)
    reason = "Historical interview with no mathematical model"
    check_body(flat + f"\n\n<!-- non-mathematical: {reason} -->", rules, reason)
    with pytest.raises(DraftError):
        check_body(flat, rules, reason)
    check_body(flat + "\n\n> [!note] Model\n> Given $x$.", rules)
    with pytest.raises(DraftError, match="Overview"):
        check_body("text only", rules, "Non-mathematical case study")


def test_links_and_literal_headings(athena_vault, paper, analysis, markdown):
    from paper_worker.zotero_sync import ZoteroRegistration

    text = "```md\n## Overview\n```\n\n" + markdown.read_text(encoding="utf-8")
    markdown.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    reg = ZoteroRegistration("users/1", "EXAMPLE1", "zotero://select/library/items/EXAMPLE1")
    path = export_note(
        paper, analysis, Vault(athena_vault), markdown, markdown.parent, registration=reg
    )
    saved = path.read_text(encoding="utf-8-sig")
    assert "```md\n## Overview\n```" in saved
    assert "## Overview\n\n[Open in Zotero](" + reg.uri in saved
    assert frontmatter(path.read_bytes())["zotero_key"] == reg.key


def test_concurrent_missing_snapshots_only_create_once(tmp_path, paper, analysis, markdown):
    import shutil
    from concurrent.futures import ThreadPoolExecutor

    from paper_worker.obsidian import NoteMatch

    root = tmp_path / "vault"
    root.mkdir()
    vault = Vault(root)

    def write(i):
        stage = markdown.parent.parent / str(i)
        stage.mkdir()
        md = Path(shutil.copy(markdown, stage / "analysis.md"))
        try:
            export_note(paper, analysis, vault, md, stage, expected=NoteMatch())
            return "created"
        except NoteConflict:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(write, range(2))) == ["conflict", "created"]
    assert len(list(root.rglob("*.md"))) == 1
    assert inspect_note(vault, paper.arxiv_id).state == "available"


def test_bypass_keeps_structural_checks(analysis):
    from paper_worker.schemas import PaperAnalysis

    with pytest.raises(ValueError, match="non_math_reason"):
        PaperAnalysis.model_validate(
            {**analysis.model_dump(), "mathematical_content": "non_mathematical"}
        )
    with pytest.raises(DraftError):
        check_body(
            "## Overview\n\n[Open in Zotero](url)\n\n## Paper Analysis\n",
            Formatting(),
            "Oral history",
        )


def test_pinned_candidate_is_the_source_of_final_markdown(
    tmp_path, paper, analysis, markdown, monkeypatch
):
    import os

    import paper_worker.obsidian as store
    from paper_worker.markdown import managed_body

    root = tmp_path / "bare"
    root.mkdir()
    captures = []
    method = "rename" if os.name == "nt" else "link"
    commit = getattr(store.os, method)

    def observe(src, dst, *args, **kwargs):
        captures.append(Path(src).read_bytes())
        return commit(src, dst, *args, **kwargs)

    monkeypatch.setattr(store.os, method, observe)
    path = export_note(paper, analysis, Vault(root), markdown, markdown.parent)
    assert captures == [path.read_bytes()]
    assert managed_body(captures[0].decode("utf-8")).replace("\r\n", "\n").removeprefix(
        "\n"
    ) == markdown.read_text(encoding="utf-8")


def test_non_math_exemption_survives_sync_and_original_vault_validation(
    athena_vault, paper, analysis, markdown
):
    import subprocess
    import sys

    vault = Vault(athena_vault)
    path = export_note(paper, analysis, vault, markdown, markdown.parent)
    before = markdown.parent / "before.md"
    before.write_bytes(path.read_bytes())
    reason = "This oral history reports interviews without a mathematical model."
    analysis.mathematical_content = "non_mathematical"
    analysis.non_math_reason = reason
    text = f"## Overview\n\nA study of interviews.\n\n## Paper Analysis\n\nParticipants describe the development of the field.\n\n<!-- non-mathematical: {reason} -->\n"
    markdown.write_text(text, encoding="utf-8")
    export_note(paper, analysis, vault, markdown, markdown.parent)
    assert "analysis_index" not in frontmatter(path.read_bytes())
    assert inspect_note(Vault(athena_vault), paper.arxiv_id).state == "available"
    legacy_validator = athena_vault / "__resource/paper-workflow/validate.py"
    check = subprocess.run(
        [sys.executable, "-B", str(legacy_validator), str(path), "--before", str(before)],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert check.returncode == 0, check.stdout
