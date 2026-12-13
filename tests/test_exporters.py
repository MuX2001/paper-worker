from unittest.mock import Mock

import yaml

from paper_worker.config import ZoteroConfig
from paper_worker.exporters import export_zotero
from paper_worker.obsidian import export_note
from paper_worker.vault import Vault


def test_note(athena_vault, paper, analysis, markdown):
    path = export_note(paper, analysis, Vault(athena_vault), markdown, markdown.parent)
    text = path.read_text(encoding="utf-8")
    metadata = yaml.safe_load(text.split("---", 2)[1])
    assert metadata["arxiv_id"] == "1706.03762"
    assert metadata["analysis_status"] == "incomplete"
    assert metadata["status"] == "unread"
    assert "tags" not in metadata
    assert metadata["analysis_version"] == "v1"
    assert path.parent == athena_vault / "notes-literature/papers"
    assert r"\mathcal" in text
    paper.arxiv_id = "1706.03762v2"
    paper.pdf_url = paper.pdf_url.replace("v1", "v2")
    assert export_note(paper, analysis, Vault(athena_vault), markdown, markdown.parent) == path
    assert len(list(path.parent.glob("*.md"))) == 1


def test_zotero_create_and_duplicate(paper, analysis):
    client = Mock()
    client.everything.return_value = []
    client.item_template.return_value = {}
    client.create_items.return_value = {"success": {"0": "ITEM123"}, "failed": {}}
    client.item.return_value = {"key": "ITEM123", "data": {"title": paper.title}}
    config = ZoteroConfig(library_id="123", api_key="secret")
    assert export_zotero(paper, analysis, config, client) == "ITEM123"
    payload = client.create_items.call_args.args[0][0]
    assert payload["tags"] == []
    assert payload["extra"] == "arXiv: 1706.03762"
    client.reset_mock()
    client.everything.return_value = [{"key": "EXISTING", "data": {"extra": "arXiv: 1706.03762v3"}}]
    assert export_zotero(paper, analysis, config, client) == "EXISTING"
    client.create_items.assert_not_called()
