"""Paired visualization markers for C++ traces and standalone interactive scenes.

A tag is two HTML comments:

    <!-- <visualization ...> -->
    ...maintenance-owned body...
    <!-- </visualization> -->

Two forms are supported:

1. **C++ trace tag** (must appear inside a ``<details>`` block after a top-level
   C++ code fence): ``<visualization>``, optionally with ``template="name"`` and
   bare tracer flags such as ``types`` or ``decoy``.
2. **Standalone interactive web scene** (may appear anywhere in a lesson, inside
   or outside ``<details>``, with no preceding code fence):
   ``<visualization src="scene.html">``, optionally with ``title="..."``,
   ``height="420"`` (or ``"420px"``), or ``aspect="16/9"`` (or ``"16:9"``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
import urllib.parse

CPP_LANGUAGES = frozenset({'cpp', 'c++', 'cxx'})
STANDALONE_ATTRS = frozenset({'src', 'title', 'height', 'aspect'})
RESERVED_SCENE_QUERY_PARAMS = frozenset({'embed', 'lang', 'v'})
SKIP_SCENE_ENTRIES = frozenset({'node_modules', '__pycache__'})
MIN_HEIGHT = 120
MAX_HEIGHT = 2000

_OPEN_FENCE = re.compile(r'^ {0,3}(`{3,}|~{3,})([^\n]*)$')
_DETAILS = re.compile(r'</?details\b[^>]*>|</?visualization\b[^>]*>', re.IGNORECASE)
_MENTIONS_TAG = re.compile(r'<\s*/?\s*visualization\b', re.IGNORECASE)
_OPENING = re.compile(r'<visualization(?:\s+template="(?P<template>[a-z][a-z0-9-]*)")?'
                      r'(?P<flags>(?:\s+[a-z][a-z0-9-]*)*)\s*>')
_OPEN_SHELL = re.compile(r'^<visualization(?P<body>(?:\s+[\s\S]*)?)>$')
_ATTR_TOKEN = re.compile(
    r'\s*(?P<name>[a-z][a-z0-9-]*)(?:="(?P<val>[^"]*)")?(?=\s|$)'
)
_CLOSING = re.compile(r'</visualization\s*>', re.IGNORECASE)
_BLOCK_BOUNDARY = re.compile(r'</?details\b|^ {0,3}(?:`{3,}|~{3,})',
                             re.IGNORECASE | re.MULTILINE)
_QUERY_RE = re.compile(r'^[A-Za-z0-9_.=&%-]+$')
_SCENE_PATH_RE = re.compile(r'^[A-Za-z0-9_./-]+$')
_HEIGHT_RE = re.compile(r'^([0-9]+)(?:px)?$')
_ASPECT_STRICT_RE = re.compile(r'^([0-9]+(?:\.[0-9]+)?)[/:]([0-9]+(?:\.[0-9]+)?)$')
_WINDOWS_DRIVE_RE = re.compile(r'^[A-Za-z]:')


def normalize_source(source: str) -> str:
    """Ignore Markdown fence whitespace without changing the C++ statements."""
    return '\n'.join(line.rstrip() for line in source.replace('\r\n', '\n').splitlines()).strip('\n')


@dataclass(frozen=True)
class Fence:
    source: str
    start: int
    end: int
    depth: int
    language: str
    line: int


@dataclass(frozen=True)
class Tag:
    start: int
    end: int
    line: int
    # None lets the tracer choose; only an explicit override is recorded.
    template: str | None
    source: Fence | None
    body_start: int
    body_end: int
    # The tracer's flags the tag names, sorted, such as ('types',).
    flags: tuple[str, ...] = ()
    # Standalone interactive web visualization fields (None for trace tags).
    src: str | None = None
    query: str | None = None
    title: str | None = None
    height: int | None = None
    aspect: str | None = None

    @property
    def is_standalone(self) -> bool:
        return self.src is not None


@dataclass
class ScanResult:
    fences: list[Fence] = field(default_factory=list)
    tags: list[Tag] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _ParsedOpening:
    template: str | None = None
    flags: tuple[str, ...] = ()
    src: str | None = None
    query: str | None = None
    title: str | None = None
    height: int | None = None
    aspect: str | None = None

    @property
    def is_standalone(self) -> bool:
        return self.src is not None


def _parse_src(value: str) -> tuple[str | None, str | None, str | None]:
    """Validate ``src`` as a canonical relative ``.html`` path with optional ``?query``."""
    if not value or value.strip() != value or any(ch.isspace() for ch in value):
        return None, None, 'src must be a canonical relative .html path without whitespace'
    if '#' in value:
        return None, None, 'src must not contain a #fragment'
    path, sep, query = value.partition('?')
    if sep:
        if not query or '?' in query or not _QUERY_RE.fullmatch(query):
            return None, None, f'invalid query string in src={value!r}'
        for key, _val in urllib.parse.parse_qsl(query, keep_blank_values=True):
            if key.lower() in RESERVED_SCENE_QUERY_PARAMS:
                return None, None, (
                    f'src query must not set reserved parameter {key!r} '
                    '(embed, lang, and v are managed by the host)'
                )
    else:
        query = None
    parts = path.split('/')
    if (not path or '\\' in path or path.startswith('/')
            or _WINDOWS_DRIVE_RE.match(path)
            or not _SCENE_PATH_RE.fullmatch(path)
            or any(part in {'', '.', '..'} or part.startswith('.') or part in SKIP_SCENE_ENTRIES
                   for part in parts)):
        return None, None, f'src must be a canonical relative .html path: {value!r}'
    if not path.endswith('.html'):
        return None, None, f'src must point to an .html scene file: {value!r}'
    return path, query, None


def _parse_standalone_attrs(body: str) -> tuple[_ParsedOpening | None, str | None]:
    """Parse key="value" attributes for a standalone visualization tag."""
    attrs: dict[str, str] = {}
    pos = 0
    end = len(body)
    while pos < end:
        while pos < end and body[pos].isspace():
            pos += 1
        if pos >= end:
            break
        match = _ATTR_TOKEN.match(body, pos)
        if not match or match.start() != pos:
            return None, (
                'expected <visualization src="scene.html"> with optional '
                'title="...", height="N", or aspect="W/H"'
            )
        name = match.group('name')
        val = match.group('val')
        pos = match.end()
        if val is None:
            if name == 'src':
                return None, 'src needs a value: src="scene.html"'
            if name == 'template':
                return None, 'standalone visualization cannot use template="..."'
            return None, (
                'standalone visualization does not accept bare flags; '
                'use key="value" attributes'
            )
        if name == 'template':
            return None, 'standalone visualization cannot use template="..."'
        if name not in STANDALONE_ATTRS:
            return None, (
                f'unknown standalone visualization attribute {name!r}; '
                'allowed: src, title, height, aspect'
            )
        if name in attrs:
            return None, f'duplicate visualization attribute {name!r}'
        attrs[name] = val

    if 'src' not in attrs:
        return None, 'expected src="scene.html" for standalone visualization attributes'
    src_path, query, src_err = _parse_src(attrs['src'])
    if src_err:
        return None, src_err

    title = None
    if 'title' in attrs:
        raw_title = attrs['title']
        if (not raw_title.strip() or raw_title.strip() != raw_title
                or re.search(r'[\[\]<>"\\\n\r]', raw_title)):
            return None, (
                'visualization title must be a single line of text without '
                'brackets, angle brackets, quotes, or backslashes'
            )
        title = raw_title

    height = None
    if 'height' in attrs:
        hm = _HEIGHT_RE.fullmatch(attrs['height'].strip())
        if not hm:
            return None, 'visualization height must be a positive pixel integer (e.g. height="420")'
        height = int(hm.group(1))
        if height < MIN_HEIGHT or height > MAX_HEIGHT:
            return None, f'visualization height must be between {MIN_HEIGHT} and {MAX_HEIGHT} pixels'

    aspect = None
    if 'aspect' in attrs:
        am = _ASPECT_STRICT_RE.fullmatch(attrs['aspect'].strip())
        if not am:
            return None, 'visualization aspect must be W/H or W:H (e.g. aspect="16/9")'
        w_val, h_val = float(am.group(1)), float(am.group(2))
        if w_val <= 0 or h_val <= 0:
            return None, 'visualization aspect ratio numbers must be positive'
        aspect = f'{am.group(1)} / {am.group(2)}'

    if height is not None and aspect is not None:
        return None, 'specify either height or aspect, not both'

    return _ParsedOpening(
        src=src_path,
        query=query,
        title=title,
        height=height,
        aspect=aspect,
    ), None


def _parse_opening(content: str, depth: int, source: Fence | None) -> tuple[_ParsedOpening | None, str | None]:
    if _CLOSING.fullmatch(content):
        return None, 'closing visualization marker has no matching opening marker'
    if '<!--' in content:
        return None, 'nested or unclosed visualization comment'
    shell = _OPEN_SHELL.fullmatch(content)
    if shell:
        body = shell.group('body') or ''
        # Standalone form whenever src= or standalone-only key="value" attrs appear.
        if re.search(r'(?:^|\s)(?:src|title|height|aspect)\s*=', body):
            return _parse_standalone_attrs(body)
        if re.search(r'(?:^|\s)src(?=\s|$)', body):
            return None, 'src needs a value: src="scene.html"'

    opening = _OPENING.fullmatch(content)
    if not opening:
        return None, (
            'expected <visualization>, optionally with template="name" and bare flags, '
            'or <visualization src="scene.html">'
        )
    flags = opening['flags'].split()
    if 'template' in flags:
        return None, 'template needs a value: template="name"'
    if len(set(flags)) != len(flags):
        return None, 'a flag is repeated'
    if depth == 0:
        return None, 'visualization must be inside a details block'
    if source is None:
        return None, 'no preceding source fence outside details'
    if source.language not in CPP_LANGUAGES:
        return None, 'nearest preceding outside-details fence must be C++'
    return _ParsedOpening(
        template=opening['template'],
        flags=tuple(sorted(flags)),
    ), None


def _closing_marker(text: str, start: int) -> tuple[int, int] | None:
    """The closing marker's span, skipping ordinary comments in the body.

    Block boundaries count only outside comments, so the body cannot leave
    its details block or fence; another visualization marker ends the search.
    """
    cursor = start
    while True:
        comment = text.find('<!--', cursor)
        if _BLOCK_BOUNDARY.search(text, cursor, len(text) if comment < 0 else comment):
            return None
        if comment < 0:
            return None
        close = text.find('-->', comment + 4)
        if close < 0:
            return None
        content = text[comment + 4:close].strip()
        if _CLOSING.fullmatch(content):
            return comment, close + 3
        if _MENTIONS_TAG.search(content):
            return None
        cursor = close + 3


def scan_document(text: str, path: str | Path = '<markdown>') -> ScanResult:
    """Scan without interpreting fenced HTML or answer-only code as source.

    Character offsets let callers replace a tag's body without touching the rest.
    """
    result = ScanResult()
    depth = 0
    fence = None
    last_source = None
    position = 0
    lines = text.splitlines(keepends=True)
    index = 0

    def error(offset, message):
        result.errors.append(f'{path}:{text.count(chr(10), 0, offset) + 1}: [VIS] {message}')

    while index < len(lines):
        line = lines[index]
        plain = line.rstrip('\r\n')
        if fence is not None:
            marker, start, body_start, open_depth, language, open_line = fence
            if re.fullmatch(r' {0,3}' + re.escape(marker[0]) + '{' + str(len(marker)) + r',}\s*', plain):
                found = Fence(normalize_source(text[body_start:position]), start,
                              position + len(line), open_depth, language, open_line)
                result.fences.append(found)
                if open_depth == 0:
                    last_source = found
                fence = None
            position += len(line)
            index += 1
            continue
        match = _OPEN_FENCE.match(plain)
        if match:
            marker, info = match.groups()
            language = info.strip().split(None, 1)[0].lower() if info.strip() else ''
            fence = (marker, position, position + len(line), depth, language, index + 1)
            position += len(line)
            index += 1
            continue

        # Process comments and details in lexical order. Comments may span lines;
        # HTML tags mentioned in comments cannot change answer nesting.
        cursor = position
        line_end = position + len(line)
        while cursor < line_end:
            comment = text.find('<!--', cursor, line_end)
            detail = _DETAILS.search(text, cursor, line_end)
            if comment >= 0 and (detail is None or comment < detail.start()):
                close = text.find('-->', comment + 4)
                if close < 0:
                    if _MENTIONS_TAG.search(text, comment):
                        error(comment, 'unclosed visualization comment')
                    return result
                finish = close + 3
                content = text[comment + 4:close].strip()
                if _MENTIONS_TAG.search(content):
                    parsed, problem = _parse_opening(content, depth, last_source)
                    closing = None if problem else _closing_marker(text, finish)
                    if not problem and closing is None:
                        problem = 'opening marker needs a closing <!-- </visualization> --> before the next block'
                    if problem:
                        error(comment, problem)
                        if problem.startswith('nested'):
                            return result
                    else:
                        assert parsed is not None
                        result.tags.append(Tag(
                            start=comment,
                            end=closing[1],
                            line=text.count('\n', 0, comment) + 1,
                            template=parsed.template,
                            source=None if parsed.is_standalone else last_source,
                            body_start=finish,
                            body_end=closing[0],
                            flags=parsed.flags,
                            src=parsed.src,
                            query=parsed.query,
                            title=parsed.title,
                            height=parsed.height,
                            aspect=parsed.aspect,
                        ))
                        finish = closing[1]
                cursor = finish
                if finish > line_end:
                    while index < len(lines) and position + len(lines[index]) < finish:
                        position += len(lines[index])
                        index += 1
                    line_end = position + len(lines[index]) if index < len(lines) else len(text)
            elif detail is not None:
                if _MENTIONS_TAG.match(detail.group()):
                    error(detail.start(), 'visualization marker must be inside an HTML comment')
                elif detail.group().startswith('</'):
                    depth = max(0, depth - 1)
                else:
                    depth += 1
                cursor = detail.end()
            else:
                break
        if index >= len(lines):
            break
        position += len(lines[index])
        index += 1
    if fence is not None and result.tags:
        result.errors.append(f'{path}:{fence[-1]}: [VIS] unclosed code fence after a visualization')
    return result

