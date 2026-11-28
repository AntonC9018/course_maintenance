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

_FENCE = re.compile(r"^\s*(```|~~~)")
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HTML_TAG = re.compile(r"<[^>]+>")
_IMAGE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_LIST_MARKER = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_EMPHASIS = re.compile(r"(\*\*|__|\*|_|`)")
_SKIPPED_LINE = re.compile(r"^\s*(?:#|>|\||:::|\$\$|---|\*\*\*)")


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


def _prose_lines(body: str):
    in_fence = False
    for line in _COMMENT.sub("", body).splitlines():
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if in_fence or not line.strip() or _SKIPPED_LINE.match(line):
            continue
        text = _LIST_MARKER.sub("", line).strip()
        if _LINK.fullmatch(text) or _IMAGE.fullmatch(text):
            continue
        text = _IMAGE.sub("", text)
        text = _LINK.sub(r"\1", text)
        text = _HTML_TAG.sub("", text)
        text = _EMPHASIS.sub("", text).strip()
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
    prose = " ".join(" ".join(words).split())
    text = f"{title}. {prose}" if title and prose else (prose or title)
    return _truncate(text, limit)
