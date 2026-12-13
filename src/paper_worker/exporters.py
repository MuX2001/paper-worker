from .config import ZoteroConfig
from .schemas import PaperAnalysis, PaperMetadata


def export_zotero(
    paper: PaperMetadata, analysis: PaperAnalysis, config: ZoteroConfig, client=None
) -> str:
    """Compatibility wrapper; analysis is intentionally not sent to Zotero."""
    from .zotero_sync import _register_web, register_paper

    if client is not None:
        return _register_web(paper, config, lambda text: None, client=client).key
    return register_paper(paper, config).key
