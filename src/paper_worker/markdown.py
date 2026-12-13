"""Validate the managed Markdown without reserializing it."""

import re

from markdown_it import MarkdownIt

from .vault import Formatting

BEGIN = "<!-- paper-analysis:begin -->"
END = "<!-- paper-analysis:end -->"


class DraftError(ValueError):
    pass


def managed_body(note: str) -> str:
    if note.count(BEGIN) != 1 or note.count(END) != 1 or note.index(END) < note.index(BEGIN):
        raise ValueError("Legacy or malformed note needs reviewed migration")
    return note.split(BEGIN, 1)[1].split(END, 1)[0]


def check_body(body: str, formatting: Formatting, non_math_reason: str | None = None) -> int:
    """Check the managed region and return the line after the Overview heading."""
    body = body.replace("\r\n", "\n")
    parser = MarkdownIt("commonmark")
    headings = []
    overview_end = 0
    errors = []
    has_math = has_admonition = False
    reasons = []
    section = ""
    populated = set()
    if "<!-- paper-analysis:" in body or body.lstrip().startswith("---\n"):
        errors.append("Remove frontmatter and ownership markers from analysis.md")

    def inspect(source, *, top_level):
        nonlocal has_math, has_admonition, overview_end, section
        # Mask escaped dollars before Markdown unescapes inline text.
        tokens = parser.parse(source.replace(r"\$", "＄"))
        lines = source.splitlines()
        quote_depth = 0
        for i, token in enumerate(tokens):
            if token.type == "blockquote_open":
                quote_depth += 1
            elif token.type == "blockquote_close":
                quote_depth -= 1
            elif token.type == "html_block" and top_level and token.level == 0:
                exemption = re.fullmatch(
                    r"<!-- non-mathematical: ([^\r\n]+?) -->", token.content.strip()
                )
                if exemption:
                    reasons.append(exemption[1].strip())
            elif token.type == "heading_open" and top_level and token.level == 0:
                title = tokens[i + 1].content.strip()
                if token.tag == "h2" and token.markup == "##":
                    headings.append(title)
                    section = title
                    if title == "Overview":
                        overview_end = token.map[1]
                if token.tag == "h1" or title == "Personal Notes":
                    errors.append(f"Unexpected heading on line {token.map[0] + 1}: {title}")
            elif token.type == "fence" and re.fullmatch(r"ad-[\w-]+", token.info.strip()):
                last = lines[token.map[1] - 1].strip().lstrip("> ").strip()
                if not re.fullmatch(
                    re.escape(token.markup[0]) + "{" + str(len(token.markup)) + ",}", last
                ):
                    errors.append(
                        f"Close the {token.info.strip()} fence on line {token.map[0] + 1}"
                    )
                has_admonition = bool(token.content.strip()) or has_admonition
                inspect(token.content, top_level=False)
            elif token.type == "inline" and tokens[i - 1].type != "heading_open":
                visible = "".join(
                    child.content if child.type == "text" else "\n" for child in token.children
                )
                if visible.strip() and visible.strip() != "Open in Zotero":
                    populated.add(section)
                if quote_depth and re.match(r"^\[![\w-]+\]", token.content):
                    has_admonition = True
                display = re.search(r"\$\$(?=\s*[^$\s])[^$]+?\$\$", visible)
                inline = re.search(r"(?<!\$)\$(?![\s$])[^$\n]*?(?<!\s)\$(?!\$)", visible)
                has_math |= bool(display or inline)
                if re.search(r"(?m)^tags?::", visible):
                    errors.append("Remove inline tags from the managed body")

    inspect(body, top_level=True)
    if (
        not {"Overview", "Paper Analysis"}.issubset(populated)
        or headings.count("Overview") != 1
        or headings.count("Paper Analysis") != 1
    ):
        errors.append("Include substantive text and exactly one ## Overview and ## Paper Analysis")
    elif headings.index("Overview") > headings.index("Paper Analysis"):
        errors.append("Place ## Overview before ## Paper Analysis")
    if len(reasons) > 1 or (reasons and not reasons[0]):
        errors.append("Use a single non-mathematical marker with a specific reason")
    reason = reasons[0] if reasons else ""
    if non_math_reason is not None and non_math_reason.strip() != reason:
        errors.append(
            "For a non-mathematical paper put <!-- non-mathematical: REASON --> on its own line, matching non_math_reason in the index"
        )
    if not reason:
        if formatting.require_math and not has_math:
            errors.append("Missing mathematical notation ($...$ or $$...$$)")
        if formatting.require_admonition and not has_admonition:
            errors.append("Missing semantic admonition (ad-* fence or Obsidian callout)")
    if errors:
        raise DraftError("; ".join(dict.fromkeys(errors)))
    return overview_end
