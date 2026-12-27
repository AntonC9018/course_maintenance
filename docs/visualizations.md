# Visualizations

A course may embed interactive visualizations in Markdown lessons using paired HTML-comment tags.
Two modes are supported, either independently or together in the same course:

1. **Standalone interactive web scenes**: plain HTML / JS Canvas / SVG pages stored in the course
   repository and embedded inline (or inside `<details>`) without any preceding code fence, tracer,
   or Nix toolchain.
2. **Compiler-backed C++ execution traces**: tagged C++ code fences traced by a course-owned
   `generate.py` / `generate.mjs` adapter inside a Nix flake dev shell.

## Course configuration

Add an optional `visualizations` object to `course-publishing.json`.

### Standalone web scenes only

```json
{
  "visualizations": {
    "scenes": "visualizations"
  }
}
```

- `scenes` is the repository-relative directory holding standalone `.html` scenes and any shared
  `.js`, `.css`, `.svg`, or image assets they load.
- `scenes_route` (optional, default `"visualizations"`) sets the site URL prefix where scenes are
  published (`<site-base>/<scenes_route>/<src>`). It must be a canonical lowercase route and must
  not collide with language codes, `playground.route`, or built-in asset prefixes.
- `roots` (optional when `scenes` is set; defaults to all configured language roots) selects
  Markdown directories scanned for visualization tags.
- `labels` (optional) may include a `"standalone"` entry overriding the GitHub fallback link text
  per language: `{"standalone": {"en": "▶ Explore interactive scene"}}`.

When `scenes` is set and none of `templates`, `shell`, or `traces` are configured, the C++ trace
pipeline is disabled: CI does not install Nix or run a tracer.

### C++ execution traces (and hybrid courses)

```json
{
  "visualizations": {
    "templates": "visualizations",
    "roots": ["en/labs/cpp", "ru/labs/cpp"],
    "shell": "visualizations",
    "traces": ".cache/visualizations",
    "labels": {"layout": {"en": "▶ Explore this layout on the course site"}}
  }
}
```

- `roots` select Markdown files recursively and are required when `scenes` is omitted.
- `templates` is the directory that holds `generate.py` or `generate.mjs`.
- `shell` names a dev shell of the flake at the course root (`nix develop .#<shell>`).
- `traces` is the generated trace directory; add it to `.gitignore`.
- `labels` overrides the site-link label for tags with a `template` override (or `"standalone"` for
  standalone scenes), per language.

To combine both modes in one course, set `scenes` to a subdirectory that does not equal or contain
`templates` or overlap `traces` (for example, `"templates": "visualizations"` and
`"scenes": "visualizations/scenes"`).

All paths must be canonical repository-relative paths; symlinks escaping the repository are
rejected. A course without a `visualizations` object has no visualization step.

## Standalone interactive web visualizations

### Markdown syntax

Place a paired tag anywhere in a lesson — either directly in prose or inside a `<details>` block.
No preceding code fence is required:

```markdown
<!-- <visualization src="01_vector_decomposition.html" title="Vectors"> -->

[▶ Vectors (interactive visualization on the course site)](https://site.example/en/vectors/#vel)

<!-- </visualization> -->
```

Supported opening-tag attributes (all double-quoted, in any order, single-line or multiline):

- `src="path.html"` (**required**): canonical relative path to an `.html` file inside
  `visualizations.scenes` (for example, `01_vector_decomposition.html` or `02_grid/index.html`).
  An optional query string (`raycast.html?mode=diagonal`) is preserved on both the embedded iframe
  and the standalone link; reserved host keys (`embed`, `lang`, `v`) cannot be set in `src`.
- `title="Label"` (optional): single-line label without `[`, `]`, `<`, `>`, `"`, or `\`. Used as
  the iframe's accessible `title`, toolbar caption, and GitHub fallback link text.
- `height="420"` or `height="420px"` (optional): fixed viewport height in pixels (`120`–`2000`).
- `aspect="16/9"` or `aspect="16:9"` (optional): responsive CSS aspect ratio. Specify at most one
  of `height` or `aspect`; both lock the viewport sizing against dynamic resize messages. When
  omitted, the viewport defaults to a responsive `16 / 10` frame (minimum `360px` tall) and adapts
  if the scene posts resize messages.

Do not mix `template` or bare tracer flags with `src`.

### Directory layout and authoring contract

Organize scenes as self-contained HTML files or modular subdirectories under
`visualizations.scenes`:

```text
visualizations/
  01_vector_decomposition.html
  shared/
    theme.css
    canvas-utils.js
  02_grid/
    index.html
    grid.js
```

All non-hidden files under `scenes` (skipping dotfiles, `node_modules`, and `__pycache__`) are
copied into `public/<scenes_route>/` and served from `<site-base>/<scenes_route>/`. Only `.html`
files change on the way: they get versioned asset URLs and the interaction hint script.

Authoring rules for scenes:

- Use **relative** asset paths (`./grid.js`, `../shared/theme.css`) without `<base>` tags so
  scenes work identically on custom domains (`/`), GitHub Pages subpaths (`/<repo>/`), and local
  previews. Copied `.html` scenes automatically append `?v=<hash>` cache busters to local relative
  `<script>`, `<link>`, `<img>`, and `<source>` URLs.
- Every `.html` file inside `visualizations.scenes` must be referenced by at least one lesson tag;
  unused `.html` files fail full validation. Shared `.js`, `.css`, `.svg`, and image assets are
  never flagged as orphans.
- `course_maintenance` automatically ships a lightweight host stylesheet and script whenever
  `visualizations.scenes` is configured (no manual `site_assets` entry is needed).

### Astro embedding, theme sync, and auto-height

During site projection, each standalone tag is replaced by one raw-HTML `<figure>` containing a
compact header bar (title + `Open standalone ↗` link) and a lazy-loaded same-origin `<iframe>`.
The iframe URL receives `embed=1`, `lang=<locale>`, and a content-hash cache buster `v=<hash>`
covering the scene HTML and its local relative assets; the `Open standalone ↗` link points to the
clean standalone scene URL without `embed=1`.

Scenes work out of the box with zero boilerplate, and may optionally integrate with the host page:

- **Light / dark theme and readiness handshake**: the host mirrors Starlight's `data-theme`
  (`"light"` or `"dark"`) onto the iframe's `document.documentElement.dataset.theme`, syncs its
  `lang`, and posts `{ type: "course-visualization:theme", theme, lang }` on load and theme
  switches. A scene may also post `{ type: "course-visualization:ready" }` to request an immediate
  theme/language message once its listener is mounted. For standalone tabs, fall back to
  `localStorage.getItem("starlight-theme")` and `prefers-color-scheme`.
- **Dynamic height**: post
  `window.parent.postMessage({ type: "course-visualization:resize", height }, location.origin)`
  (clamped to `120`–`2000` px) to fit content cleanly across desktop and mobile viewports (ignored
  when the tag specifies an explicit `height` or `aspect`).
- **Embedded vs. standalone layout**: check
  `new URLSearchParams(location.search).get("embed") === "1"` and `lang` to adjust outer padding or
  UI text.
- **Visibility inside `<details>`**: when an ancestor `<details>` opens, the host posts
  `{ type: "course-visualization:visible", theme, lang }` so canvases initialized while hidden can
  measure and redraw.
- **Interaction hint**: a reader who looks at a scene for 4 seconds without scrolling or touching
  anything sees a hand act out what can be done. Mark elements with `data-hint="drag"` or
  `data-hint="tap"`, and the one to demonstrate with `data-hint-first`. During a drag the element
  receives `visualization-hint` events with `detail: {phase, dx, dy}` (`"start"`, `"move"`,
  `"end"`; px from its position at the start), so the scene can move it along. A page shows at most
  one hint per load. Tapping is only suggested once the reader has dragged something. Doing it once,
  or seeing it 3 times, ends the hint on all scenes of the site (`localStorage`, key
  `course-visualization-hints`). Scenes without these attributes never show a hint.

## C++ execution trace tags and source lookup

Place a trace tag inside a `<details>` block after a top-level C++ example:

````markdown
```cpp
int a{5};
a = 7;
```

<details>
<summary>Execution trace</summary>

<!-- <visualization> -->

<!-- </visualization> -->

</details>
````

The opening and closing markers are separate HTML comments, so a body between them renders on
GitHub. Maintenance owns that body (see below).
Write `<!-- <visualization template="name"> -->` only when the tracer's own template choice is
wrong.
Bare attributes after it are flags of the course's tracer, such as `types` in
`<!-- <visualization types> -->` for an example that is about types: the trace then shows the
type of every value and variable; elsewhere they would be noise. Maintenance does not know what
a flag means: it passes each one to the tracer as `--name`, and the tracer rejects one it does
not take. `template` comes first; there are no other attributes or per-example parameters.

The source is the nearest preceding code fence outside **all** `<details>` blocks; it must use
`cpp`, `c++`, or `cxx`. A fence inside an answer cannot replace the source example. Markdown fences
also protect HTML-looking strings and comments inside code from changing answer nesting.

## Site links and players

`metadata generate` writes each tag's body: a localized link to the same example or visualization
on the course site, at the nearest preceding heading's anchor, so a GitHub reader can open it.

```markdown
<!-- <visualization> -->

[▶ Step through this example on the course site](https://owner.github.io/course/en/lesson/#4-h)

<!-- </visualization> -->
```

`publishing check` requires the body to be exactly that link. Anchors follow Astro: smartypants
dashes, then github-slugger, including `-1` suffixes for repeated headings. `maintain.py` refreshes
these links after heading renumbering. After a real build, `site build` also checks every link's
page, heading id, and (for standalone tags) built scene file against the generated `dist/` output.

For C++ trace tags, the site projection replaces each tag with one raw-HTML line embedding its
trace:

```html
<div class="course-visualization"><script type="application/json">…</script></div>
```

The course's own player renders it; ship it through `site_assets`
(see [course configuration](course-configuration.md)).

## Validation and trace generation

```sh
python3 course_maintenance/publish.py visualizations check --course-repo .
```

- `check` runs no tracer. It validates tag syntax, configuration consistency, standalone scene
  existence, relative local assets referenced by each scene, unused `.html` files in `scenes`, and
  (when the C++ tracer is active) presence of stored traces.
- `maintain.py --check` checks tag syntax, standalone scene existence/local assets, and stale
  visualization site links without needing the C++ toolchain.
- `publishing check`, and therefore CI, runs the full `visualizations check` and fails on missing
  or stale GitHub fallback links.

For courses with the C++ tracer enabled, traces are stored at `<traces>/<key>.json`. The key hashes
the normalized snippet, the template override, the flags, and the tracer revision, which the course
computes over its tracer sources and its `flake.lock`. Languages that share a snippet share a
trace, and a moved tag keeps it:

```sh
nix develop .#visualizations --command \
  python3 course_maintenance/publish.py visualizations generate --course-repo .
```

- `generate` traces every C++ tag without a stored trace, then prunes traces no tag uses.
  Given selected files, it traces only those and prunes nothing. On a standalone-only course,
  `generate` validates standalone scenes and exits cleanly without invoking a tracer.
- A tag that fails to trace is an error naming its lesson and line; nothing is stored for it.

## The C++ tracer adapter contract

`generate.py` (or `generate.mjs`) runs as a separate process with these operations:

- `revision` prints a nonempty identifier that changes whenever traces could change.
- `trace --source <file> [--template <name>] [--<flag>...]` prints the trace as JSON, or exits
  nonzero with the reason on standard error, also for a template or flag it does not know.

## CI

`ci prepare` reports whether the course enables the C++ tracer (`visualizations=true`), and when it
does, exposes the dev shell reference, the trace directory, and one key for the whole trace set.
Standalone-only courses emit `visualizations=false`, skipping Nix installation and trace caching
while still running full standalone validation and scene bundling in `publish.py ci`.

When `visualizations=true`, the shared action:

1. installs Nix for the toolchain's store paths;
2. restores the trace directory from `actions/cache`, falling back to the newest older set;
3. runs `visualizations generate` inside the dev shell, tracing only what changed.

A failed trace fails the build before validation. Traces are build inputs, never committed.
