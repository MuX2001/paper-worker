"""Replace a managed analysis with optimistic locking and protected-content validation."""

import re

import yaml

from .validate import BEGIN, END, MUTABLE, validate


def render_update(original, body, fields):
    text = original.decode("utf-8-sig")
    if set(fields) - MUTABLE:
        raise ValueError("Refusing human-owned or unknown metadata fields")
    if BEGIN in body or END in body:
        raise ValueError("Supply the region content without ownership markers")
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise ValueError("Legacy adoption requires a separate reviewed migration")
    header = re.match(r"\A---\r?\n(.*?)\r?\n---\r?\n", text, re.S)
    if not header:
        raise ValueError("Missing frontmatter")
    nl = "\r\n" if "\r\n" in text else "\n"
    raw = header[1].replace("\r\n", "\n") + "\n"
    for key, value in fields.items():
        entry = yaml.safe_dump({key: value}, allow_unicode=True, sort_keys=False).rstrip() + "\n"
        pattern = re.compile(
            r"^" + re.escape(key) + r":[^\n]*(?:\n(?![^\s#][^\n]*:)[^\n]*)*\n?", re.M
        )
        matches = list(pattern.finditer(raw))
        if len(matches) > 1:
            raise ValueError("Duplicate metadata field: " + key)
        if matches:
            m = matches[0]
            raw = raw[: m.start()] + entry + raw[m.end() :]
        else:
            raw += entry
    text = "---" + nl + raw.replace("\n", nl) + "---" + nl + text[header.end() :]
    prefix, rest = text.split(BEGIN)
    _, suffix = rest.split(END)
    candidate = (
        prefix
        + BEGIN
        + nl
        + body.replace("\r\n", "\n").replace("\n", nl)
        + ("" if body.endswith("\n") else nl)
        + END
        + suffix
    )
    errors = validate(candidate, original.decode("utf-8-sig"))
    if errors:
        raise ValueError("; ".join(errors))
    bom = b"\xef\xbb\xbf" if original.startswith(b"\xef\xbb\xbf") else b""
    return bom + candidate.encode("utf-8")
