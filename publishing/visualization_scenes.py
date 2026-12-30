"""Standalone interactive HTML/JS/SVG visualization scenes, validation, and Astro embedding.

A course enables standalone scenes by setting ``visualizations.scenes`` in
``course-publishing.json`` (with optional ``visualizations.scenes_route``,
default ``"visualizations"``). Lessons embed them with paired comment tags::

    <!-- <visualization src="01_vector_decomposition.html" title="Vector decomposition"> -->
    ...maintenance-owned GitHub fallback link...
    <!-- </visualization> -->

No preceding C++ code fence, tracer adapter, or Nix toolchain is required.
"""
from __future__ import annotations

import hashlib
import html
import os
from pathlib import Path
import posixpath
import unicodedata
import urllib.parse

from .site_assets import (
    PUBLIC_DIR,
    SHORT_HASH_LEN,
    _parse_start_tag_parts,
    find_start_tags,
    short_bytes_hash,
    short_content_hash,
)
from .visualization_config import VisualizationOptions, contained_path
from .visualization_tags import MAX_HEIGHT, MIN_HEIGHT, SKIP_SCENE_ENTRIES, Tag

RUNTIME_ASSET_DIR = '_course-maintenance'
RUNTIME_CSS_NAME = 'visualizations-embed.css'
RUNTIME_JS_NAME = 'visualizations-embed.js'
RUNTIME_HINT_NAME = 'visualizations-hint.js'

STANDALONE_OPEN_LABELS = {
    'en': 'Open standalone ↗',
    'ru': 'Открыть отдельно ↗',
}
STANDALONE_DEFAULT_TITLES = {
    'en': 'Interactive visualization',
    'ru': 'Интерактивная визуализация',
}

_EXTERNAL_SCHEMES = ('http://', 'https://', '//', 'data:', 'blob:', 'mailto:', 'javascript:')


class StandaloneSceneError(Exception):
    """Raised when a standalone visualization scene cannot be validated or embedded."""


def _fold_name(name: str) -> str:
    return unicodedata.normalize('NFC', name).casefold()


def _has_forbidden_segment(parts: tuple[str, ...]) -> bool:
    return any(part.startswith('.') or part in SKIP_SCENE_ENTRIES for part in parts)


def _exact_entry_exists(root: Path, rel_posix: str) -> tuple[bool, str | None]:
    """Check exact on-disk path components to catch case/Unicode mismatches on case-insensitive FS."""
    cur = root
    parts = rel_posix.split('/')
    for i, part in enumerate(parts):
        try:
            entries = os.listdir(cur)
        except OSError:
            return False, None
        if part in entries:
            cur = cur / part
            continue
        folded = _fold_name(part)
        for entry in entries:
            if _fold_name(entry) == folded:
                found = '/'.join(parts[:i] + [entry])
                return False, found
        return False, None
    return True, None


def scene_root(repo: Path, options: VisualizationOptions) -> Path:
    if options.scenes is None:
        raise ValueError('visualizations.scenes is not configured')
    root = contained_path(repo, options.scenes)
    if not root.is_dir():
        raise ValueError(f'visualizations.scenes directory not found: {options.scenes!r}')
    return root


def resolve_scene_file(repo: Path, options: VisualizationOptions, src: str) -> Path:
    """Resolve ``src`` strictly inside ``options.scenes`` with exact-case and symlink checks."""
    scenes_dir = scene_root(repo, options)
    parts = tuple(src.split('/'))
    if _has_forbidden_segment(parts):
        raise ValueError(f'scene path uses a hidden or skipped directory: {options.scenes}/{src}')
    exact, variant = _exact_entry_exists(scenes_dir, src)
    if not exact:
        if variant is not None:
            raise ValueError(
                f'scene {src!r} does not match on-disk case (found {variant!r} in {options.scenes!r})'
            )
        raise ValueError(f'scene file not found: {options.scenes}/{src}')
    target = scenes_dir.joinpath(*parts)
    resolved_root = scenes_dir.resolve()
    resolved_target = target.resolve()
    if not resolved_target.is_relative_to(resolved_root):
        raise ValueError(f'scene file escapes {options.scenes!r}: {src!r}')
    resolved_rel = resolved_target.relative_to(resolved_root)
    if _has_forbidden_segment(resolved_rel.parts):
        raise ValueError(f'scene file targets a hidden or skipped path: {options.scenes}/{src}')
    if not target.is_file():
        raise ValueError(f'scene path is not a regular file: {options.scenes}/{src}')
    return target


def _local_asset_refs(html_text: str) -> list[str]:
    """Return raw local URL references from ``<script src>``, ``<link>``, ``<img src>``, ``<source src>``."""
    refs: list[str] = []
    tags = find_start_tags(
        html_text,
        lambda tag, _attrs: tag in {'script', 'link', 'img', 'source'},
    )
    for tag_info in tags:
        attrs = {k.lower(): v for k, v in tag_info.attrs if v is not None}
        if tag_info.tag == 'link':
            rels = set((attrs.get('rel') or '').lower().split())
            if not (rels & {'stylesheet', 'modulepreload', 'preload', 'icon'}):
                continue
            ref = attrs.get('href')
        else:
            ref = attrs.get('src')
        if not ref:
            continue
        cleaned = ref.strip()
        if (not cleaned or cleaned.startswith('#')
                or cleaned.lower().startswith(_EXTERNAL_SCHEMES)):
            continue
        refs.append(cleaned)
    return refs


def _resolve_local_asset(
    scenes_dir: Path,
    scene_file: Path,
    raw_ref: str,
    *,
    scene_rel: str | None = None,
) -> tuple[Path | None, str | None]:
    """Resolve a scene-relative local asset URL; return ``(path, error_detail)``."""
    path_part = raw_ref.split('#', 1)[0].split('?', 1)[0]
    if not path_part:
        return None, None
    decoded = urllib.parse.unquote(path_part)
    if decoded.startswith('/'):
        return None, (
            f'local asset {raw_ref!r} must be a relative path (not root-absolute) '
            'so subpath deployments work'
        )
    if '\\' in decoded:
        return None, f'local asset {raw_ref!r} must use forward slashes'

    # Normalize lexically BEFORE Path.resolve() so exact-case checks catch mismatches
    # even on case-insensitive filesystems (APFS/NTFS).
    if scene_rel is not None:
        scene_parent_rel = posixpath.dirname(scene_rel)
    else:
        try:
            scene_parent_rel = scene_file.relative_to(scenes_dir).parent.as_posix()
        except ValueError:
            scene_parent_rel = scene_file.resolve().relative_to(scenes_dir.resolve()).parent.as_posix()
        if scene_parent_rel == '.':
            scene_parent_rel = ''

    joined = posixpath.join(scene_parent_rel, decoded) if scene_parent_rel else decoded
    lexical_rel = posixpath.normpath(joined)
    if (not lexical_rel or lexical_rel in {'.', '..'}
            or lexical_rel.startswith('../') or lexical_rel.startswith('/')):
        return None, f'local asset {raw_ref!r} escapes {scenes_dir.name!r}'
    lexical_parts = tuple(lexical_rel.split('/'))
    if _has_forbidden_segment(lexical_parts):
        return None, f'local asset {raw_ref!r} points to a hidden or skipped path'

    exact, variant = _exact_entry_exists(scenes_dir, lexical_rel)
    if not exact:
        if variant is not None:
            return None, f'local asset {raw_ref!r} case mismatch (found {variant!r})'
        return None, f'missing local asset {raw_ref!r}'

    resolved_root = scenes_dir.resolve()
    candidate = scenes_dir.joinpath(*lexical_parts).resolve()
    if not candidate.is_relative_to(resolved_root):
        return None, f'local asset {raw_ref!r} escapes {scenes_dir.name!r}'
    resolved_rel = candidate.relative_to(resolved_root)
    if _has_forbidden_segment(resolved_rel.parts):
        return None, f'local asset {raw_ref!r} targets a hidden or skipped path'
    if not candidate.is_file():
        return None, f'local asset {raw_ref!r} is not a file'
    return candidate, None


def check_scene_file(repo: Path, options: VisualizationOptions, src: str) -> list[str]:
    """Validate one standalone scene file and its local relative asset references."""
    try:
        scenes_dir = scene_root(repo, options)
        scene_file = resolve_scene_file(repo, options, src)
    except ValueError as exc:
        return [str(exc)]
    try:
        html_text = scene_file.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError) as exc:
        return [f'cannot read scene {options.scenes}/{src} as UTF-8: {exc}']
    if not html_text.strip():
        return [f'scene file is empty: {options.scenes}/{src}']
    errors: list[str] = []
    if find_start_tags(html_text, lambda tag, _attrs: tag == 'base'):
        errors.append(
            f'scene {src!r}: <base> tags are not supported; use explicit relative asset paths'
        )
    for ref in _local_asset_refs(html_text):
        _path, err = _resolve_local_asset(scenes_dir, scene_file, ref, scene_rel=src)
        if err:
            errors.append(f'scene {src!r}: {err}')
    return errors


def list_scene_files(scenes_dir: Path) -> list[tuple[Path, str]]:
    """Return sorted ``(abs_path, rel_posix)`` for all publishable files in ``scenes_dir``.

    Rejects escaping symlinks, directory symlink cycles, symlinks targeting hidden/skipped
    entries, and case/Unicode-folded duplicate paths.
    """
    resolved_root = scenes_dir.resolve()
    try:
        root_stat = resolved_root.stat()
    except OSError as exc:
        raise ValueError(f'cannot stat standalone visualization directory {scenes_dir}: {exc}') from exc

    collected: list[tuple[Path, str]] = []
    seen_folded: dict[str, str] = {}

    def _walk(cur: Path, ancestors: frozenset[tuple[int, int]]) -> None:
        try:
            entries = sorted(os.listdir(cur))
        except OSError as exc:
            raise ValueError(f'cannot list standalone visualization directory {cur}: {exc}') from exc
        for name in entries:
            if name.startswith('.') or name in SKIP_SCENE_ENTRIES:
                continue
            path = cur / name
            try:
                resolved = path.resolve()
            except OSError as exc:
                raise ValueError(f'cannot resolve standalone visualization entry {path}: {exc}') from exc
            if not resolved.is_relative_to(resolved_root):
                raise ValueError(
                    f'standalone visualization symlink escapes {scenes_dir}: {path}'
                )
            resolved_rel = resolved.relative_to(resolved_root)
            if _has_forbidden_segment(resolved_rel.parts):
                raise ValueError(
                    f'standalone visualization symlink targets hidden or skipped path: {path}'
                )
            rel = path.relative_to(scenes_dir).as_posix()
            folded = _fold_name(rel)
            if folded in seen_folded and seen_folded[folded] != rel:
                raise ValueError(
                    f'case-folded duplicate paths in {scenes_dir}: '
                    f'{seen_folded[folded]!r} and {rel!r}'
                )
            seen_folded[folded] = rel
            if path.is_dir():
                try:
                    st = resolved.stat()
                except OSError as exc:
                    raise ValueError(f'cannot stat standalone visualization directory {path}: {exc}') from exc
                key = (st.st_dev, st.st_ino)
                if key in ancestors:
                    raise ValueError(
                        f'standalone visualization directory symlink cycle detected: {path}'
                    )
                _walk(path, ancestors | {key})
            elif path.is_file():
                collected.append((path, rel))

    _walk(scenes_dir, frozenset({(root_stat.st_dev, root_stat.st_ino)}))
    collected.sort(key=lambda item: item[1])
    return collected


def validate_standalone_tags(
    repo: Path,
    options: VisualizationOptions,
    examples,
    *,
    check_orphans: bool,
) -> list[str]:
    """Validate config consistency, scene files, local assets, and unused HTML scenes."""
    errors: list[str] = []
    referenced_scenes: set[str] = set()
    checked_scene_cache: dict[str, list[str]] = {}

    for example in examples:
        tag = example.tag
        where = example.location(repo)
        if tag.is_standalone:
            if options.scenes is None:
                errors.append(
                    f'{where} standalone visualization requires visualizations.scenes '
                    'in course-publishing.json'
                )
                continue
            assert tag.src is not None
            referenced_scenes.add(tag.src)
            if tag.src not in checked_scene_cache:
                checked_scene_cache[tag.src] = check_scene_file(repo, options, tag.src)
            for detail in checked_scene_cache[tag.src]:
                errors.append(f'{where} {detail}')
        else:
            if not options.tracer:
                errors.append(
                    f'{where} trace visualization requires a configured tracer '
                    '(set templates/shell/traces) or use src="..." for a standalone scene'
                )

    if check_orphans and options.scenes is not None:
        try:
            scenes_dir = scene_root(repo, options)
            all_files = list_scene_files(scenes_dir)
        except ValueError as exc:
            errors.append(f'{options.scenes}: [VIS] {exc}')
            return errors
        for _abs_path, rel in all_files:
            if rel.endswith('.html') and rel not in referenced_scenes:
                errors.append(
                    f'{options.scenes}/{rel}: [VIS] unused standalone scene '
                    f'(not referenced by any visualization tag under configured roots)'
                )
    return errors


def scene_version_hash(repo: Path, options: VisualizationOptions, src: str) -> str:
    """Short deterministic content hash covering the scene HTML and its local relative assets."""
    scenes_dir = scene_root(repo, options)
    scene_file = resolve_scene_file(repo, options, src)
    raw_html = scene_file.read_bytes()
    hasher = hashlib.sha256()
    hasher.update(src.encode('utf-8') + b'\0' + raw_html)
    try:
        html_text = raw_html.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError(f'cannot read scene {options.scenes}/{src} as UTF-8: {exc}') from exc
    assets: dict[str, Path] = {}
    for ref in _local_asset_refs(html_text):
        asset_path, err = _resolve_local_asset(scenes_dir, scene_file, ref, scene_rel=src)
        if asset_path is not None and err is None:
            rel = asset_path.relative_to(scenes_dir.resolve()).as_posix()
            assets[rel] = asset_path
    for rel in sorted(assets):
        hasher.update(b'\0' + rel.encode('utf-8') + b'\0' + assets[rel].read_bytes())
    return hasher.hexdigest()[:SHORT_HASH_LEN]


def standalone_urls(
    tag: Tag,
    options: VisualizationOptions,
    base: str,
    lang: str,
    version: str | None = None,
) -> tuple[str, str]:
    """Return ``(standalone_href, embed_iframe_src)`` under the site ``base``."""
    assert tag.src is not None
    base_prefix = base.rstrip('/')
    route = options.scenes_route.strip('/')
    path_url = f'{base_prefix}/{route}/{tag.src}'
    standalone_href = f'{path_url}?{tag.query}' if tag.query else path_url
    embed_parts: list[str] = []
    if tag.query:
        filtered = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(tag.query, keep_blank_values=True)
            if k.lower() not in {'embed', 'lang', 'v'}
        ]
        if filtered:
            embed_parts.append(urllib.parse.urlencode(filtered))
    embed_parts.append('embed=1')
    embed_parts.append(f'lang={urllib.parse.quote(lang, safe="")}')
    if version:
        embed_parts.append(f'v={version}')
    embed_src = f'{path_url}?{"&".join(embed_parts)}'
    return standalone_href, embed_src


def standalone_player(
    tag: Tag,
    options: VisualizationOptions,
    base: str,
    lang: str,
    version: str | None = None,
) -> str:
    """One raw-HTML line embedding a standalone interactive scene in Starlight."""
    standalone_href, embed_src = standalone_urls(tag, options, base, lang, version)
    display_title = tag.title or STANDALONE_DEFAULT_TITLES.get(lang, STANDALONE_DEFAULT_TITLES['en'])
    open_label = STANDALONE_OPEN_LABELS.get(lang, STANDALONE_OPEN_LABELS['en'])

    viewport_attrs = ''
    if tag.height is not None:
        viewport_attrs = f' data-vis-fixed-size="1" style="height:{tag.height}px"'
    elif tag.aspect is not None:
        viewport_attrs = (
            f' data-vis-fixed-size="1" style="aspect-ratio:{html.escape(tag.aspect, quote=True)}"'
        )

    esc_lang = html.escape(lang, quote=True)
    esc_standalone = html.escape(standalone_href, quote=True)
    esc_embed = html.escape(embed_src, quote=True)
    esc_title_attr = html.escape(display_title, quote=True)
    esc_title_text = html.escape(display_title)
    esc_open_text = html.escape(open_label)

    return (
        f'<figure class="course-visualization-scene" data-vis-lang="{esc_lang}" '
        f'data-vis-src="{esc_standalone}">'
        f'<div class="course-visualization-scene-bar">'
        f'<span class="course-visualization-scene-title">{esc_title_text}</span>'
        f'<a class="course-visualization-scene-open" href="{esc_standalone}" '
        f'target="_blank" rel="noopener noreferrer">{esc_open_text}</a>'
        f'</div>'
        f'<div class="course-visualization-scene-viewport"{viewport_attrs}>'
        f'<iframe class="course-visualization-scene-iframe" src="{esc_embed}" '
        f'title="{esc_title_attr}" loading="lazy" allowfullscreen></iframe>'
        f'</div>'
        f'</figure>'
    )


def _version_scene_html_assets(
    html_text: str,
    scenes_dir: Path,
    scene_file: Path,
    scene_rel: str,
    hash_cache: dict[Path, str],
) -> str:
    """Append ``?v=<short-hash>`` to local relative asset URLs in a copied scene HTML file."""
    tags = find_start_tags(
        html_text,
        lambda tag, _attrs: tag in {'script', 'link', 'img', 'source'},
    )
    if not tags:
        return html_text
    out: list[str] = []
    cursor = 0
    for tag_info in tags:
        target_attr = 'href' if tag_info.tag == 'link' else 'src'
        if tag_info.tag == 'link':
            attr_map = {k.lower(): (v or '') for k, v in tag_info.attrs}
            rels = set(attr_map.get('rel', '').lower().split())
            if not (rels & {'stylesheet', 'modulepreload', 'preload', 'icon'}):
                continue
        parsed = _parse_start_tag_parts(tag_info.raw, self_closing=tag_info.self_closing)
        if parsed is None:
            continue
        prefix, attrs_slice, closing, spans = parsed
        edits: list[tuple[int, int, str]] = []
        for attr_start, attr_end, name, quote, val in spans:
            if name.lower() != target_attr or val is None:
                continue
            cleaned = html.unescape(val).strip()
            if (not cleaned or cleaned.startswith('#') or cleaned.startswith('/')
                    or cleaned.lower().startswith(_EXTERNAL_SCHEMES)):
                continue
            asset_path, err = _resolve_local_asset(
                scenes_dir, scene_file, cleaned, scene_rel=scene_rel
            )
            if asset_path is None or err is not None:
                continue
            if asset_path not in hash_cache:
                hash_cache[asset_path] = short_content_hash(asset_path)
            digest = hash_cache[asset_path]
            before_frag, frag_sep, frag = cleaned.partition('#')
            path_part, query_sep, query_part = before_frag.partition('?')
            if query_sep and query_part:
                kept = [
                    (k, v)
                    for k, v in urllib.parse.parse_qsl(query_part, keep_blank_values=True)
                    if k.lower() != 'v'
                ]
                kept.append(('v', digest))
                new_url = f'{path_part}?{urllib.parse.urlencode(kept)}'
            else:
                new_url = f'{path_part}?v={digest}'
            if frag_sep:
                new_url += f'#{frag}'
            q = quote or '"'
            escaped_url = html.escape(new_url, quote=True)
            edits.append((attr_start, attr_end, f'{name}={q}{escaped_url}{q}'))
        if not edits:
            continue
        rebuilt_attrs = attrs_slice
        for attr_start, attr_end, replacement in reversed(edits):
            rebuilt_attrs = rebuilt_attrs[:attr_start] + replacement + rebuilt_attrs[attr_end:]
        out.append(html_text[cursor:tag_info.start])
        out.append(f'{prefix}{rebuilt_attrs}{closing}')
        cursor = tag_info.end
    if not out:
        return html_text
    out.append(html_text[cursor:])
    return ''.join(out)


def standalone_hint_js() -> str:
    """Script inside each scene that suggests dragging or tapping its marked elements."""
    return (Path(__file__).parent / 'assets' / RUNTIME_HINT_NAME).read_text(encoding='utf-8')


def _with_hint_script(html_text: str, dest_rel: str) -> str:
    """Load the hint runtime at the end of a copied scene; ``dest_rel`` is its site path."""
    up = '../' * dest_rel.count('/')
    digest = short_bytes_hash(standalone_hint_js().encode('utf-8'))
    script = (f'<script src="{up}{PUBLIC_DIR}/{RUNTIME_ASSET_DIR}/{RUNTIME_HINT_NAME}?v={digest}" '
              'defer></script>\n')
    end = html_text.lower().rfind('</body>')
    return html_text + script if end < 0 else html_text[:end] + script + html_text[end:]


def copy_standalone_scenes(options: VisualizationOptions, repo: Path, public: Path,
                           *, skip_suffixes: tuple[str, ...] = ()) -> None:
    """Copy configured standalone visualization scene files into ``public/<scenes_route>/``.

    Local relative asset URLs inside copied ``.html`` scenes are cache-busted with
    ``?v=<short-hash>`` so updated JS/CSS/images refresh immediately after deployment.
    They also load the built-in hint runtime.
    """
    if options.scenes is None:
        return
    scenes_dir = scene_root(repo, options)
    dest_root = public / Path(*options.scenes_route.strip('/').split('/'))
    hash_cache: dict[Path, str] = {}
    for src_abs, rel in list_scene_files(scenes_dir):
        if rel.endswith(skip_suffixes):
            continue
        target = dest_root / Path(*rel.split('/'))
        target.parent.mkdir(parents=True, exist_ok=True)
        if rel.endswith('.html'):
            try:
                html_text = src_abs.read_text(encoding='utf-8')
            except UnicodeDecodeError:
                target.write_bytes(src_abs.read_bytes())
                continue
            versioned = _version_scene_html_assets(
                html_text, scenes_dir, src_abs, rel, hash_cache
            )
            dest_rel = target.relative_to(public).as_posix()
            target.write_text(_with_hint_script(versioned, dest_rel), encoding='utf-8')
        else:
            target.write_bytes(src_abs.read_bytes())


def standalone_embed_css() -> str:
    """Built-in responsive Starlight styling for embedded standalone visualization scenes."""
    return (
        "/* Generated by course_maintenance for standalone interactive visualizations. */\n"
        ".course-visualization-scene {\n"
        "  margin: 1.25rem 0;\n"
        "  border: 1px solid var(--sl-color-hairline, #383838);\n"
        "  border-radius: 0.5rem;\n"
        "  overflow: hidden;\n"
        "  background: var(--sl-color-bg-nav, transparent);\n"
        "}\n"
        ".course-visualization-scene-bar {\n"
        "  display: flex;\n"
        "  align-items: center;\n"
        "  justify-content: space-between;\n"
        "  gap: 0.75rem;\n"
        "  padding: 0.45rem 0.75rem;\n"
        "  border-bottom: 1px solid var(--sl-color-hairline, #383838);\n"
        "  font-size: 0.85rem;\n"
        "  line-height: 1.3;\n"
        "}\n"
        ".course-visualization-scene-title {\n"
        "  font-weight: 600;\n"
        "  color: var(--sl-color-text, inherit);\n"
        "  min-width: 0;\n"
        "  overflow: hidden;\n"
        "  text-overflow: ellipsis;\n"
        "  white-space: nowrap;\n"
        "}\n"
        ".course-visualization-scene-open {\n"
        "  flex-shrink: 0;\n"
        "  color: var(--sl-color-text-accent, inherit);\n"
        "  text-decoration: none;\n"
        "  font-weight: 500;\n"
        "}\n"
        ".course-visualization-scene-open:hover,\n"
        ".course-visualization-scene-open:focus-visible {\n"
        "  text-decoration: underline;\n"
        "}\n"
        ".course-visualization-scene-viewport {\n"
        "  position: relative;\n"
        "  width: 100%;\n"
        "  aspect-ratio: 16 / 10;\n"
        "  min-height: 360px;\n"
        "  background: var(--sl-color-bg, transparent);\n"
        "}\n"
        ".course-visualization-scene-viewport[style*=\"height:\"] {\n"
        "  aspect-ratio: auto;\n"
        "  min-height: 0;\n"
        "}\n"
        ".course-visualization-scene-viewport[style*=\"aspect-ratio:\"] {\n"
        "  min-height: 0;\n"
        "}\n"
        ".course-visualization-scene-iframe {\n"
        "  display: block;\n"
        "  width: 100%;\n"
        "  height: 100%;\n"
        "  border: 0;\n"
        "}\n"
    )


def standalone_embed_js() -> str:
    """Built-in host bridge syncing Starlight theme, language, visibility, and auto-height."""
    return (
        "/* Generated by course_maintenance for standalone interactive visualizations. */\n"
        "(() => {\n"
        f"  const MIN_H = {MIN_HEIGHT};\n"
        f"  const MAX_H = {MAX_HEIGHT};\n"
        "  function currentTheme() {\n"
        "    const attr = document.documentElement.dataset.theme;\n"
        "    if (attr === 'light' || attr === 'dark') return attr;\n"
        "    return window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches\n"
        "      ? 'light'\n"
        "      : 'dark';\n"
        "  }\n"
        "  function frameLang(iframe) {\n"
        "    const fig = iframe.closest('.course-visualization-scene');\n"
        "    return (fig && fig.dataset.visLang) || document.documentElement.lang || 'en';\n"
        "  }\n"
        "  function isIframeVisible(iframe) {\n"
        "    let details = iframe.closest('details');\n"
        "    while (details) {\n"
        "      if (!details.open) return false;\n"
        "      details = details.parentElement ? details.parentElement.closest('details') : null;\n"
        "    }\n"
        "    return true;\n"
        "  }\n"
        "  function syncIframe(iframe, eventType) {\n"
        "    const theme = currentTheme();\n"
        "    const lang = frameLang(iframe);\n"
        "    try {\n"
        "      const doc = iframe.contentDocument;\n"
        "      if (doc && doc.URL === 'about:blank') return;\n"
        "      if (doc && doc.documentElement) {\n"
        "        doc.documentElement.dataset.theme = theme;\n"
        "        if (lang) doc.documentElement.lang = lang;\n"
        "      }\n"
        "    } catch {}\n"
        "    try {\n"
        "      if (iframe.contentWindow) {\n"
        "        iframe.contentWindow.postMessage(\n"
        "          { type: eventType || 'course-visualization:theme', theme, lang },\n"
        "          window.location.origin\n"
        "        );\n"
        "      }\n"
        "    } catch {}\n"
        "  }\n"
        "  function syncAll(eventType) {\n"
        "    document.querySelectorAll('.course-visualization-scene-iframe').forEach((iframe) => {\n"
        "      syncIframe(iframe, eventType);\n"
        "    });\n"
        "  }\n"
        "  function bindIframes() {\n"
        "    const iframes = document.querySelectorAll('.course-visualization-scene-iframe');\n"
        "    const seenDetails = new Set();\n"
        "    iframes.forEach((iframe) => {\n"
        "      iframe.addEventListener('load', () => syncIframe(iframe, 'course-visualization:theme'));\n"
        "      try {\n"
        "        if (\n"
        "          iframe.contentDocument &&\n"
        "          iframe.contentDocument.readyState === 'complete' &&\n"
        "          iframe.contentDocument.URL !== 'about:blank'\n"
        "        ) {\n"
        "          syncIframe(iframe, 'course-visualization:theme');\n"
        "        }\n"
        "      } catch {}\n"
        "      let details = iframe.closest('details');\n"
        "      while (details) {\n"
        "        if (!seenDetails.has(details)) {\n"
        "          seenDetails.add(details);\n"
        "          const detailEl = details;\n"
        "          detailEl.addEventListener('toggle', () => {\n"
        "            if (detailEl.open) {\n"
        "              detailEl.querySelectorAll('.course-visualization-scene-iframe').forEach((child) => {\n"
        "                if (isIframeVisible(child)) {\n"
        "                  syncIframe(child, 'course-visualization:visible');\n"
        "                }\n"
        "              });\n"
        "            }\n"
        "          });\n"
        "        }\n"
        "        details = details.parentElement ? details.parentElement.closest('details') : null;\n"
        "      }\n"
        "    });\n"
        "  }\n"
        "  window.addEventListener('message', (event) => {\n"
        "    if (event.origin !== window.location.origin || !event.data || typeof event.data !== 'object') {\n"
        "      return;\n"
        "    }\n"
        "    const { type } = event.data;\n"
        "    if (type !== 'course-visualization:resize' && type !== 'course-visualization:ready') {\n"
        "      return;\n"
        "    }\n"
        "    const iframes = document.querySelectorAll('.course-visualization-scene-iframe');\n"
        "    for (const iframe of iframes) {\n"
        "      if (iframe.contentWindow !== event.source) continue;\n"
        "      if (type === 'course-visualization:ready') {\n"
        "        syncIframe(iframe, 'course-visualization:theme');\n"
        "      } else if (typeof event.data.height === 'number' && Number.isFinite(event.data.height)) {\n"
        "        const viewport = iframe.closest('.course-visualization-scene-viewport');\n"
        "        if (viewport && viewport.dataset.visFixedSize !== '1') {\n"
        "          const clamped = Math.max(MIN_H, Math.min(MAX_H, Math.round(event.data.height)));\n"
        "          viewport.style.height = clamped + 'px';\n"
        "          viewport.style.aspectRatio = 'auto';\n"
        "          viewport.style.minHeight = '0';\n"
        "        }\n"
        "      }\n"
        "      break;\n"
        "    }\n"
        "  });\n"
        "  if (typeof MutationObserver !== 'undefined') {\n"
        "    new MutationObserver(() => syncAll('course-visualization:theme')).observe(\n"
        "      document.documentElement,\n"
        "      { attributes: true, attributeFilter: ['data-theme'] }\n"
        "    );\n"
        "  }\n"
        "  if (document.readyState === 'loading') {\n"
        "    document.addEventListener('DOMContentLoaded', bindIframes, { once: true });\n"
        "  } else {\n"
        "    bindIframes();\n"
        "  }\n"
        "})();\n"
    )


def write_standalone_runtime_assets(public: Path) -> None:
    """Write built-in standalone visualization embed CSS/JS into ``public/site-assets/``."""
    target_dir = public / PUBLIC_DIR / RUNTIME_ASSET_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / RUNTIME_CSS_NAME).write_text(standalone_embed_css(), encoding='utf-8')
    (target_dir / RUNTIME_JS_NAME).write_text(standalone_embed_js(), encoding='utf-8')
    (target_dir / RUNTIME_HINT_NAME).write_text(standalone_hint_js(), encoding='utf-8')


def standalone_head_entries(base: str) -> list[dict]:
    """Starlight ``head`` entries for the built-in standalone visualization embed runtime."""
    prefix = f'{base.rstrip("/")}/{PUBLIC_DIR}/{RUNTIME_ASSET_DIR}'
    css_hash = short_bytes_hash(standalone_embed_css().encode('utf-8'))
    js_hash = short_bytes_hash(standalone_embed_js().encode('utf-8'))
    return [
        {'tag': 'link', 'attrs': {'rel': 'stylesheet', 'href': f'{prefix}/{RUNTIME_CSS_NAME}?v={css_hash}'}},
        {'tag': 'script', 'attrs': {'src': f'{prefix}/{RUNTIME_JS_NAME}?v={js_hash}', 'defer': True}},
    ]
