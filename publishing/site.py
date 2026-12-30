"""Static site build via the pinned Astro Starlight renderer (SITE-1..16 + DIAG).

Orchestration for ``publish.py site build`` (issues #11 Mermaid excluded,
#12 Mermaid + compatibility). Stdlib-only Python; the Node toolchain is
invoked via subprocess and is mockable in unit tests (no npm required for
config-generation tests).

Pipeline (after shared validation identical to ``projection build``):

1. In-memory projection via :mod:`publishing.projection`
   (``collect_projection_data`` incl. DIAG-1 static Mermaid SVGs).
2. Navigation data via :mod:`publishing.navigation` (sidebars, lab
   pagination, redirects, base, GitHub blob URLs).
3. Renderer-only frontmatter augmentation of the in-memory projection:
   lab ``prev``/``next`` (explicit, SITE-11) and per-page ``editUrl``
   (blob URL, SITE-12). Non-lab pages keep sidebar-order pagination
   (no overrides). ``sidebar.order`` from the projection is preserved
   (SITE-9).
4. Write the Astro project below ``--out`` (outside the course repo):
   projected docs (mermaid fences already inline static SVGs, DIAG-1),
   static Mermaid SVGs under ``mermaid/`` + ``public/mermaid/`` (DIAG-1,
   never committed, DIAG-3), copied images, ``nav.json``,
   ``site-nav.json`` (per-locale sidebars + lab sequences,
   snapshot-friendly), ``astro.config.mjs`` (SITE-1..8, SITE-13, no Mermaid
   client JS per DIAG-3), ``package.json`` (pinned versions incl. Mermaid +
   Playwright/Chromium, SITE-1/DIAG-1), ``src/content.config.ts``,
   ``src/content/i18n/*.json`` (localized View on GitHub, SITE-12),
   ``public/.nojekyll`` (Pagefind ``_pagefind`` under Pages).
5. Invoke the pinned toolchain (``npm ci`` when ``node_modules`` is
   missing, then ``npm run build``) with ``SITE_BASE``/cwd set to the
   output directory. On missing npm or failed install/build, return a
   clear error without guessing (offline-friendly; unit tests mock this
   step). A successful build leaves static HTML in ``<out>/dist/`` with
   trailing-slash URLs under the project base (SITE-2). Built output is
   inspected for forbidden Mermaid client JS (DIAG-3).

No fallback lesson files are ever generated (SITE-3); locale roots have
no starter pages (only Astro ``redirects``). Indexless sidebar groups get
no listing pages either (SITE-10); their routes are Astro ``redirects``
to the first descendant lesson (SITE-15), which Astro materializes as
redirect pages in ``dist/`` exactly as for the ``/en/`` root redirect.
No views/presentation controls or placeholders are emitted (SITE-14).
No Mermaid client JS is shipped and no SVGs are committed (DIAG-3).
"""

from __future__ import annotations

import html
from html.parser import HTMLParser
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .options import PLAYGROUND_REQUIRED_FILES
from .seo import derive_description, robots_txt, verification_files
from .site_assets import (
    _lf_line_starts,
    copy_site_assets,
    find_start_tags,
    head_entries,
    set_start_tag_attr,
    short_bytes_hash,
    version_html_asset_urls,
)
from .visualization_config import contained_path
from .video_notes import UNPUBLISHED_SCENE_SUFFIXES, scene_sources
from .visualization_scenes import (
    copy_standalone_scenes,
    standalone_head_entries,
    write_standalone_runtime_assets,
)

PINNED_VERSIONS = {
    # Proven by the compatibility suite (representative lessons with
    # nested details, C++ angle brackets, `$`code`$`/`$$` math, static
    # Mermaid SVGs, tables, images, nested routes, rewritten links and the
    # Pages project base). Exact pins, no ranges; lock file committed
    # under renderer/.
    "astro": "7.3.2",
    "@astrojs/starlight": "0.42.1",
    "@astrojs/markdown-remark": "7.3.1",
    "remark-math": "6.0.0",
    "rehype-katex": "7.0.1",
    "katex": "0.16.47",
    # DIAG-1: Mermaid static rendering via pinned Playwright/Chromium.
    # mermaid 10.9.3: last 10.x stable, Node 18 compatible, render() API
    # stable for flowchart/sequence/class/state/er/gantt/pie/mindmap.
    # playwright 1.48.2 bundles Chromium 130.0.6723.19 (see PINNED_BROWSERS).
    "mermaid": "10.9.3",
    "playwright": "1.48.2",
}

PINNED_BROWSERS = {
    # Chromium revision bundled with playwright 1.48.2 (DIAG-1). Pinned
    # here for CI cache keys (CI-8) and smoke-test reproducibility; the
    # actual browser is installed via `npx playwright install chromium`
    # which resolves to this build for the pinned playwright version.
    # Never cached as authoritative output, only as runtime.
    "chromium": "130.0.6723.19",
}

RENDERER_DIR_NAME = "renderer"



def renderer_dir() -> Path:
    return Path(__file__).resolve().parent.parent / RENDERER_DIR_NAME


def astro_base(identity) -> str:
    from .navigation import get_site_and_base
    return get_site_and_base(identity)[1]


def astro_site(identity) -> str:
    from .navigation import get_site_and_base
    return get_site_and_base(identity)[0]


def edit_link_base(identity) -> str:
    return f"{identity.github_url}/blob/{identity.default_branch or 'master'}/"


def _js_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def generate_package_json() -> dict:
    v = PINNED_VERSIONS
    return {
        "name": "course-site",
        "private": True,
        "version": "0.0.0",
        "type": "module",
        "scripts": {
            "dev": "astro dev",
            "build": "astro build",
            "preview": "astro preview",
        },
        "dependencies": {
            "astro": v["astro"],
            "@astrojs/starlight": v["@astrojs/starlight"],
            "@astrojs/markdown-remark": v["@astrojs/markdown-remark"],
            "remark-math": v["remark-math"],
            "rehype-katex": v["rehype-katex"],
            "katex": v["katex"],
            "mermaid": v["mermaid"],
            "playwright": v["playwright"],
        },
    }


def generate_content_config() -> str:
    return (
        "import { defineCollection } from 'astro:content';\n"
        "import { docsLoader, i18nLoader } from '@astrojs/starlight/loaders';\n"
        "import { docsSchema, i18nSchema } from '@astrojs/starlight/schema';\n"
        "\n"
        "export const collections = {\n"
        "  docs: defineCollection({ loader: docsLoader(), "
        "schema: docsSchema() }),\n"
        "  i18n: defineCollection({ loader: i18nLoader(), "
        "schema: i18nSchema() }),\n"
        "};\n"
    )


def generate_katex_css() -> str:
    """Renderer-only KaTeX stylesheet (rehype-katex output needs it).

    Without this, ``.katex-mathml`` (the accessible MathML copy) is not
    visually hidden, so every formula appears twice (MathML + HTML).
    Bundled via Starlight ``customCss`` so fonts resolve from the pinned
    ``katex`` package offline (no CDN).

    KaTeX draws stretchy marks (the arrow of ``\\vec``) as SVGs inside
    zero-width boxes. Starlight's ``svg { max-width: 100% }`` would shrink
    them to nothing.
    """
    return (
        "/* Generated by course_maintenance `site build` (KaTeX CSS). */\n"
        "/* rehype-katex emits MathML + HTML; this hides the MathML copy. */\n"
        '@import "katex/dist/katex.min.css";\n'
        ".katex svg { max-width: none; }\n"
    )


def _sidebar_to_js(sidebar: list, indent: int = 4) -> str:
    """Render Starlight sidebar Python data as JS source (deterministic)."""
    pad = " " * indent

    def render(node, level: int) -> str:
        p = " " * (indent + level * 2)
        if "slug" in node and "items" not in node:
            parts = [f"{p}slug: {json.dumps(node['slug'], ensure_ascii=False)}"]
            if "label" in node:
                parts.append(
                    f"{p}label: {json.dumps(node['label'], ensure_ascii=False)}")
            if "translations" in node:
                trans = json.dumps(node["translations"],
                                   ensure_ascii=False, sort_keys=True)
                parts.append(f"{p}translations: {trans}")
            inner = ",\n".join(parts)
            return p + "{\n" + inner + f"\n{p[:-2]}" + "}"
        if "link" in node and "items" not in node:
            parts = [
                f"{p}label: {json.dumps(node['label'], ensure_ascii=False)}",
                f"{p}link: {json.dumps(node['link'], ensure_ascii=False)}",
            ]
            if "translations" in node and node["translations"]:
                trans = json.dumps(node["translations"],
                                   ensure_ascii=False, sort_keys=True)
                parts.append(f"{p}translations: {trans}")
            if "attrs" in node and node["attrs"]:
                attrs = json.dumps(node["attrs"],
                                   ensure_ascii=False, sort_keys=True)
                parts.append(f"{p}attrs: {attrs}")
            inner = ",\n".join(parts)
            return p + "{\n" + inner + f"\n{p[:-2]}" + "}"
        # group
        lines = [p + "{"]
        lines.append(
            f"{p}  label: {json.dumps(node['label'], ensure_ascii=False)},")
        if "translations" in node:
            trans = json.dumps(node["translations"],
                               ensure_ascii=False, sort_keys=True)
            lines.append(f"{p}  translations: {trans},")
        lines.append(f"{p}  collapsed: true,")
        lines.append(f"{p}  items: [")
        for child in node.get("items", []):
            lines.append(render(child, level + 2) + ",")
        lines.append(f"{p}  ],")
        lines.append(p + "}")
        return "\n".join(lines)

    lines = ["["]
    for item in sidebar:
        lines.append(render(item, 1) + ",")
    lines.append(" " * (indent - 2) + "]")
    return "\n".join(lines)


def generate_astro_config(config, identity, starlight_sidebar,
                           redirects: dict[str, str]) -> str:
    """Render the per-course ``astro.config.mjs`` (SITE-1..8, SITE-13 + DIAG)."""
    from .navigation import VIEW_ON_GITHUB_LABELS  # noqa: F401 (doc link)

    site = astro_site(identity)
    base = astro_base(identity)
    titles = {l.code: config.site_title[l.code] for l in config.languages}
    locales_js = ",\n".join(
        f"      {json.dumps(l.code)}: "
        f"{{ label: {json.dumps(l.label, ensure_ascii=False)} }}"
        for l in config.languages)
    sidebar_js = _sidebar_to_js(starlight_sidebar, indent=8)
    # Astro prefixes redirect sources with `base` but leaves targets as-is,
    # so targets must include the project base explicitly (SITE-2), e.g.
    # base /R/ + logical /en/.../ -> /R/en/.../. `get_redirects` returns
    # logical (base-less) targets for snapshot testing; config adds base.
    base_prefix = base.rstrip("/")
    redirects_js = ",\n".join(
        f"    {json.dumps(k)}: {json.dumps(base_prefix + v)}"
        for k, v in sorted(redirects.items()))
    pg = getattr(config, "playground", None)
    vis = getattr(config, "visualizations", None)
    entries = list(head_entries(config.site_assets, base, config.course_repo))
    if pg is not None:
        pg_url = base_prefix + "/" + pg.route.strip("/") + "/"
        entries.append({"tag": "meta", "attrs": {"name": "cv-playground-url", "content": pg_url}})
    if (vis is not None and vis.scenes is not None) or scene_sources(config.course_repo, config):
        entries.extend(standalone_head_entries(base))
    head_rendered = json.dumps(entries, ensure_ascii=False)
    lines = [
        "import { defineConfig } from 'astro/config';",
        "import starlight from '@astrojs/starlight';",
        "import remarkMath from 'remark-math';",
        "import rehypeKatex from 'rehype-katex';",
        "",
        "// Generated by course_maintenance `site build` (issues #11-12).",
        "// Pinned toolchain versions live in package.json + package-lock.json",
        "// under renderer/ (SITE-1, DIAG-1: astro/starlight/math + mermaid +",
        "// playwright/chromium). Do not edit by hand.",
        "// Mermaid fences are pre-rendered to static SVGs (DIAG-1); no",
        "// Mermaid client JavaScript is shipped (DIAG-3).",
        f"// Site titles: {', '.join(f'{k}={v!r}' for k, v in sorted(titles.items()))}",
        f"// Pages: {identity.pages_url}",
        f"// Base: {base}",
        "export default defineConfig({",
        f"  site: {json.dumps(site)},",
        f"  base: {json.dumps(base)},",
        "  trailingSlash: 'always',",
        "  output: 'static',",
        "  redirects: {",
        redirects_js + ("," if redirects_js else ""),
        "  },",
        "  markdown: {",
        "    remarkPlugins: [remarkMath],",
        "    rehypePlugins: [rehypeKatex],",
        "  },",
        "  integrations: [",
        "    starlight({",
        f"      title: {json.dumps(titles, ensure_ascii=False, sort_keys=True)},",
        f"      defaultLocale: {json.dumps(config.default_language)},",
        "      locales: {",
        locales_js + ("," if locales_js else ""),
        "      },",
        "      sidebar: ",
        sidebar_js + ",",
        f"      editLink: {{ baseUrl: {json.dumps(edit_link_base(identity))} }},",
        "      pagefind: true,",
        "      pagination: true,",
        "      customCss: ['./src/styles/custom.css'],",
        f"      head: {head_rendered},",
        "      // KaTeX CSS via customCss hides the MathML copy (else formulas",
        "      // appear duplicated: MathML + HTML). Fonts bundle from the",
        "      // pinned katex package, no CDN.",
        "      // Default theme/layout/typography/responsive/outline retained",
        "      // (SITE-5); groups collapsed via sidebar data (SITE-8);",
        "      // current-page highlight, ancestor expansion and scroll",
        "      // persistence are Starlight defaults (no custom code).",
        "      // No views/presentation controls or placeholders (SITE-14).",
        "    }),",
        "  ],",
        "});",
        "",
    ]
    return "\n".join(lines)


def _split_frontmatter(text: str):
    # Reuse the canonical frontmatter splitter (no duplication).
    from .metadata import split_frontmatter as _split
    has_fm, _end, fm_lines, rest_lines, _all = _split(text)
    if not has_fm:
        return False, [], text.splitlines()
    return True, fm_lines, rest_lines


def _has_frontmatter_key(line: str, key: str) -> bool:
    name, colon, value = line.partition(":")
    return (bool(colon) and (not value or value[0] in " \t")
            and name.rstrip(" \t") in (key, f"'{key}'", f'"{key}"'))


def _upsert_frontmatter(fm_lines: list[str], key: str, value: str) -> list[str]:
    """Set ``key: value`` in frontmatter (top-level, replace if present)."""
    out = list(fm_lines)
    for i in range(1, len(out) - 1):
        if _has_frontmatter_key(out[i], key):
            out[i] = f"{key}: {value}"
            return out
    out.insert(len(out) - 1, f"{key}: {value}")
    return out


def _format_prev_next(link: str | None, label: str | None):
    if link is None:
        return "false"
    if label:
        return f"{{ link: {json.dumps(link)}, label: {json.dumps(label, ensure_ascii=False)} }}"
    return json.dumps(link)


def augment_projection_files(files: dict[str, str], nav: list[dict],
                             identity, repo, config=None) -> dict[str, str]:
    """Inject lab prev/next + per-page editUrl (SITE-11/SITE-12, SITE-16).

    ``files`` maps ``src/content/docs/<slug>.md`` to text (in-memory
    projection). Returns a new dict; inputs unchanged. Non-lab pages keep
    sidebar-order pagination (no prev/next keys). Lab prev/next labels
    use SITE-16 display labels so they match the sidebar.
    """
    from .navigation import (
        github_blob_url, is_lab_slug, lab_display_label, lab_pagination)

    base = astro_base(identity).rstrip("/")
    by_slug = {e["slug"]: e for e in nav}
    title_by_slug = {e["slug"]: e.get("title", "") for e in nav}
    source_by_slug = {}
    for e in nav:
        # nav has ``source`` repo_rel; fall back to output-derived.
        source_by_slug[e["slug"]] = e.get("source", "")

    def display_label(slug: str) -> str:
        return lab_display_label(
            slug, source_by_slug.get(slug, ""),
            title_by_slug.get(slug, ""), config)

    pag = lab_pagination(nav, config)
    out: dict[str, str] = {}
    for rel, text in files.items():
        # rel = src/content/docs/<slug>.md
        prefix = "src/content/docs/"
        slug = rel[len(prefix):-3] if rel.startswith(prefix) and rel.endswith(".md") else None
        if slug is None or slug not in by_slug:
            out[rel] = text
            continue
        has_fm, fm_lines, rest = _split_frontmatter(text)
        if not has_fm:
            fm_lines = ["---", f"title: {title_by_slug.get(slug, slug)}", "---"]
        # SITE-12: per-page blob URL (normal rendered source page).
        repo_rel = source_by_slug.get(slug, "")
        if repo_rel:
            blob = github_blob_url(identity, repo_rel)
            fm_lines = _upsert_frontmatter(fm_lines, "editUrl", json.dumps(blob))
        # Search snippet: keep an authored description, else derive one.
        if not any(_has_frontmatter_key(line, "description")
                   for line in fm_lines[1:-1]):
            description = derive_description(
                title_by_slug.get(slug, ""), "\n".join(rest))
            fm_lines = _upsert_frontmatter(
                fm_lines, "description",
                json.dumps(description, ensure_ascii=False))
        # SITE-11: explicit lab pagination; non-lab untouched.
        if is_lab_slug(slug, config) and slug in pag:
            prev_slug = pag[slug]["prev"]
            next_slug = pag[slug]["next"]

            def page_url(s: str) -> str:
                return f"{base}/{s}/"

            prev_label = display_label(prev_slug) if prev_slug else None
            next_label = display_label(next_slug) if next_slug else None
            prev_val = _format_prev_next(
                page_url(prev_slug) if prev_slug else None, prev_label)
            next_val = _format_prev_next(
                page_url(next_slug) if next_slug else None, next_label)
            fm_lines = _upsert_frontmatter(fm_lines, "prev", prev_val)
            fm_lines = _upsert_frontmatter(fm_lines, "next", next_val)
        if rest:
            out[rel] = "\n".join(fm_lines) + "\n" + "\n".join(rest).rstrip("\n") + "\n"
        else:
            out[rel] = "\n".join(fm_lines) + "\n"
    return out


def write_site_project(out_dir: Path, files: dict[str, str], copy_list,
                       nav: list[dict], per_locale: dict, lab_sequences: dict,
                       config, identity, starlight_sidebar,
                       redirects: dict[str, str]) -> None:
    """Write the Astro project below out_dir (deterministic, no timestamps).

    ``files`` includes projected Markdown plus static Mermaid SVGs under
    ``mermaid/`` (DIAG-1). SVGs are mirrored to ``public/mermaid/`` so the
    real Astro build copies them to ``dist/mermaid/`` for smoke tests;
    projected Markdown already embeds the same SVG inline (no client JS,
    DIAG-3).
    """
    from .navigation import source_label

    out_dir.mkdir(parents=True, exist_ok=True)
    for rel in sorted(files):
        dest = out_dir / Path(*rel.split("/"))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(files[rel], encoding="utf-8")
    # Mirror static SVGs for serving (public/ -> dist/ via Astro).
    for rel in sorted(files):
        if rel.startswith("mermaid/") and rel.endswith(".svg"):
            # rel is mermaid/<flat>.svg -> public/mermaid/<flat>.svg
            pub = out_dir / "public" / Path(*rel.split("/"))
            pub.parent.mkdir(parents=True, exist_ok=True)
            pub.write_text(files[rel], encoding="utf-8")
    for _src_abs, copy_rel in sorted(copy_list, key=lambda t: t[1]):
        # Images served from public/ below the Pages base (SITE-2);
        # markdown references /<repo>/assets/... (see links.resolve_link).
        dest = out_dir / "public" / Path(*copy_rel.split("/"))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(Path(_src_abs).read_bytes())
    (out_dir / "nav.json").write_text(
        json.dumps(nav, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    (out_dir / "site-nav.json").write_text(
        json.dumps({"sidebar": per_locale, "lab_sequences": lab_sequences,
                    "redirects": redirects,
                    "base": astro_base(identity),
                    "site": astro_site(identity)},
                   ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    (out_dir / "astro.config.mjs").write_text(
        generate_astro_config(config, identity, starlight_sidebar, redirects),
        encoding="utf-8")
    (out_dir / "package.json").write_text(
        json.dumps(generate_package_json(), indent=2, sort_keys=True) + "\n",
        encoding="utf-8")
    # Reuse the committed lock file when present (SITE-1 reproducibility).
    lock_src = renderer_dir() / "package-lock.json"
    if lock_src.is_file():
        shutil.copyfile(lock_src, out_dir / "package-lock.json")
    # Content collections (docs + i18n) for Starlight.
    cfg_path = out_dir / "src" / "content.config.ts"
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(generate_content_config(), encoding="utf-8")
    # KaTeX stylesheet for math (rehype-katex needs its CSS, else MathML
    # copy stays visible and formulas look duplicated).
    styles_dir = out_dir / "src" / "styles"
    styles_dir.mkdir(parents=True, exist_ok=True)
    (styles_dir / "custom.css").write_text(
        generate_katex_css(), encoding="utf-8")
    i18n_dir = out_dir / "src" / "content" / "i18n"
    i18n_dir.mkdir(parents=True, exist_ok=True)
    for lang in [l.code for l in config.languages]:
        label = source_label(lang, config)
        (i18n_dir / f"{lang}.json").write_text(
            json.dumps({"page.editLink": label},
                       ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
    public = out_dir / "public"
    # Static files every site ships: .nojekyll and the favicon Starlight links.
    shutil.copytree(renderer_dir() / "public", public, dirs_exist_ok=True)
    (public / "robots.txt").write_text(
        robots_txt(astro_site(identity), astro_base(identity)),
        encoding="utf-8")
    for name, content in verification_files(
            config.google_site_verification).items():
        (public / name).write_text(content, encoding="utf-8")
    copy_site_assets(config.site_assets, config.course_repo, public)
    vis = getattr(config, "visualizations", None)
    if vis is not None and vis.scenes is not None:
        copy_standalone_scenes(vis, config.course_repo, public)
        write_standalone_runtime_assets(public)
    video_scenes = scene_sources(config.course_repo, config)
    for options in video_scenes:
        copy_standalone_scenes(options, config.course_repo, public,
                               skip_suffixes=UNPUBLISHED_SCENE_SUFFIXES)
    if video_scenes:
        write_standalone_runtime_assets(public)
    pg = getattr(config, "playground", None)
    if pg is not None:
        _copy_playground_files(pg, config.course_repo, public)
    dist_dir = out_dir / "dist"
    dist_dir.mkdir(parents=True, exist_ok=True)
    keep = dist_dir / ".gitkeep"
    if not any(dist_dir.iterdir()):
        keep.write_bytes(b"")


_PLAYGROUND_VERSIONED_ASSETS = ("player.css", "playground.css", "playground.js")
_PLAYGROUND_WORKER_ASSET = "clang-worker.js"
_PLAYER_CSS_HREF_RE = re.compile(r"^(?:\./)?player\.css(?:\?.*)?$", re.IGNORECASE)


def _rewrite_playground_html(
    html_text: str,
    asset_hashes: dict[str, str],
    worker_digest: str | None,
) -> str:
    """Cache-bust playground CSS/JS references and inject a versioned worker URL."""
    html_text = version_html_asset_urls(html_text, asset_hashes)
    if worker_digest:
        roots = find_start_tags(
            html_text,
            lambda _tag, attrs: dict(attrs).get("id") == "playground-root",
        )
        if roots:
            root = roots[0]
            updated = set_start_tag_attr(
                root.raw,
                "data-worker-url",
                f"./{_PLAYGROUND_WORKER_ASSET}?v={worker_digest}",
                self_closing=root.self_closing,
            )
            html_text = html_text[: root.start] + updated + html_text[root.end :]
    return html_text


def _copy_playground_files(pg, course_repo: Path, public: Path) -> None:
    """Copy playground assets into ``public/<pg.route>/`` with content-hashed URLs."""
    pg_src = contained_path(course_repo, pg.source)
    pg_dest = public / Path(*pg.route.strip("/").split("/"))
    pg_dest.mkdir(parents=True, exist_ok=True)
    file_bytes = {
        name: (pg_src / name).read_bytes()
        for name in PLAYGROUND_REQUIRED_FILES
    }
    asset_hashes = {
        name: short_bytes_hash(file_bytes[name])
        for name in _PLAYGROUND_VERSIONED_ASSETS
    }
    worker_digest = short_bytes_hash(file_bytes[_PLAYGROUND_WORKER_ASSET])
    for name, raw_bytes in file_bytes.items():
        if name == "playground.html":
            source_html = raw_bytes.decode("utf-8")
            rewritten = _rewrite_playground_html(source_html, asset_hashes, worker_digest)
            for asset_name, digest in asset_hashes.items():
                if asset_name in source_html and f"{asset_name}?v={digest}" not in rewritten:
                    print(
                        f"warning: playground asset {asset_name!r} was not versioned in index.html",
                        file=sys.stderr,
                    )
            if "playground-root" in source_html and f"./{_PLAYGROUND_WORKER_ASSET}?v={worker_digest}" not in rewritten:
                print(
                    "warning: playground worker URL was not versioned on #playground-root",
                    file=sys.stderr,
                )
            (pg_dest / "index.html").write_text(rewritten, encoding="utf-8")
        else:
            (pg_dest / name).write_bytes(raw_bytes)
    wasm = pg_src / "clang-trace-frontend.wasm"
    if wasm.is_file():
        (pg_dest / "clang-trace-frontend.wasm").write_bytes(wasm.read_bytes())


def _find_starlight_locale_page(dist_dir: Path, lang_code: str) -> str | None:
    """Return HTML of the first built Starlight page under ``dist_dir/<lang_code>/``."""
    lang_dir = dist_dir / lang_code
    if not lang_dir.is_dir():
        return None
    for page in sorted(lang_dir.rglob("index.html")):
        try:
            text = page.read_text(encoding="utf-8")
        except OSError:
            continue
        if '<header class="header' in text and "<starlight-theme-select>" in text:
            return text
    return None


def _extract_starlight_head_snippets(head_inner: str) -> list[str]:
    """Extract Starlight favicon, theme-icons template, and ``/_astro/`` CSS/JS tags."""
    snippets: list[str] = []
    fav_m = re.search(r'<link\b[^>]*\brel="shortcut icon"[^>]*>', head_inner)
    if fav_m:
        snippets.append(fav_m.group(0))
    tmpl_m = re.search(r'<template id="theme-icons">.*?</template>', head_inner, re.S)
    if tmpl_m:
        snippets.append(tmpl_m.group(0))
    for link_m in re.finditer(r'<link\b[^>]*\brel="stylesheet"[^>]*>', head_inner):
        tag = link_m.group(0)
        if "/_astro/" in tag:
            snippets.append(tag)
    for scr_m in re.finditer(
        r'<script\b[^>]*\bsrc="[^"]*/_astro/page\.[^"]*"[^>]*></script>', head_inner
    ):
        snippets.append(scr_m.group(0))
    return snippets


def _extract_locale_header_strings(header_html: str, lang_code: str, fallback_title: str) -> dict:
    """Parse localized site title, search, theme, and language labels from a Starlight header."""
    title_href = f"/{lang_code}/"
    title_text = fallback_title
    tm = re.search(
        r'<a\s+href="([^"]+)"[^>]*\bclass="[^"]*\bsite-title\b[^"]*"[^>]*>\s*<span[^>]*>(.*?)</span>\s*</a>',
        header_html,
        re.S,
    )
    if tm:
        title_href = html.unescape(tm.group(1))
        title_text = html.unescape(tm.group(2))

    search_placeholder = "Search"
    sm = re.search(r'<site-search\b[^>]*\bdata-translations="([^"]*)"', header_html)
    if sm:
        try:
            tr = json.loads(html.unescape(sm.group(1)))
            if isinstance(tr, dict) and isinstance(tr.get("placeholder"), str):
                search_placeholder = tr["placeholder"]
        except ValueError:
            pass

    search_cancel = "Cancel"
    cm = re.search(r'<button\s+data-close-modal\b[^>]*>(.*?)</button>', header_html, re.S)
    if cm:
        search_cancel = html.unescape(cm.group(1)).strip()

    theme_label = "Select theme"
    theme_options: dict[str, str] = {}
    ts_m = re.search(r"<starlight-theme-select>(.*?)</starlight-theme-select>", header_html, re.S)
    if ts_m:
        ts_inner = ts_m.group(1)
        sr_m = re.search(r'<span\s+class="sr-only[^"]*">(.*?)</span>', ts_inner, re.S)
        if sr_m:
            theme_label = html.unescape(sr_m.group(1)).strip()
        for opt_m in re.finditer(r'<option\s+value="([^"]+)"[^>]*>(.*?)</option>', ts_inner, re.S):
            theme_options[opt_m.group(1)] = html.unescape(opt_m.group(2)).strip()

    lang_label = "Select language"
    ls_m = re.search(r"<starlight-lang-select>(.*?)</starlight-lang-select>", header_html, re.S)
    if ls_m:
        sr_m = re.search(r'<span\s+class="sr-only[^"]*">(.*?)</span>', ls_m.group(1), re.S)
        if sr_m:
            lang_label = html.unescape(sr_m.group(1)).strip()

    return {
        "titleHref": title_href,
        "titleText": title_text,
        "searchPlaceholder": search_placeholder,
        "searchCancel": search_cancel,
        "themeLabel": theme_label,
        "themeOptions": theme_options,
        "langLabel": lang_label,
    }


def _rewrite_starlight_lang_select(header_html: str, languages, default_lang: str) -> str:
    """Rewrite ``<starlight-lang-select>`` to switch ``documentElement.lang`` in place."""
    options_html = "".join(
        f'<option value="{html.escape(lang.code)}"'
        f'{" selected" if lang.code == default_lang else ""} class="astro-2z5xp7gb">'
        f"{html.escape(lang.label)}</option>"
        for lang in languages
    )

    def _replace_options(match: re.Match) -> str:
        return re.sub(
            r"(<select\b[^>]*>).*?(</select>)",
            lambda m: f"{m.group(1)}{options_html}{m.group(2)}",
            match.group(0),
            flags=re.S,
        )

    header_html = re.sub(
        r"<starlight-lang-select>.*?</starlight-lang-select>",
        _replace_options,
        header_html,
        flags=re.S,
    )
    safe_default = json.dumps(default_lang).replace("<", "\\u003c")
    in_place_script = (
        '<script type="module">'
        "customElements.define('starlight-lang-select',class extends HTMLElement{"
        "constructor(){super();const s=this.querySelector('select');"
        "if(s){s.value=document.documentElement.lang||"
        + safe_default
        + ";s.addEventListener('change',e=>{"
        "if(e.currentTarget instanceof HTMLSelectElement){"
        "document.documentElement.lang=e.currentTarget.value;"
        "}});}}});"
        "</script>"
    )
    return re.sub(
        r"<script\b[^>]*>[^<]*customElements\.define\([`'\" ]starlight-lang-select[`'\" ][^<]*</script>",
        lambda _m: in_place_script,
        header_html,
    )


def _playground_theme_provider_script() -> str:
    return (
        "<script>\n"
        "window.StarlightThemeProvider = (() => {\n"
        "  const query = new URLSearchParams(location.search);\n"
        "  const urlTheme = query.get('theme');\n"
        "  const storedTheme =\n"
        "    typeof localStorage !== 'undefined' && localStorage.getItem('starlight-theme');\n"
        "  const systemTheme = window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';\n"
        "  const resolvedStored = storedTheme === 'light' || storedTheme === 'dark' ? storedTheme : systemTheme;\n"
        "  if ((urlTheme === 'light' || urlTheme === 'dark') && urlTheme !== resolvedStored) {\n"
        "    try { localStorage.setItem('starlight-theme', urlTheme); } catch {}\n"
        "  }\n"
        "  const effectiveStored =\n"
        "    typeof localStorage !== 'undefined' && localStorage.getItem('starlight-theme');\n"
        "  const theme =\n"
        "    effectiveStored === 'light' || effectiveStored === 'dark'\n"
        "      ? effectiveStored\n"
        "      : (urlTheme === 'light' || urlTheme === 'dark' ? urlTheme : systemTheme);\n"
        "  document.documentElement.dataset.theme = theme === 'light' ? 'light' : 'dark';\n"
        "  const lang = query.get('lang');\n"
        "  if (lang === 'en' || lang === 'ru') document.documentElement.lang = lang;\n"
        "  return {\n"
        "    updatePickers(theme = effectiveStored || 'auto') {\n"
        "      document.querySelectorAll('starlight-theme-select').forEach((picker) => {\n"
        "        const select = picker.querySelector('select');\n"
        "        if (select) select.value = theme;\n"
        "        const tmpl = document.querySelector('#theme-icons');\n"
        "        const newIcon = tmpl && tmpl.content.querySelector('.' + theme);\n"
        "        if (newIcon) {\n"
        "          const oldIcon = picker.querySelector('svg.label-icon');\n"
        "          if (oldIcon) {\n"
        "            oldIcon.replaceChildren(...newIcon.cloneNode(true).childNodes);\n"
        "          }\n"
        "        }\n"
        "      });\n"
        "    },\n"
        "  };\n"
        "})();\n"
        "</script>"
    )


def _playground_locale_sync_script(locales_data: dict[str, dict], default_lang: str) -> str:
    safe_locales = json.dumps(locales_data, ensure_ascii=False).replace("<", "\\u003c")
    safe_default = json.dumps(default_lang).replace("<", "\\u003c")
    return (
        "<script>\n"
        "(() => {\n"
        f"  const LOCALES = {safe_locales};\n"
        f"  const DEFAULT_LANG = {safe_default};\n"
        "  function syncHeaderLocale() {\n"
        "    const lang = document.documentElement.lang in LOCALES ? document.documentElement.lang : DEFAULT_LANG;\n"
        "    const info = LOCALES[lang] || LOCALES[DEFAULT_LANG];\n"
        "    if (!info) return;\n"
        "    const header = document.querySelector('header.header');\n"
        "    if (!header) return;\n"
        "    const titleLink = header.querySelector('a.site-title');\n"
        "    if (titleLink) {\n"
        "      titleLink.setAttribute('href', info.titleHref);\n"
        "      const span = titleLink.querySelector('span') || titleLink;\n"
        "      span.textContent = info.titleText;\n"
        "    }\n"
        "    const search = header.querySelector('site-search');\n"
        "    if (search) {\n"
        "      search.setAttribute('data-translations', JSON.stringify({ placeholder: info.searchPlaceholder }));\n"
        "      const openBtn = search.querySelector('button[data-open-modal]');\n"
        "      if (openBtn) {\n"
        "        openBtn.setAttribute('aria-label', info.searchPlaceholder);\n"
        "        const labelSpan = openBtn.querySelector('span');\n"
        "        if (labelSpan) labelSpan.textContent = info.searchPlaceholder;\n"
        "      }\n"
        "      const dialog = search.querySelector('dialog');\n"
        "      if (dialog) dialog.setAttribute('aria-label', info.searchPlaceholder);\n"
        "      const closeBtn = search.querySelector('button[data-close-modal]');\n"
        "      if (closeBtn) closeBtn.textContent = info.searchCancel;\n"
        "      const input = search.querySelector('input.pagefind-ui__search-input');\n"
        "      if (input) input.setAttribute('placeholder', info.searchPlaceholder);\n"
        "    }\n"
        "    const themeSelect = header.querySelector('starlight-theme-select');\n"
        "    if (themeSelect) {\n"
        "      const sr = themeSelect.querySelector('.sr-only');\n"
        "      if (sr) sr.textContent = info.themeLabel;\n"
        "      themeSelect.querySelectorAll('option').forEach((opt) => {\n"
        "        if (info.themeOptions && opt.value in info.themeOptions) {\n"
        "          opt.textContent = info.themeOptions[opt.value];\n"
        "        }\n"
        "      });\n"
        "    }\n"
        "    const langSelect = header.querySelector('starlight-lang-select');\n"
        "    if (langSelect) {\n"
        "      const sr = langSelect.querySelector('.sr-only');\n"
        "      if (sr) sr.textContent = info.langLabel;\n"
        "      const sel = langSelect.querySelector('select');\n"
        "      if (sel && sel.value !== lang) sel.value = lang;\n"
        "    }\n"
        "  }\n"
        "  syncHeaderLocale();\n"
        "  if (typeof MutationObserver !== 'undefined') {\n"
        "    new MutationObserver(syncHeaderLocale).observe(document.documentElement, {\n"
        "      attributes: true,\n"
        "      attributeFilter: ['lang'],\n"
        "    });\n"
        "  }\n"
        "})();\n"
        "</script>"
    )


def _is_stylesheet_link(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
    if tag != "link":
        return False
    rel = (dict(attrs).get("rel") or "").lower().split()
    return "stylesheet" in rel


def _is_player_css_link(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
    if not _is_stylesheet_link(tag, attrs):
        return False
    href = dict(attrs).get("href") or ""
    return _PLAYER_CSS_HREF_RE.match(href) is not None


def _find_trailing_inline_script(before: str) -> tuple[int, int, str] | None:
    """Return ``(start, end, body)`` of an inline ``<script>`` sitting at the very end of ``before``."""
    line_starts = _lf_line_starts(before)
    scripts: list[tuple[int, int, str]] = []

    class _ScriptScanner(HTMLParser):
        def __init__(self) -> None:
            super().__init__(convert_charrefs=False)
            self._open_start: int | None = None
            self._body_start: int | None = None

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag != "script":
                return
            if any(k.lower() == "src" for k, _v in attrs):
                self._open_start = None
                self._body_start = None
                return
            raw = self.get_starttag_text() or ""
            line, col = self.getpos()
            start = line_starts[line - 1] + col
            self._open_start = start
            self._body_start = start + len(raw)

        def handle_endtag(self, tag: str) -> None:
            if tag != "script" or self._open_start is None or self._body_start is None:
                return
            line, col = self.getpos()
            end_start = line_starts[line - 1] + col
            close_gt = before.find(">", end_start)
            if close_gt == -1:
                return
            scripts.append((self._open_start, close_gt + 1, before[self._body_start : end_start]))
            self._open_start = None
            self._body_start = None

    scanner = _ScriptScanner()
    scanner.feed(before)
    scanner.close()
    if not scripts:
        return None
    start, end, body = scripts[-1]
    return (start, end, body) if before[end:].strip() == "" else None


def _find_head_limit(pg_html: str) -> int | None:
    """Return offset of the first real ``</head>`` end tag, else the first real ``<body>`` start tag."""
    line_starts = _lf_line_starts(pg_html)
    head_end: int | None = None
    body_start: int | None = None

    class _BoundaryFinder(HTMLParser):
        def handle_endtag(self, tag: str) -> None:
            nonlocal head_end
            if tag == "head" and head_end is None:
                line, col = self.getpos()
                head_end = line_starts[line - 1] + col

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            nonlocal body_start
            if tag == "body" and body_start is None:
                line, col = self.getpos()
                body_start = line_starts[line - 1] + col

    finder = _BoundaryFinder(convert_charrefs=False)
    finder.feed(pg_html)
    finder.close()
    return head_end if head_end is not None else body_start


def _inject_into_playground_html(
    pg_html: str,
    *,
    html_class_attr: str,
    injected_head: str,
    header_html: str,
    locale_sync_script: str,
) -> str:
    """Splice Starlight layout attributes, head assets, and header into playground HTML."""
    html_tags = find_start_tags(pg_html, lambda tag, _attrs: tag == "html")
    if html_tags:
        html_tag = html_tags[0]
        attr_map = {k.lower(): v for k, v in html_tag.attrs}
        if "data-has-sidebar" not in attr_map:
            updated = html_tag.raw
            if "dir" not in attr_map:
                updated = set_start_tag_attr(updated, "dir", "ltr", self_closing=html_tag.self_closing)
            if "data-has-toc" not in attr_map:
                updated = set_start_tag_attr(updated, "data-has-toc", None, self_closing=html_tag.self_closing)
            updated = set_start_tag_attr(updated, "data-has-sidebar", None, self_closing=html_tag.self_closing)
            cls_match = re.search(r'class="([^"]*)"', html_class_attr)
            if cls_match and cls_match.group(1):
                extra_classes = cls_match.group(1).split()
                existing_classes = (attr_map.get("class") or "").split()
                merged = existing_classes + [c for c in extra_classes if c not in existing_classes]
                updated = set_start_tag_attr(updated, "class", " ".join(merged), self_closing=html_tag.self_closing)
            pg_html = pg_html[: html_tag.start] + updated + pg_html[html_tag.end :]
    player_css_links = find_start_tags(pg_html, _is_player_css_link)
    if player_css_links:
        link_start = player_css_links[0].start
        before = pg_html[:link_start]
        after = pg_html[link_start:]
        trailing_script = _find_trailing_inline_script(before)
        if trailing_script is not None and (
            "URLSearchParams" in trailing_script[2]
            or "dataset.theme" in trailing_script[2]
        ):
            pg_html = before[: trailing_script[0]] + injected_head + "\n" + after
        else:
            pg_html = before + injected_head + "\n" + after
    else:
        print(
            "warning: player.css link not found in playground HTML; using fallback head injection",
            file=sys.stderr,
        )
        head_limit = _find_head_limit(pg_html)
        limit = head_limit if head_limit is not None else len(pg_html)
        # Keep Starlight CSS in <head> and before any head stylesheet/script so cascade order holds.
        fallback_targets = [
            t
            for t in find_start_tags(
                pg_html,
                lambda tag, attrs: _is_stylesheet_link(tag, attrs) or tag == "script",
            )
            if t.start < limit
        ]
        if fallback_targets:
            pos = fallback_targets[0].start
            pg_html = pg_html[:pos] + injected_head + "\n" + pg_html[pos:]
        elif head_limit is not None:
            pg_html = pg_html[:head_limit] + injected_head + "\n" + pg_html[head_limit:]
    bodies = find_start_tags(pg_html, lambda tag, _attrs: tag == "body")
    if bodies:
        body_end = bodies[0].end
        pg_html = (
            pg_html[:body_end]
            + "\n  "
            + header_html
            + "\n  "
            + locale_sync_script
            + pg_html[body_end:]
        )
    return pg_html


def inject_playground_site_header(dist_dir: Path, config) -> bool:
    """Inject the main-page Starlight header (without the playground button)
    and its assets into ``dist/<playground.route>/index.html``.
    """
    pg = getattr(config, "playground", None)
    if pg is None:
        return False
    pg_html_path = dist_dir / Path(*pg.route.strip("/").split("/")) / "index.html"
    if not pg_html_path.is_file():
        return False

    default_lang = config.default_language
    default_page = _find_starlight_locale_page(dist_dir, default_lang)
    if default_page is None:
        return False

    header_m = re.search(r'<header class="header\b.*?</header>', default_page, re.S)
    head_m = re.search(r"<head>(.*?)</head>", default_page, re.S)
    if header_m is None or head_m is None:
        return False

    # Exclude any .cv-rainbow-header link if present in static HTML.
    header_html = re.sub(
        r'<a\b[^>]*\bcv-rainbow-header\b[^>]*>.*?</a>',
        "",
        header_m.group(0),
        flags=re.S,
    )
    head_snippets = _extract_starlight_head_snippets(head_m.group(1))

    locales_data: dict[str, dict] = {}
    for lang in config.languages:
        page_txt = _find_starlight_locale_page(dist_dir, lang.code) or default_page
        hm = re.search(r'<header class="header\b.*?</header>', page_txt, re.S)
        h_txt = hm.group(0) if hm else header_html
        locales_data[lang.code] = _extract_locale_header_strings(
            h_txt, lang.code, config.site_title.get(lang.code, "")
        )

    header_html = _rewrite_starlight_lang_select(header_html, config.languages, default_lang)
    html_class_m = re.search(r'<html\b[^>]*\bclass="([^"]+)"', default_page)
    html_class_attr = f' class="{html_class_m.group(1)}"' if html_class_m else ""
    injected_head = _playground_theme_provider_script() + "\n" + "\n".join(head_snippets)

    pg_html = _inject_into_playground_html(
        pg_html_path.read_text(encoding="utf-8"),
        html_class_attr=html_class_attr,
        injected_head=injected_head,
        header_html=header_html,
        locale_sync_script=_playground_locale_sync_script(locales_data, default_lang),
    )
    pg_html_path.write_text(pg_html, encoding="utf-8")
    return True


def run_npm_build(out_dir: Path) -> tuple[int, str]:
    """Run ``npm ci`` (when needed) + ``npm run build`` in out_dir.

    Returns (exit_code, combined_output). Missing npm or failures return
    nonzero with actionable output; callers never guess.
    """
    try:
        proc = subprocess.run(
            ["npm", "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return 2, f"npm not available: {exc}"
    if proc.returncode != 0:
        return 2, f"npm not available: {proc.stdout}{proc.stderr}"
    cmds: list[list[str]] = []
    if not (out_dir / "node_modules").is_dir():
        if (out_dir / "package-lock.json").is_file():
            cmds.append(["npm", "ci", "--no-audit", "--no-fund"])
        else:
            cmds.append(["npm", "install", "--no-audit", "--no-fund"])
    cmds.append(["npm", "run", "build"])
    combined: list[str] = []
    for cmd in cmds:
        try:
            proc = subprocess.run(
                cmd, cwd=str(out_dir), capture_output=True, text=True,
                timeout=600)
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, f"failed to run {' '.join(cmd)}: {exc}"
        combined.append(f"$ {' '.join(cmd)}\n{proc.stdout}{proc.stderr}")
        if proc.returncode != 0:
            return proc.returncode, "\n".join(combined)
    return 0, "\n".join(combined)


def run_site_build(course_repo: Path, args) -> int:
    """Handler(course_repo, args) -> int for publish.py registry."""
    from .config import load_config
    from .identity import infer_identity
    from .inventory import build_inventory
    from .links import build_link_index, validate_all_links
    from .metadata import collect_metadata_state, validate_all_metadata
    from .navigation import (build_lab_sequences, build_sidebars,
                             build_starlight_sidebar, get_group_redirects,
                             get_playground_redirects, get_redirects)
    from .projection import (_clean_out_dir, collect_projection_data,
                             validate_out_location)

    repo = Path(course_repo).resolve()
    raw_out = getattr(args, "out", None)
    check_mode = bool(getattr(args, "check", False))
    if raw_out is not None:
        cand = Path(raw_out)
        out_path = cand if cand.is_absolute() else (Path.cwd() / cand)
        out_resolved = out_path.resolve()
    else:
        out_resolved = None
    if out_resolved is not None:
        problem = validate_out_location(repo, out_resolved)
        if problem is not None:
            print(f"error: {problem}", file=sys.stderr)
            return 2
    try:
        config = load_config(repo)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        identity = infer_identity(repo, config)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        inventory = build_inventory(repo, config)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        meta_errors = validate_all_metadata(
            repo, config, inventory, identity.pages_url)
    except Exception as exc:
        print(f"error: publishing check failed for {repo}: {exc}",
              file=sys.stderr)
        return 1
    if meta_errors:
        for msg in meta_errors:
            print(f"error: {msg}", file=sys.stderr)
        return 1
    try:
        final, collect_errors, _missing = collect_metadata_state(
            repo, config, inventory, identity.pages_url)
        if collect_errors:
            for msg in sorted(collect_errors):
                print(f"error: {msg}", file=sys.stderr)
            return 1
        link_index = build_link_index(repo, config, identity,
                                      inventory, final)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    try:
        link_errors = validate_all_links(repo, config, identity,
                                         inventory, final)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if link_errors:
        for msg in link_errors:
            print(f"error: {msg}", file=sys.stderr)
        return 1
    files, copy_list, nav, proj_errors = collect_projection_data(
        repo, config, identity, inventory, final, link_index)
    if proj_errors:
        for msg in proj_errors:
            print(f"error: {msg}", file=sys.stderr)
        return 1
    per_locale = build_sidebars(nav, config)
    lab_sequences = build_lab_sequences(nav, config)
    starlight_sidebar = build_starlight_sidebar(per_locale, config)
    redirects = get_redirects(config, final)
    # SITE-15: indexless sidebar groups redirect to their first
    # descendant lesson (same Astro redirect mechanism as SITE-3/4;
    # no listing pages emitted). Keys are disjoint from the root and
    # locale roots above by construction.
    redirects.update(get_group_redirects(nav, config))
    redirects.update(get_playground_redirects(config))
    if check_mode:
        n = sum(1 for k in files if k.startswith("src/content/docs/"))
        print(f"site check: OK ({n} lesson(s); "
              f"{len(per_locale)} locale(s); deterministic; "
              f"source unchanged; no writes)")
        return 0
    if out_resolved is None:
        out_resolved = Path(
            tempfile.mkdtemp(prefix="course-site-")).resolve()
        problem = validate_out_location(repo, out_resolved)
        if problem is not None:  # pragma: no cover - /tmp sibling
            print(f"error: {problem}", file=sys.stderr)
            return 2
    else:
        out_resolved.mkdir(parents=True, exist_ok=True)
        _clean_out_dir(out_resolved)
    try:
        augmented = augment_projection_files(files, nav, identity, repo, config)
        write_site_project(out_resolved, augmented, copy_list, nav,
                           per_locale, lab_sequences, config, identity,
                           starlight_sidebar, redirects)
    except (OSError, ValueError) as exc:
        print(f"error: cannot write site project to {out_resolved}: {exc}; "
              f"operation: site build", file=sys.stderr)
        return 1
    # DIAG-3: fail early when generated project ships Mermaid client JS.
    try:
        from .mermaid import check_no_mermaid_client_js
        forbidden = check_no_mermaid_client_js(out_resolved)
    except Exception:
        forbidden = []
    if forbidden:
        for msg in forbidden:
            print(f"error: {msg}", file=sys.stderr)
        return 1
    code, output = run_npm_build(out_resolved)
    if code != 0:
        print(f"error: renderer build failed in {out_resolved} "
              f"(SITE-1 pinned toolchain via npm ci/build); "
              f"operation: site build\n{output}", file=sys.stderr)
        print(f"site build: projection + config written to {out_resolved}; "
              f"dist/ pending renderer success", file=sys.stderr)
        return 1
    # Remove placeholder keep when a real build produced output.
    keep = out_resolved / "dist" / ".gitkeep"
    try:
        if keep.is_file() and any(
                p.name != ".gitkeep"
                for p in (out_resolved / "dist").iterdir()):
            keep.unlink()
    except OSError:
        pass
    inject_playground_site_header(out_resolved / "dist", config)
    # DIAG-3: inspect built output (dist when real, else project) for
    # forbidden client code; mocked builds still validated via project check
    # above, this covers real `npm run build` HTML.
    try:
        from .mermaid import check_no_mermaid_client_js as _check_js
        _forbidden_dist = _check_js(out_resolved / "dist")
        # dist placeholder contains only .gitkeep when mocked; ignore missing
        # dir errors, fail only on real forbidden hits.
        _forbidden_dist = [m for m in _forbidden_dist
                           if "missing" not in m.lower()]
    except Exception:
        _forbidden_dist = []
    if _forbidden_dist:
        for msg in _forbidden_dist:
            print(f"error: {msg}", file=sys.stderr)
        return 1
    # Visualization links carry computed anchors; check them against the
    # renderer's real heading ids (only after a real build).
    if (out_resolved / "dist" / "index.html").is_file():
        from .visualization_site import broken_site_links
        broken = broken_site_links(repo, config, identity.pages_url,
                                   out_resolved / "dist")
        if broken:
            for msg in broken:
                print(f"error: {msg}", file=sys.stderr)
            return 1
    n_lessons = sum(1 for k in files if k.startswith("src/content/docs/"))
    print(f"site build: OK ({n_lessons} lesson(s)) in {out_resolved} "
          f"(dist below)")
    return 0
