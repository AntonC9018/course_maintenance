# Course site renderer

This pinned Astro/Starlight scaffold is copied into the disposable output of
`python3 publish.py site build --course-repo <repo> --out <dir>`. The build generates
course-specific configuration and content there, then installs the locked npm dependencies and
builds the site.
Generated projections and `dist/` output are disposable and must not be committed.

Mermaid diagrams are rendered to static SVG during the build; the published site does not ship a
Mermaid client bundle. A site build needs the pinned Node, npm, Playwright, and Chromium toolchain.
Unit tests mock the build and rendering steps, so they do not need npm or a browser.
