"""Course-owned static files shipped with the site and included on every page."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import html
from html.parser import HTMLParser
import json
from pathlib import Path
import re

from .visualization_config import contained_path

PUBLIC_DIR = 'site-assets'
SHORT_HASH_LEN = 8


@dataclass(frozen=True)
class SiteAssets:
    # Repository-relative files; scripts load deferred, styles as stylesheets.
    scripts: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()

    def files(self) -> tuple[str, ...]:
        return self.scripts + self.styles


def parse_site_assets(raw: object, repo: Path) -> SiteAssets:
    if raw is None:
        return SiteAssets()
    if not isinstance(raw, dict) or set(raw) - {'scripts', 'styles'}:
        raise ValueError('site_assets must be an object with optional scripts and styles lists')
    lists = {}
    for kind, suffix in (('scripts', '.js'), ('styles', '.css')):
        values = raw.get(kind, [])
        if not isinstance(values, list) or any(not isinstance(v, str) for v in values):
            raise ValueError(f'site_assets.{kind} must be a list of repository-relative files')
        for value in values:
            if not value.endswith(suffix):
                raise ValueError(f'site_assets.{kind} entries must end in {suffix}: {value!r}')
            if not contained_path(repo, value).is_file():
                raise ValueError(f'site_assets.{kind} file not found: {value!r}')
        lists[kind] = tuple(values)
    if len(set(lists['scripts'] + lists['styles'])) != len(lists['scripts'] + lists['styles']):
        raise ValueError('site_assets must not list a file twice')
    return SiteAssets(**lists)


def public_path(path: str) -> str:
    return f'{PUBLIC_DIR}/{path}'


def short_bytes_hash(data: bytes, length: int = SHORT_HASH_LEN) -> str:
    """Short hex SHA-256 digest of ``data`` for cache-busting query strings."""
    return hashlib.sha256(data).hexdigest()[:length]


def short_content_hash(path: Path, length: int = SHORT_HASH_LEN) -> str:
    """Short hex SHA-256 digest of ``path``'s bytes for cache-busting query strings."""
    return short_bytes_hash(path.read_bytes(), length)


def versioned_url(
    url: str,
    source_file: Path | None = None,
    *,
    hash_length: int = SHORT_HASH_LEN,
) -> str:
    """Append ``?v=<short-hash>`` to ``url`` when ``source_file`` is given."""
    if source_file is None:
        return url
    return f'{url}?v={short_content_hash(source_file, hash_length)}'


@dataclass(frozen=True)
class HtmlStartTag:
    tag: str
    attrs: list[tuple[str, str | None]]
    start: int
    end: int
    raw: str
    self_closing: bool


def _lf_line_starts(text: str) -> list[int]:
    """Line start offsets using LF only, matching Python's ``HTMLParser``/``ParserBase.updatepos``."""
    starts = [0]
    idx = text.find('\n')
    while idx != -1:
        starts.append(idx + 1)
        idx = text.find('\n', idx + 1)
    return starts


def find_start_tags(html_text: str, predicate) -> list[HtmlStartTag]:
    """Return matching start tags with exact character offsets, skipping HTML comments and script bodies."""
    line_starts = _lf_line_starts(html_text)
    matches: list[HtmlStartTag] = []

    class _Finder(HTMLParser):
        def _record(self, tag: str, attrs: list[tuple[str, str | None]], self_closing: bool) -> None:
            raw = self.get_starttag_text()
            if raw is None or not predicate(tag, attrs):
                return
            line, col = self.getpos()
            start = line_starts[line - 1] + col
            matches.append(HtmlStartTag(tag, attrs, start, start + len(raw), raw, self_closing))

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            self._record(tag, attrs, False)

        def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            self._record(tag, attrs, True)

    parser = _Finder(convert_charrefs=True)
    parser.feed(html_text)
    parser.close()
    return matches


_TAG_OPEN_RE = re.compile(r'^<\s*[A-Za-z][^\s/>]*')
_ATTR_WS_RE = re.compile(r'\s+')
_ATTR_NAME_RE = re.compile(r'[^\s/>=]+')
_ATTR_EQ_VAL_RE = re.compile(r'\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s>]+))')


def _parse_start_tag_parts(
    raw_tag: str,
    *,
    self_closing: bool = False,
) -> tuple[str, str, str, list[tuple[int, int, str, str, str | None]]] | None:
    """Split a start tag into ``(prefix, attrs_slice, closing, attr_spans)`` sequentially."""
    open_match = _TAG_OPEN_RE.match(raw_tag)
    if open_match is None:
        return None
    close_pattern = r'(\s*/>)$' if self_closing else r'(\s*>)$'
    close_match = re.search(close_pattern, raw_tag)
    if close_match is None:
        return None
    prefix = raw_tag[: open_match.end()]
    attrs_slice = raw_tag[open_match.end() : close_match.start()]
    closing = close_match.group(1)
    spans: list[tuple[int, int, str, str, str | None]] = []
    pos = 0
    end = len(attrs_slice)
    while pos < end:
        ws = _ATTR_WS_RE.match(attrs_slice, pos)
        if ws:
            pos = ws.end()
            if pos >= end:
                break
        if attrs_slice[pos] == '/':
            pos += 1
            continue
        name_m = _ATTR_NAME_RE.match(attrs_slice, pos)
        if not name_m:
            break
        attr_start = name_m.start()
        attr_name = name_m.group(0)
        pos = name_m.end()
        val_m = _ATTR_EQ_VAL_RE.match(attrs_slice, pos)
        if val_m:
            pos = val_m.end()
            if val_m.group(1) is not None:
                quote, val = '"', val_m.group(1)
            elif val_m.group(2) is not None:
                quote, val = "'", val_m.group(2)
            else:
                quote, val = '', val_m.group(3)
            spans.append((attr_start, pos, attr_name, quote, val))
        else:
            spans.append((attr_start, pos, attr_name, '', None))
    return prefix, attrs_slice, closing, spans


def set_start_tag_attr(
    raw_tag: str,
    attr_name: str,
    attr_value: str | None,
    *,
    self_closing: bool = False,
) -> str:
    """Insert or replace ``attr_name`` in a start tag using an anchored attribute scan."""
    parsed = _parse_start_tag_parts(raw_tag, self_closing=self_closing)
    if parsed is None:
        return raw_tag
    prefix, attrs_slice, closing, spans = parsed
    rendered = (
        attr_name
        if attr_value is None
        else f'{attr_name}="{html.escape(attr_value, quote=True)}"'
    )
    target_lower = attr_name.lower()
    for attr_start, attr_end, name, _quote, _val in spans:
        if name.lower() == target_lower:
            return f'{prefix}{attrs_slice[:attr_start]}{rendered}{attrs_slice[attr_end:]}{closing}'
    return f'{prefix}{attrs_slice} {rendered}{closing}'


def version_html_asset_urls(
    html_text: str,
    asset_hashes: dict[str, str],
    *,
    attrs: tuple[str, ...] = ('href', 'src'),
) -> str:
    """Rewrite local asset URLs in HTML start-tag attributes to include ``?v=<digest>``.

    Skips HTML comments, script bodies, and other attributes' values. Preserves the
    original quote style, optional ``./`` prefix, and ``#fragment`` while replacing any
    existing query string on matching asset filenames.
    """
    active_hashes = {name: digest for name, digest in asset_hashes.items() if digest}
    if not active_hashes or not attrs:
        return html_text
    target_attrs = {attr.lower() for attr in attrs}
    asset_patterns = [
        (
            asset_name,
            digest,
            re.compile(r'^(\./)?' + re.escape(asset_name) + r'(?:\?[^#]*)?(#.*)?$'),
        )
        for asset_name, digest in active_hashes.items()
    ]
    tags = find_start_tags(html_text, lambda _tag, _attrs: True)
    if not tags:
        return html_text
    out: list[str] = []
    cursor = 0
    for tag_info in tags:
        parsed = _parse_start_tag_parts(tag_info.raw, self_closing=tag_info.self_closing)
        if parsed is None:
            continue
        prefix, attrs_slice, closing, spans = parsed
        attr_edits: list[tuple[int, int, str]] = []
        for attr_start, attr_end, name, quote, val in spans:
            if name.lower() not in target_attrs or val is None:
                continue
            for asset_name, digest, pat in asset_patterns:
                m = pat.match(val)
                if m is not None:
                    rel_prefix = m.group(1) or ''
                    fragment = m.group(2) or ''
                    q = quote or '"'
                    attr_edits.append(
                        (attr_start, attr_end, f'{name}={q}{rel_prefix}{asset_name}?v={digest}{fragment}{q}')
                    )
                    break
        if not attr_edits:
            continue
        rebuilt_attrs = attrs_slice
        for attr_start, attr_end, replacement in reversed(attr_edits):
            rebuilt_attrs = rebuilt_attrs[:attr_start] + replacement + rebuilt_attrs[attr_end:]
        out.append(html_text[cursor : tag_info.start])
        out.append(f'{prefix}{rebuilt_attrs}{closing}')
        cursor = tag_info.end
    if not out:
        return html_text
    out.append(html_text[cursor:])
    return ''.join(out)


def asset_url(path: str, base: str, repo: Path | None = None) -> str:
    """Public URL for a site asset, with a short content hash when `repo` is given."""
    url = base.rstrip('/') + '/' + public_path(path)
    source = contained_path(repo, path) if repo is not None else None
    return versioned_url(url, source)


def head_entries(assets: SiteAssets, base: str, repo: Path | None = None) -> list[dict]:
    """Starlight `head` entries, in configuration order."""
    entries = [{'tag': 'link', 'attrs': {'rel': 'stylesheet', 'href': asset_url(p, base, repo)}}
               for p in assets.styles]
    entries += [{'tag': 'script', 'attrs': {'src': asset_url(p, base, repo), 'defer': True}}
                for p in assets.scripts]
    return entries


def head_js(assets: SiteAssets, base: str, repo: Path | None = None) -> str:
    return json.dumps(head_entries(assets, base, repo), ensure_ascii=False)


def copy_site_assets(assets: SiteAssets, repo: Path, public: Path) -> None:
    for path in assets.files():
        target = public / PUBLIC_DIR / Path(*path.split('/'))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(contained_path(repo, path).read_bytes())
