# Verification record

## Standalone arXiv fetch

2026-12-13: A separate process called the installed `paper-worker fetch 1706.03762v1 --json` against live arXiv with an empty temporary configuration directory. The caller parsed stdout, opened all three reported paths, checked the metadata revision and PDF signature, and read 37,158 characters of page-numbered text for *Attention Is All You Need*. Integration with the Literature Review tool itself is pending.

The full Windows test suite passed (62 tests), along with Ruff lint and format checks. Offline fetch cases cover an unversioned URL resolving to a pinned PDF, a version mismatch, missing metadata, a missing revision, a failed PDF download and a blank PDF.

## v0.2 P0

2026-12-11: 54 tests passed on Windows with Python 3.13. Ruff lint and format checks and `pip check` passed. The isolated build produced a 0.2.0 sdist and wheel, including the example vault manifest.

Windows, Python 3.13. The pure-Python suite covers the native Markdown file boundary, UTF-8 and Windows line endings, semantic formatting checks and one repair attempt. It also covers the portable manifest, runtime paths, read-only discovery, pre-download reuse of reviewed and unreviewed notes, concurrent commits, the JSON CLI and existing integrations. The tests use controlled substitutes for service calls and scientific authoring.

A read-only lookup in Athena classified the existing Funnel v3 note as an invalid draft, reporting both missing math and missing admonitions. A lookup for the Attention arXiv revision returned `needs_review` and identified the stored proceedings PDF as a different source version. The installed Codex CLI accepted the generated command options. The checks did not regenerate either paper or visually inspect the Obsidian plugin.

## v0.1 historical record

Windows, Python 3.13, 2026-11-26.

| Component | Evidence |
| --- | --- |
| Automated regression suite | 35 tests passed, including a generated PDF, mocked HTTP and Codex integration, Zotero deduplication, Athena export, GUI and queue tests. |
| Code and package checks | Ruff lint and format checks passed. Pip reported consistent dependencies. The isolated build produced an sdist and a wheel. |
| arXiv | The live Attention Is All You Need run downloaded the PDF and produced page-numbered text. Poppler rendered six physical pages for visual analysis. |
| GitHub | With anonymous REST quota exhausted, the live run retrieved Tensor2Tensor source excerpts from the public archive at commit bafdc1b67730430d38d6ab802cbd51f9d053ba2e. Issue titles were unavailable. |
| Zotero | The local API returned an existing personal-library item for the live paper. This exercised reuse without a Web API key. Automated tests cover creation. |
| Athena | The exporter uses the vault's shared template and update helper. Regression tests cover preservation of personal content and existing-note protections. |
| Supabase | The queue tests exercise the SDK against mock HTTP, including conditional claims and finalization. No cloud instance was used. |
| CI | A GitHub Actions workflow is included. Cross-platform CI awaits publication. |
