"""Published notes of course videos (optional ``videos`` in ``course-publishing.json``).

Each managed video folder below ``videos.root`` holds one ``notes.<language>.md`` per
language and ``internal/video.json`` with the video's YouTube ID. Notes are generated
files, so nothing is written into them: they carry no ``slug:`` or backlink, and their
page address comes from the YouTube ID. The address therefore survives renumbering and
renaming a folder. Only the notes in the site's own languages become pages.

Interactive scenes stay in the video folder (``internal/scenes/``) and are copied into
the site when it is built.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
import json
from pathlib import Path
import re
import urllib.parse

from maintenance.patterns import FENCE_RE, LINK_RE

from .visualization_config import VisualizationOptions, contained_path

FIELDS = frozenset({'root', 'route', 'link_labels'})
NOTES_LINK_LABELS = {'en': 'notes', 'ru': 'конспект'}
SCENES_ROUTE = 'video-scenes'
# Scene directories also hold sources that only the authoring tools use.
UNPUBLISHED_SCENE_SUFFIXES = ('.py', '.json')

_NOTES_NAME = re.compile(r'^notes\.([^.]+)\.md$')
_ROUTE = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')
_VIDEO_ID = re.compile(r'^[A-Za-z0-9_-]{11}$')
_YOUTUBE_HOSTS = frozenset({'youtube.com', 'www.youtube.com', 'm.youtube.com'})
_CODE_SPAN = re.compile(r'(`+)(.+?)(?<!`)\1(?!`)')
_HEADING = re.compile(r'^ {0,3}#{1,6}(?:\s|$)')


@dataclass(frozen=True)
class VideoNotesOptions:
    # Directory of course folders, each holding numbered video folders.
    root: str = 'videos'
    # First route segment after the language.
    route: str = 'videos'
    # Text of the link added after a lesson's link to a video, per language.
    link_labels: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class VideoNote:
    path: Path
    folder: str
    language: str
    video_id: str
    # Page address without its language.
    route: str
    # The video's title: names the page when the notes have several H1 sections.
    title: str | None


def parse_videos(raw: object, repo: Path, languages) -> VideoNotesOptions | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError('videos must be an object')
    unknown = set(raw) - FIELDS
    if unknown:
        raise ValueError('unknown videos fields: ' + ', '.join(sorted(unknown)))
    defaults = VideoNotesOptions()
    root = raw.get('root', defaults.root)
    try:
        contained_path(repo, root)
    except ValueError as exc:
        raise ValueError(f'videos.root must be a relative directory inside the course: {root!r}') from exc
    for language in languages:
        if (root == language.root or root.startswith(language.root + '/')
                or language.root.startswith(root + '/')):
            raise ValueError(f'videos.root {root!r} overlaps language root {language.root!r}')
    route = raw.get('route', defaults.route)
    if not isinstance(route, str) or not _ROUTE.fullmatch(route):
        raise ValueError('videos.route must be one lowercase kebab-case segment')
    labels = raw.get('link_labels', {})
    codes = {language.code for language in languages}
    if not isinstance(labels, dict) or set(labels) - codes:
        raise ValueError('videos.link_labels must map site languages to labels')
    for code, label in labels.items():
        if not isinstance(label, str) or not label.strip() or re.search(r'[\[\]\\\n\r]', label):
            raise ValueError(f'videos.link_labels.{code} must be one line of text '
                             'without brackets or backslashes')
    return VideoNotesOptions(root=root, route=route, link_labels=dict(labels))


def _slug(text: str) -> str:
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')


def _video(folder: Path, repo: Path) -> tuple[str, str | None]:
    """The YouTube ID and title of the video a folder belongs to."""
    path = folder / 'internal' / 'video.json'
    where = path.relative_to(repo).as_posix()
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError(f'{where}: cannot read the video ID of published notes: {exc}') from exc
    value = data.get('courseVideoId') if isinstance(data, dict) else None
    if not isinstance(value, str) or not _VIDEO_ID.fullmatch(value):
        raise ValueError(f'{where}: courseVideoId must be a YouTube video ID')
    upload = data.get('currentUpload')
    title = upload.get('title') if isinstance(upload, dict) else None
    return value, title.strip() if isinstance(title, str) and title.strip() else None


def find_notes(repo: Path, options: VideoNotesOptions, codes) -> list[VideoNote]:
    """Notes in the site's languages, in folder order. A course may have none yet."""
    repo = repo.resolve()
    root = contained_path(repo, options.root)
    if not root.is_dir():
        return []
    notes = []
    for path in sorted(root.rglob('notes.*.md')):
        match = _NOTES_NAME.fullmatch(path.name)
        inner = path.relative_to(root).parts[:-1]
        if match is None or match[1] not in codes or not inner or 'internal' in inner:
            continue
        if not path.resolve().is_relative_to(repo):
            raise ValueError(f'{path}: notes symlink escapes the course repository')
        video_id, title = _video(path.parent, repo)
        # The last folder names the video, which its ID already identifies.
        segments = [options.route, *(_slug(part) for part in inner[:-1]), _slug(video_id)]
        if not all(segments):
            raise ValueError(f'{path.relative_to(repo).as_posix()}: folder names above the video '
                             'folder need Latin letters or digits to form a page address')
        notes.append(VideoNote(
            path=path.resolve(),
            folder=path.parent.relative_to(repo).as_posix(),
            language=match[1],
            video_id=video_id,
            route='/'.join(segments),
            title=title,
        ))
    return notes


def config_notes(repo: Path, config) -> list[VideoNote]:
    options = getattr(config, 'videos', None)
    if options is None:
        return []
    return find_notes(repo, options, {language.code for language in config.languages})


def note_visualizations(repo: Path, config, note: VideoNote) -> VisualizationOptions:
    """Visualization options for one page of notes: its scenes live in its video folder."""
    base = config.visualizations or VisualizationOptions(tracer=False)
    scenes = f'{note.folder}/internal/scenes'
    if not contained_path(repo, scenes).is_dir():
        return replace(base, scenes=None)
    return replace(base, scenes=scenes, scenes_route=f'{SCENES_ROUTE}/{note.route}')


def scene_sources(repo: Path, config) -> list[VisualizationOptions]:
    """Scene directories to copy into the site: one per video whose notes embed a scene."""
    from .visualization_tags import scan_document
    found = {}
    for note in config_notes(repo, config):
        options = note_visualizations(repo, config, note)
        if options.scenes is None or options.scenes in found:
            continue
        if any(tag.is_standalone
               for tag in scan_document(note.path.read_text(encoding='utf-8')).tags):
            found[options.scenes] = options
    return list(found.values())


def youtube_id(url: str) -> str | None:
    """The video a YouTube watch or share link opens."""
    parts = urllib.parse.urlsplit(url)
    if parts.hostname == 'youtu.be':
        value = parts.path.strip('/').split('/')[0]
    elif parts.hostname in _YOUTUBE_HOSTS and parts.path == '/watch':
        value = urllib.parse.parse_qs(parts.query).get('v', [''])[0]
    else:
        return None
    return value if _VIDEO_ID.fullmatch(value) else None


def with_note_links(text: str, notes: dict[str, str], label: str) -> str:
    """Follow a lesson's first link to each video with a link to that video's notes.

    ``notes`` maps YouTube IDs to page addresses. Code and headings are left alone, and
    so is a video whose notes the page already links to.
    """
    done = {video_id for video_id, url in notes.items() if f']({url}' in text}
    if len(done) == len(notes):
        return text
    out = []
    fenced = False
    for line in text.split('\n'):
        if FENCE_RE.match(line):
            fenced = not fenced
        elif not fenced and not _HEADING.match(line):
            code = [match.span() for match in _CODE_SPAN.finditer(line)]

            def add(match: re.Match[str]) -> str:
                video_id = youtube_id(match[2])
                if (video_id not in notes or video_id in done or match[1].startswith('!')
                        or any(start <= match.start() < end for start, end in code)):
                    return match[0]
                done.add(video_id)
                return f'{match[0]} ([{label}]({notes[video_id]}))'

            line = LINK_RE.sub(add, line)
        out.append(line)
    return '\n'.join(out)


def note_link_label(options: VideoNotesOptions, language: str) -> str:
    return options.link_labels.get(language) or NOTES_LINK_LABELS.get(
        language, NOTES_LINK_LABELS['en'])
