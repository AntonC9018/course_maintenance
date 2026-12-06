"""Course-owned static files shipped with the site and included on every page."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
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


def version_html_asset_urls(
    html_text: str,
    asset_hashes: dict[str, str],
    *,
    attrs: tuple[str, ...] = ('href', 'src'),
) -> str:
    """Rewrite local asset URLs in HTML attributes to include ``?v=<digest>``.

    Preserves the original quote style and optional ``./`` prefix while replacing
    any existing query string on matching asset filenames.
    """
    if not asset_hashes or not attrs:
        return html_text
    attr_group = '|'.join(re.escape(attr) for attr in attrs)
    for asset_name, digest in asset_hashes.items():
        if not digest:
            continue
        pattern = (
            rf'(?<![A-Za-z0-9_-])({attr_group})=(["\'])(\./)?'
            + re.escape(asset_name)
            + r'(\?[^"\']*)?\2'
        )
        html_text = re.sub(
            pattern,
            lambda m, name=asset_name, d=digest: (
                f'{m.group(1)}={m.group(2)}{m.group(3) or ""}{name}?v={d}{m.group(2)}'
            ),
            html_text,
        )
    return html_text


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
