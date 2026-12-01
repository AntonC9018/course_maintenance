# Course site renderer

This pinned Astro/Starlight scaffold is the source of the site build. `publish.py site build
--course-repo <repo> --out <dir>` copies its lock file and public assets into the disposable
output directory, generates the course-specific configuration and content there, then runs
`npm ci` and `npm run build`. Generated projections and `dist/` output must not be committed.

Local builds need Node 22, npm and Chromium. Install the browser once with:

```sh
npx --prefix renderer playwright install chromium
```

Mermaid diagrams are rendered to static SVG during the build by `render-mermaid.mjs` in headless
Chromium. The published site ships no Mermaid client JavaScript, and `publishing/mermaid.py` fails
the build if such code appears. Without npm, or when the install or build fails, `site build` exits
nonzero with a SITE-1 error and leaves the projection and configuration in the output directory for
inspection.

## Version pins

Pins are exact. The renderer versions live in `renderer/package.json` with the committed
`package-lock.json`, and the same versions are mirrored in `PINNED_VERSIONS` in
`publishing/site.py`; a test checks that they match. Chromium is pinned in `PINNED_BROWSERS` and
must be the build bundled with the pinned Playwright. Node and Python are pinned in
`publishing/ci.py`. When bumping, change all of them together and regenerate the lock file.

Keep `katex` at 0.16.x. `rehype-katex` 7.0.1 requires `^0.16.0`, and the latest 0.18 release does
not satisfy that range.

Unit tests mock the build and rendering steps, so they need neither npm nor a browser.
