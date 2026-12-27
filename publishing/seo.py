"""Search-engine metadata for the published site.

Pure helpers: ``robots_txt`` renders the crawler policy that points at the
Starlight sitemap, ``derive_description`` turns a lesson body into the
``<meta name="description">`` text Starlight emits from frontmatter, and
``verification_files`` renders Google Search Console ownership files.
"""

from __future__ import annotations

import re

DESCRIPTION_MAX_CHARS = 160

_GOOGLE_FILE = re.compile(r"google[0-9a-f]+\.html")

_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_INDENTED_CODE = re.compile(r"^(?: {4}| {0,3}\t)")
_CODE_SPAN = re.compile(r"(?<!`)(`+)(?!`)([^\r\n]*?)(?<!`)\1(?!`)")
_COMMENT_OR_CODE = re.compile(rf"<!--.*?(?:-->|$)|{_CODE_SPAN.pattern}")
_HTML_TAG = re.compile(r"<[^>]+>")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|`)")
_SKIPPED_LINE = re.compile(r"^\s*(?:#{1,6}(?:\s|$)|>|:::|\$\$|(?:-{3,}|\*{3,})\s*$)")
_VIS_EMBED = re.compile(
    r'<div class="course-visualization"><script type="application/json">.*?</script></div>'
    r'|<figure class="course-visualization-scene"(?:\s[^>]*)?>.*?</figure>'
)
_PIPE = re.compile(r"\\.|(\|)")
_TABLE_DELIMITER = re.compile(r":?-+:?")


def robots_txt(site: str, base: str) -> str:
    """Allow all crawlers and advertise the sitemap index at the site base."""
    root = site.rstrip("/") + "/" + base.strip("/")
    sitemap = root.rstrip("/") + "/sitemap-index.xml"
    return f"User-agent: *\nAllow: /\n\nSitemap: {sitemap}\n"


def parse_google_site_verification(raw: object) -> tuple[str, ...]:
    """Validate ``google_site_verification``: Search Console file names."""
    if raw is None:
        return ()
    if (not isinstance(raw, list)
            or not all(isinstance(v, str) and _GOOGLE_FILE.fullmatch(v)
                       for v in raw)):
        raise ValueError(
            "google_site_verification must be a list of Search Console "
            "file names like 'google0123abcd.html'")
    return tuple(raw)


def verification_files(names: tuple[str, ...]) -> dict[str, str]:
    """Map each Search Console file name to the content Google expects."""
    return {name: f"google-site-verification: {name}" for name in names}


def _table_cells(line: str) -> list[str]:
    line = line.strip()
    pipes = [m.start() for m in _PIPE.finditer(line) if m[1]]
    bounds = [-1, *pipes, len(line)]
    if pipes and pipes[0] == 0:
        bounds.pop(0)
    if pipes and pipes[-1] == len(line) - 1:
        bounds.pop()
    return [line[start + 1:end].strip()
            for start, end in zip(bounds, bounds[1:])]


def _clean_prose(text: str) -> str:
    # Keep code opaque through markup removal and whitespace normalization.
    prefix = "\0"
    while prefix in text:
        prefix += "\0"
    code: dict[str, str] = {}

    def protect(match: re.Match[str]) -> str:
        token = f"{prefix}{len(code)}{prefix}"
        code[token] = match[2]
        return token

    text = _CODE_SPAN.sub(protect, text)
    text = _VIS_EMBED.sub("", text).strip()
    if not text or _LINK.fullmatch(text) or _IMAGE.fullmatch(text):
        return ""
    text = _IMAGE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _HTML_TAG.sub("", text)
    text = " ".join(_EMPHASIS.sub("", text).split())
    if code:
        text = re.sub(rf"{prefix}\d+{prefix}", lambda m: code[m[0]], text)
    return text


def _lines_outside_code(body: str):
    fence = ""
    in_comment = False

    def strip_comment(match: re.Match[str]) -> str:
        nonlocal in_comment
        if match[1]:
            return match[0]
        in_comment = not match[0].endswith("-->")
        return ""

    for line in body.splitlines():
        if in_comment:
            _, end, line = line.partition("-->")
            in_comment = not end
        marker = _FENCE.match(line)
        if fence:
            if (marker and marker[1][0] == fence[0]
                    and len(marker[1]) >= len(fence)
                    and not line[marker.end():].strip()):
                fence = ""
            yield ""
            continue
        if marker and (marker[1][0] == "~" or "`" not in line[marker.end():]):
            fence = marker[1]
            yield ""
            continue
        if _INDENTED_CODE.match(line):
            yield ""
            continue
        yield _COMMENT_OR_CODE.sub(strip_comment, line)


def _prose_lines(body: str):
    in_table = False
    lines = list(_lines_outside_code(body))
    rows = iter(enumerate(lines))
    for i, line in rows:
        if not line.strip() or _SKIPPED_LINE.match(line):
            in_table = False
            continue
        if _LIST_MARKER.match(line):
            in_table = False
        elif in_table:
            continue
        elif i + 1 < len(lines) and any(m[1] for m in _PIPE.finditer(line)):
            delimiter = lines[i + 1]
            cells = _table_cells(delimiter)
            if (cells and len(cells) == len(_table_cells(line))
                    and all(_TABLE_DELIMITER.fullmatch(cell) for cell in cells)):
                in_table = True
                next(rows)  # The validated delimiter is part of the table.
                continue
        text = _clean_prose(_LIST_MARKER.sub("", line).strip())
        if text:
            yield text


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:.-")
    return cut + "…"


def derive_description(title: str, body: str,
                       limit: int = DESCRIPTION_MAX_CHARS) -> str:
    """First prose of ``body`` after ``title``, cut to ``limit`` characters.

    Headings, code, quotes, tables and link-only lines that say nothing
    about the page are skipped. Falls back to the title alone.
    """
    words: list[str] = []
    length = 0
    for line in _prose_lines(body):
        words.append(line)
        length += len(line) + 1
        if length >= limit:
            break
    prose = " ".join(words)
    text = f"{title}. {prose}" if title and prose else (prose or title)
    return _truncate(text, limit)
