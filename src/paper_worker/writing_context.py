"""Assemble the target vault's authoring contract for the isolated run."""

import re

from .markdown import BEGIN, END, managed_body
from .vault import Vault


def writing_context(vault: Vault) -> str:
    parts = []
    for path in vault.rules:
        parts.append(path.read_text(encoding="utf-8-sig"))
    template = vault.template.read_text(encoding="utf-8-sig")
    parts.append("## Shared note structure\n" + managed_body(template))
    for path in vault.examples:
        if not path.is_file():
            continue
        example = path.read_text(encoding="utf-8-sig")
        if BEGIN in example or END in example:
            example = managed_body(example)
        else:
            # Examples without ownership markers end at the personal-notes boundary.
            example = re.sub(r"\A---\n.*?\n---(?:\n|$)", "", example, flags=re.S)
            example = re.split(r"(?im)^##\s+Personal Notes\s*$", example, maxsplit=1)[0]
        parts.append(f"## Style example: {path.stem}\n" + example)
    parts.append("Required formatting: " + vault.settings.formatting.model_dump_json())
    return "\n\n".join(parts)
