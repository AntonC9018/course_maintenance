"""Optional course-owned visualization policy for C++ traces and standalone web scenes."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

FIELDS = frozenset({
    'templates', 'roots', 'shell', 'traces', 'labels', 'scenes', 'scenes_route',
})
RESERVED_SCENE_ROUTES = frozenset({
    'assets', 'mermaid', 'site-assets', '_astro', 'pagefind', '_pagefind',
})
_ROUTE_RE = re.compile(r'[a-z0-9][a-z0-9/-]*')


@dataclass(frozen=True)
class VisualizationOptions:
    # Directory holding the course's `generate.py` tracer adapter.
    templates: str = 'visualizations'
    roots: tuple[str, ...] = ()
    # Dev shell of the course flake that pins the tracer toolchain.
    shell: str = 'visualizations'
    # Generated, content-addressed traces; cached by CI and never committed.
    traces: str = '.cache/visualizations'
    # Site-link labels per template override (or 'standalone'), then per language.
    labels: dict[str, dict[str, str]] = field(default_factory=dict)
    # Optional directory holding standalone interactive HTML/JS/SVG scenes.
    scenes: str | None = None
    # Public route prefix under the site base for copied standalone scenes.
    scenes_route: str = 'visualizations'
    # Whether compiler-backed C++ trace generation is enabled.
    tracer: bool = True


def contained_path(repo: Path, value: str) -> Path:
    """Reject both lexical escapes and symlinks outside the course repository."""
    if (not isinstance(value, str) or not value or value.strip() != value
            or '\\' in value or value.startswith('/')
            or any(part in {'', '.', '..'} for part in value.split('/'))
            or re.match(r'^[A-Za-z]:', value)):
        raise ValueError(f'visualizations path must be canonical and repository-relative: {value!r}')
    target = repo.joinpath(value)
    if not target.resolve().is_relative_to(repo.resolve()):
        raise ValueError(f'visualizations path escapes the repository: {value!r}')
    return target


def _paths_overlap(a: str, b: str) -> bool:
    return a == b or a.startswith(b + '/') or b.startswith(a + '/')


def parse_visualizations(
    raw: object,
    repo: Path,
    *,
    default_roots: tuple[str, ...] = (),
    reserved_routes: tuple[str, ...] = (),
) -> VisualizationOptions | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError('visualizations must be an object')
    unknown = set(raw) - FIELDS
    if unknown:
        raise ValueError('unknown visualizations fields: ' + ', '.join(sorted(unknown)))
    defaults = VisualizationOptions()

    scenes = raw.get('scenes')
    if scenes is not None:
        scenes_dir = contained_path(repo, scenes)
        if not scenes_dir.is_dir():
            raise ValueError(f'visualizations.scenes is not a directory: {scenes!r}')

    if 'scenes_route' in raw:
        if scenes is None:
            raise ValueError('visualizations.scenes_route requires visualizations.scenes')
        scenes_route = raw['scenes_route']
        if (not isinstance(scenes_route, str) or not scenes_route
                or scenes_route.strip() != scenes_route
                or '\\' in scenes_route or scenes_route.startswith('/')
                or scenes_route.endswith('/')
                or any(part in {'', '.', '..'} for part in scenes_route.split('/'))
                or not _ROUTE_RE.fullmatch(scenes_route)):
            raise ValueError('visualizations.scenes_route must be a canonical lowercase route')
    else:
        scenes_route = defaults.scenes_route

    if scenes is not None:
        top_segment = scenes_route.split('/', 1)[0].casefold()
        if top_segment in RESERVED_SCENE_ROUTES:
            raise ValueError(f'visualizations.scenes_route collides with a reserved route: {scenes_route!r}')
        folded_route = scenes_route.casefold()
        for route in reserved_routes:
            norm = route.strip('/')
            if norm and _paths_overlap(folded_route, norm.casefold()):
                raise ValueError(
                    f'visualizations.scenes_route {scenes_route!r} overlaps configured route {norm!r}'
                )

    has_tracer_fields = any(key in raw for key in ('templates', 'shell', 'traces'))
    tracer = (scenes is None) or has_tracer_fields

    if 'roots' in raw:
        roots_raw = raw['roots']
        if not isinstance(roots_raw, list) or not roots_raw or any(not isinstance(p, str) for p in roots_raw):
            raise ValueError('visualizations.roots must be a non-empty list of relative directories')
        if len(roots_raw) != len(set(roots_raw)):
            raise ValueError('visualizations.roots must not contain duplicates')
        roots = tuple(roots_raw)
    elif scenes is not None and default_roots:
        roots = tuple(default_roots)
    else:
        raise ValueError('visualizations.roots must be a non-empty list of relative directories')

    templates = raw.get('templates', defaults.templates)
    traces = raw.get('traces', defaults.traces)
    shell = raw.get('shell', defaults.shell)
    if not isinstance(shell, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]*', shell):
        raise ValueError('visualizations.shell must name a dev shell of the course flake')
    labels = _parse_labels(raw.get('labels', {}))
    paths_to_check = [*roots, templates, traces] if tracer else list(roots)
    for value in paths_to_check:
        contained_path(repo, value)
    if tracer and scenes is not None:
        scenes_resolved = contained_path(repo, scenes).resolve()
        templates_resolved = contained_path(repo, templates).resolve()
        traces_resolved = contained_path(repo, traces).resolve()
        if scenes_resolved == templates_resolved or templates_resolved.is_relative_to(scenes_resolved):
            raise ValueError(
                'visualizations.scenes must not equal or contain visualizations.templates '
                '(use a subdirectory such as visualizations/scenes)'
            )
        if scenes_resolved.is_relative_to(traces_resolved) or traces_resolved.is_relative_to(scenes_resolved):
            raise ValueError('visualizations.scenes must not overlap visualizations.traces')
    for root in roots:
        # A mistyped root would match no lessons and silently check nothing.
        if not (repo / root).is_dir():
            raise ValueError(f'visualizations.roots entry is not a directory: {root!r}')
    for i, root in enumerate(roots):
        if any(root.startswith(other + '/') or other.startswith(root + '/')
               for other in roots[:i]):
            raise ValueError('visualizations.roots must not overlap')
    return VisualizationOptions(
        templates=templates,
        roots=roots,
        shell=shell,
        traces=traces,
        labels=labels,
        scenes=scenes,
        scenes_route=scenes_route,
        tracer=tracer,
    )


def _parse_labels(raw: object) -> dict[str, dict[str, str]]:
    """Labels must stay one line of link text, so they cannot break the Markdown link."""
    if not isinstance(raw, dict):
        raise ValueError('visualizations.labels must map template names to language labels')
    for template, by_language in raw.items():
        if not re.fullmatch(r'[a-z][a-z0-9-]*', template) or not isinstance(by_language, dict):
            raise ValueError(f'visualizations.labels.{template} must map languages to labels')
        for language, label in by_language.items():
            if not isinstance(label, str) or not label.strip() or re.search(r'[\[\]\\\n\r]', label):
                raise ValueError(f'visualizations.labels.{template}.{language} must be one line '
                                 'of text without brackets or backslashes')
    return {template: dict(by_language) for template, by_language in raw.items()}
