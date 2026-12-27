"""Standalone interactive web visualizations: parsing, config, validation, embedding, and build."""
from __future__ import annotations

import html
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from publishing.seo import derive_description
from publishing.visualization_config import VisualizationOptions, parse_visualizations
from publishing.visualization_scenes import (
    RUNTIME_ASSET_DIR,
    RUNTIME_CSS_NAME,
    RUNTIME_JS_NAME,
    scene_version_hash,
    standalone_player,
)
from publishing.visualization_site import (
    broken_site_links,
    standalone_link_label,
    with_players,
    with_site_links,
)
from publishing.visualization_tags import scan_document
from publishing.visualization_traces import check_tags, ci_outputs, generate, validate
from tests.helpers import REPO_ROOT, run_publish, write
from tests.test_publishing_projection import (
    BASE_CONFIG,
    init_repo_with_origin,
    read_projected,
    write_config,
)

SIMPLE_SCENE = (
    "<!doctype html>\n"
    "<html lang=\"en\"><head><meta charset=\"utf-8\"><title>Vec</title></head>\n"
    "<body><canvas id=\"c\" width=\"400\" height=\"240\"></canvas></body></html>\n"
)

MODULAR_SCENE = (
    "<!doctype html>\n"
    "<html lang=\"en\"><head><meta charset=\"utf-8\">\n"
    "<link rel=\"stylesheet\" href=\"../shared/theme.css\">\n"
    "</head><body><canvas id=\"g\"></canvas>\n"
    "<script src=\"./grid.js\"></script>\n"
    "</body></html>\n"
)


class StandaloneTagScanTest(unittest.TestCase):
    def test_top_level_and_details_standalone_tags_without_code_fence(self):
        text = (
            "# Vectors\n\n"
            "Intro prose without any code block.\n\n"
            '<!-- <visualization src="01_vec.html"> -->\n'
            "<!-- </visualization> -->\n\n"
            "```python\nx = 1\n```\n\n"
            "<details>\n<summary>Answer</summary>\n\n"
            '<!-- <visualization src="grid/raycast.html?mode=diag&step=2" '
            'title="Diagonal raycast" aspect="16/9"> -->\n'
            "<!-- </visualization> -->\n\n"
            "</details>\n"
        )
        result = scan_document(text)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.tags), 2)
        first, second = result.tags
        self.assertTrue(first.is_standalone)
        self.assertIsNone(first.source)
        self.assertEqual(first.src, "01_vec.html")
        self.assertIsNone(first.query)
        self.assertIsNone(first.title)
        self.assertIsNone(first.height)
        self.assertIsNone(first.aspect)

        self.assertTrue(second.is_standalone)
        self.assertEqual(second.src, "grid/raycast.html")
        self.assertEqual(second.query, "mode=diag&step=2")
        self.assertEqual(second.title, "Diagonal raycast")
        self.assertEqual(second.aspect, "16 / 9")
        self.assertIsNone(second.height)

    def test_multiline_and_arbitrary_attribute_order_and_height_units(self):
        text = (
            "<!-- <visualization\n"
            '  height="420px"\n'
            '  title="Vector decomposition"\n'
            '  src="01_vec.html">\n'
            "-->\n<!-- </visualization> -->\n"
            '<!-- <visualization aspect="4:3" src="02_grid.html"> -->\n'
            "<!-- </visualization> -->\n"
        )
        result = scan_document(text)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.tags), 2)
        self.assertEqual(result.tags[0].height, 420)
        self.assertEqual(result.tags[0].title, "Vector decomposition")
        self.assertEqual(result.tags[0].src, "01_vec.html")
        self.assertEqual(result.tags[1].aspect, "4 / 3")

    def test_coexistence_with_cpp_trace_tag_in_same_document(self):
        text = (
            "# Hybrid\n\n"
            '<!-- <visualization src="intro.html" title="Overview"> -->\n'
            "<!-- </visualization> -->\n\n"
            "```cpp\nint x = 1;\n```\n\n"
            "<details>\n<summary>Trace</summary>\n\n"
            "<!-- <visualization types> -->\n"
            "<!-- </visualization> -->\n\n"
            "</details>\n"
        )
        result = scan_document(text)
        self.assertEqual(result.errors, [])
        self.assertEqual(len(result.tags), 2)
        self.assertTrue(result.tags[0].is_standalone)
        self.assertFalse(result.tags[1].is_standalone)
        self.assertEqual(result.tags[1].flags, ("types",))
        self.assertEqual(result.tags[1].source.source, "int x = 1;")

    def test_invalid_standalone_markers_report_actionable_errors(self):
        close = "\n<!-- </visualization> -->"
        cases = [
            ('<!-- <visualization src> -->' + close, "src needs a value"),
            ('<!-- <visualization src=""> -->' + close, "canonical relative"),
            ('<!-- <visualization src="../escape.html"> -->' + close, "canonical relative"),
            ('<!-- <visualization src="/abs.html"> -->' + close, "canonical relative"),
            ('<!-- <visualization src="./rel.html"> -->' + close, "canonical relative"),
            ('<!-- <visualization src=".hidden/a.html"> -->' + close, "canonical relative"),
            ('<!-- <visualization src="a\\b.html"> -->' + close, "canonical relative"),
            ('<!-- <visualization src="a.js"> -->' + close, ".html"),
            ('<!-- <visualization src="a.html#frag"> -->' + close, "#fragment"),
            ('<!-- <visualization src="a.html?"> -->' + close, "invalid query"),
            ('<!-- <visualization src="a.html?a=1?b=2"> -->' + close, "invalid query"),
            ('<!-- <visualization src="a.html" template="mem"> -->' + close, "template"),
            ('<!-- <visualization src="a.html" types> -->' + close, "bare flags"),
            ('<!-- <visualization src="a.html" foo="bar"> -->' + close, "unknown standalone"),
            ('<!-- <visualization src="a.html" src="b.html"> -->' + close, "duplicate"),
            ('<!-- <visualization title="Only title"> -->' + close, "expected src="),
            ('<!-- <visualization src="a.html" title="Bad [bracket]"> -->' + close, "title"),
            ('<!-- <visualization src="a.html" title=""> -->' + close, "title"),
            ('<!-- <visualization src="a.html" height="50"> -->' + close, "between 120 and 2000"),
            ('<!-- <visualization src="a.html" height="abc"> -->' + close, "pixel integer"),
            ('<!-- <visualization src="a.html" aspect="0/9"> -->' + close, "positive"),
            ('<!-- <visualization src="a.html" aspect="wide"> -->' + close, "W/H"),
            ('<!-- <visualization src="a.html" height="400" aspect="16/9"> -->' + close, "not both"),
            ('<!-- <visualization src="a.html"> -->', "closing"),
        ]
        for marker, expected in cases:
            with self.subTest(marker=marker):
                result = scan_document(marker + "\n")
                self.assertEqual(result.tags, [])
                self.assertTrue(result.errors, f"expected error for {marker!r}")
                self.assertIn(expected, result.errors[0])


class StandaloneConfigTest(unittest.TestCase):
    def test_standalone_only_defaults_and_hybrid_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "en").mkdir()
            (root / "ru").mkdir()
            (root / "visualizations" / "scenes").mkdir(parents=True)

            # Standalone-only: tracer disabled, roots default to language roots.
            opts = parse_visualizations(
                {"scenes": "visualizations"},
                root,
                default_roots=("en", "ru"),
                reserved_routes=("en", "ru", "playground"),
            )
            self.assertEqual(
                opts,
                VisualizationOptions(
                    roots=("en", "ru"),
                    scenes="visualizations",
                    scenes_route="visualizations",
                    tracer=False,
                ),
            )

            # Custom scenes_route works when non-colliding.
            custom = parse_visualizations(
                {"scenes": "visualizations", "scenes_route": "demos/interactive"},
                root,
                default_roots=("en",),
                reserved_routes=("en", "playground"),
            )
            self.assertEqual(custom.scenes_route, "demos/interactive")
            self.assertFalse(custom.tracer)

            # Hybrid: scenes inside templates is allowed when templates is set.
            hybrid = parse_visualizations(
                {
                    "templates": "visualizations",
                    "scenes": "visualizations/scenes",
                    "roots": ["en"],
                },
                root,
            )
            self.assertTrue(hybrid.tracer)
            self.assertEqual(hybrid.scenes, "visualizations/scenes")

            # Invalid configurations rejected.
            invalid_cases = [
                {"scenes": "missing-dir"},
                {"scenes": "../outside"},
                {"roots": ["en"], "scenes_route": "demos"},  # scenes_route without scenes
                {"scenes": "visualizations", "scenes_route": "BadRoute"},
                {"scenes": "visualizations", "scenes_route": "/visualizations"},
                {"scenes": "visualizations", "scenes_route": "assets"},
                {"scenes": "visualizations", "scenes_route": "mermaid"},
                {"scenes": "visualizations", "scenes_route": "site-assets"},
                {"scenes": "visualizations", "scenes_route": "en"},
                {"scenes": "visualizations", "scenes_route": "playground"},
                {"scenes": "visualizations", "scenes_route": "playground/sub"},
                # Hybrid cannot set scenes == templates or overlapping traces.
                {"scenes": "visualizations", "templates": "visualizations", "roots": ["en"]},
                {"scenes": "visualizations", "traces": "visualizations/cache", "roots": ["en"]},
            ]
            for raw in invalid_cases:
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    parse_visualizations(
                        raw,
                        root,
                        default_roots=("en", "ru"),
                        reserved_routes=("en", "ru", "playground"),
                    )


class StandaloneValidationAndLinksTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "en").mkdir()
        (self.root / "visualizations" / "shared").mkdir(parents=True)
        (self.root / "visualizations" / "grid").mkdir(parents=True)
        write(self.root / "visualizations/01_vec.html", SIMPLE_SCENE)
        write(self.root / "visualizations/shared/theme.css", "body { margin: 0; }\n")
        write(self.root / "visualizations/grid/grid.js", "console.log('grid');\n")
        write(self.root / "visualizations/grid/index.html", MODULAR_SCENE)
        write(
            self.root / "en/lesson.md",
            "# Vectors\n\n## Decomposition\n\n"
            '<!-- <visualization src="01_vec.html" title="Vector decomposition"> -->\n'
            "<!-- </visualization> -->\n\n"
            '<!-- <visualization src="grid/index.html"> -->\n'
            "<!-- </visualization> -->\n",
        )
        self.options = VisualizationOptions(
            roots=("en",),
            scenes="visualizations",
            tracer=False,
        )
        self.config = SimpleNamespace(visualizations=self.options, exclude=())

    def tearDown(self):
        self.tmp.cleanup()

    def test_valid_scenes_pass_check_generate_and_skip_nix_ci(self):
        self.assertEqual(check_tags(self.root, self.config), [])
        self.assertEqual(validate(self.root, self.config), [])
        self.assertEqual(generate(self.root, self.config), [])
        self.assertEqual(ci_outputs(self.root, self.config), {"visualizations": "false"})

    def test_missing_scene_and_empty_scene_and_missing_local_asset_fail(self):
        write(
            self.root / "en/lesson.md",
            '<!-- <visualization src="missing.html"> -->\n<!-- </visualization> -->\n',
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("scene file not found" in e for e in errors), errors)

        write(self.root / "visualizations/empty.html", "   \n")
        write(
            self.root / "en/lesson.md",
            '<!-- <visualization src="empty.html"> -->\n<!-- </visualization> -->\n',
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("scene file is empty" in e for e in errors), errors)

        (self.root / "visualizations/grid/grid.js").unlink()
        write(
            self.root / "en/lesson.md",
            '<!-- <visualization src="grid/index.html"> -->\n<!-- </visualization> -->\n',
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("missing local asset './grid.js'" in e for e in errors), errors)

    def test_escaping_local_asset_and_escaping_scene_symlink_fail(self):
        with tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / "secret.html"
            secret.write_text(SIMPLE_SCENE, encoding="utf-8")
            (self.root / "visualizations/link.html").symlink_to(secret)
            write(
                self.root / "en/lesson.md",
                '<!-- <visualization src="link.html"> -->\n<!-- </visualization> -->\n',
            )
            errors = validate(self.root, self.config)
            self.assertTrue(any("escapes" in e for e in errors), errors)
            (self.root / "visualizations/link.html").unlink()

        write(
            self.root / "visualizations/escape_ref.html",
            '<html><script src="../../outside.js"></script></html>\n',
        )
        write(
            self.root / "en/lesson.md",
            '<!-- <visualization src="escape_ref.html"> -->\n<!-- </visualization> -->\n',
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("escapes" in e for e in errors), errors)

    def test_orphan_html_scene_fails_full_validate_but_shared_js_css_ok(self):
        write(self.root / "visualizations/unused.html", SIMPLE_SCENE)
        # Full validate reports unused HTML scenes.
        errors = validate(self.root, self.config)
        self.assertEqual(len(errors), 1)
        self.assertIn("unused standalone scene", errors[0])
        self.assertIn("unused.html", errors[0])
        # Partial check_tags does not false-fail on orphans.
        self.assertEqual(check_tags(self.root, self.config, [self.root / "en/lesson.md"]), [])

    def test_trace_tag_in_standalone_only_course_fails_cleanly(self):
        write(
            self.root / "en/lesson.md",
            "```cpp\nint x = 1;\n```\n<details>\n"
            "<!-- <visualization> -->\n<!-- </visualization> -->\n</details>\n",
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("requires a configured tracer" in e for e in errors), errors)

    def test_standalone_tag_without_scenes_config_fails_cleanly(self):
        trace_only = SimpleNamespace(
            visualizations=VisualizationOptions(roots=("en",), scenes=None, tracer=True),
            exclude=(),
        )
        errors = check_tags(self.root, trace_only)
        self.assertTrue(any("requires visualizations.scenes" in e for e in errors), errors)

    def test_excluded_markdown_files_are_skipped(self):
        write(
            self.root / "en/excluded.md",
            '<!-- <visualization src="missing.html"> -->\n<!-- </visualization> -->\n',
        )
        cfg = SimpleNamespace(visualizations=self.options, exclude=("en/excluded.md",))
        self.assertEqual(validate(self.root, cfg), [])

    def test_version_hash_changes_with_scene_and_local_assets(self):
        h1 = scene_version_hash(self.root, self.options, "grid/index.html")
        self.assertEqual(len(h1), 8)
        self.assertEqual(scene_version_hash(self.root, self.options, "grid/index.html"), h1)
        write(self.root / "visualizations/grid/grid.js", "console.log('changed');\n")
        h2 = scene_version_hash(self.root, self.options, "grid/index.html")
        self.assertNotEqual(h1, h2)
        write(self.root / "visualizations/shared/theme.css", "body { padding: 4px; }\n")
        h3 = scene_version_hash(self.root, self.options, "grid/index.html")
        self.assertNotEqual(h2, h3)

    def test_github_fallback_links_and_custom_labels(self):
        page = "https://collisions.curmanschii.top/en/lesson/"
        md = (
            "# Vectors\n\n## Decomposition\n\n"
            '<!-- <visualization src="01_vec.html" title="Vector decomposition"> -->\n'
            "<!-- </visualization> -->\n\n"
            '<!-- <visualization src="grid/index.html"> -->\n'
            "<!-- </visualization> -->\n"
        )
        en = with_site_links(md, "en", page)
        self.assertIn(
            "[▶ Vector decomposition (interactive visualization on the course site)]"
            "(https://collisions.curmanschii.top/en/lesson/#decomposition)",
            en,
        )
        self.assertIn(
            "[▶ Open interactive visualization on the course site]"
            "(https://collisions.curmanschii.top/en/lesson/#decomposition)",
            en,
        )
        self.assertEqual(with_site_links(en, "en", page), en)

        ru = with_site_links(md, "ru", page)
        self.assertIn("интерактивная визуализация на сайте курса", ru)
        self.assertIn("Открыть интерактивную визуализацию на сайте курса", ru)

        custom_labels = {"standalone": {"en": "▶ Launch demo"}}
        self.assertEqual(
            standalone_link_label("en", "Vector decomposition", custom_labels),
            "▶ Launch demo: Vector decomposition",
        )
        self.assertEqual(standalone_link_label("en", None, custom_labels), "▶ Launch demo")

    def test_standalone_player_html_and_seo_description_skip(self):
        md = (
            '<!-- <visualization src="grid/index.html?mode=diag" '
            'title="A < & > B" height="400"> -->\n<!-- </visualization> -->\n'
        )
        # Angle brackets are rejected in title; test safe special chars like &.
        md = (
            '<!-- <visualization src="grid/index.html?mode=diag" '
            'title="Rays & Grids" height="400"> -->\n<!-- </visualization> -->\n'
        )
        tag = scan_document(md).tags[0]
        html_line = standalone_player(tag, self.options, "/course/", "en", "deadbeef")
        self.assertNotIn("\n", html_line)
        self.assertIn('class="course-visualization-scene"', html_line)
        self.assertIn('href="/course/visualizations/grid/index.html?mode=diag"', html_line)
        self.assertIn(
            'src="/course/visualizations/grid/index.html?mode=diag&amp;embed=1&amp;lang=en&amp;v=deadbeef"',
            html_line,
        )
        self.assertIn('style="height:400px"', html_line)
        self.assertIn("Rays &amp; Grids", html_line)

        # SEO description must skip embedded visualization lines.
        desc = derive_description("Vectors", html_line + "\n\nReal lesson summary here.\n")
        self.assertNotIn("Open standalone", desc)
        self.assertIn("Real lesson summary here.", desc)

    def test_broken_site_links_checks_both_heading_and_built_scene_file(self):
        page = "https://collisions.curmanschii.top/en/lesson/"
        md = (
            "# Vectors\n\n## Decomposition\n\n"
            '<!-- <visualization src="01_vec.html"> -->\n<!-- </visualization> -->\n'
        )
        write(self.root / "en/lesson.md", with_site_links(md, "en", page))
        dist = self.root / "dist"
        write(dist / "en/lesson/index.html", '<h2 id="decomposition">Decomposition</h2>')
        errs = broken_site_links(self.root, self.config, "https://collisions.curmanschii.top", dist)
        self.assertEqual(len(errs), 1)
        self.assertIn("missing standalone scene: visualizations/01_vec.html", errs[0])

        write(dist / "visualizations/01_vec.html", SIMPLE_SCENE)
        self.assertEqual(
            broken_site_links(self.root, self.config, "https://collisions.curmanschii.top", dist),
            [],
        )


FAKE_TRACER = """import json, sys
if sys.argv[1] == "revision":
    print("fake-hybrid-1")
else:
    source = open(sys.argv[sys.argv.index("--source") + 1]).read()
    print(json.dumps({"format": 1, "source": source}))
"""


class StandaloneEndToEndTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        self.out = Path(self.tmp.name) / "out"

    def tearDown(self):
        self.tmp.cleanup()

    def _make_standalone_course(self, pages_url: str | None = None):
        init_repo_with_origin(self.root, "https://github.com/O/R.git")
        cfg = {
            "version": 1,
            "default_language": "en",
            "languages": [{"code": "en", "root": "en", "label": "English"}],
            "exclude": [],
            "route_sections": [],
            "site_title": {"en": "Game Mechanics"},
            "root_lesson": "en/01_vectors.md",
            "peer_repositories": [],
            "visualizations": {"scenes": "visualizations"},
        }
        if pages_url is not None:
            cfg["deployment"] = {"pages_url": pages_url}
        write_config(self.root, cfg)
        write(self.root / "visualizations/01_vector_decomposition.html", SIMPLE_SCENE)
        write(self.root / "visualizations/shared/theme.css", "body { margin: 0; }\n")
        write(self.root / "visualizations/02_grid/grid.js", "console.log('ok');\n")
        write(self.root / "visualizations/02_grid/index.html", MODULAR_SCENE)
        write(self.root / "visualizations/.hidden_ignore.html", "<html></html>\n")
        write(
            self.root / "en/01_vectors.md",
            "# 1. Vectors\n\n"
            "## Decomposition\n\n"
            "Velocity decomposes into x and y components.\n\n"
            '<!-- <visualization src="01_vector_decomposition.html" '
            'title="Vector decomposition" aspect="16/9"> -->\n'
            "<!-- </visualization> -->\n\n"
            "<details>\n<summary>Grid preview</summary>\n\n"
            '<!-- <visualization src="02_grid/index.html?cols=8" height="380"> -->\n'
            "<!-- </visualization> -->\n\n"
            "</details>\n",
        )

    def test_end_to_end_metadata_check_maintain_projection_and_site_project(self):
        self._make_standalone_course(pages_url="https://collisions.curmanschii.top")

        # 1. metadata generate populates GitHub fallback links.
        gen = run_publish("metadata", "generate", "--course-repo", str(self.root))
        self.assertEqual(gen.returncode, 0, gen.stdout + gen.stderr)
        lesson_text = (self.root / "en/01_vectors.md").read_text(encoding="utf-8")
        self.assertIn(
            "[▶ Vector decomposition (interactive visualization on the course site)]"
            "(https://collisions.curmanschii.top/en/vectors/#decomposition)",
            lesson_text,
        )
        self.assertIn(
            "[▶ Open interactive visualization on the course site]"
            "(https://collisions.curmanschii.top/en/vectors/#decomposition)",
            lesson_text,
        )

        # 2. visualizations check & publishing check pass without Nix or tracer.
        vcheck = run_publish("visualizations", "check", "--course-repo", str(self.root))
        self.assertEqual(vcheck.returncode, 0, vcheck.stdout + vcheck.stderr)
        pcheck = run_publish("publishing", "check", "--course-repo", str(self.root))
        self.assertEqual(pcheck.returncode, 0, pcheck.stdout + pcheck.stderr)

        # 3. ci prepare reports visualizations=false (no Nix needed).
        prep = run_publish("ci", "prepare", "--course-repo", str(self.root))
        self.assertEqual(prep.returncode, 0, prep.stdout + prep.stderr)
        self.assertIn("visualizations=false", prep.stdout)

        # 4. maintain.py --check passes cleanly and fixes stale links after heading change.
        maint_ok = subprocess.run(
            [sys.executable, str(REPO_ROOT / "maintain.py"), "--check", "--root", str(self.root),
             str(self.root / "en")],
            capture_output=True, text=True,
        )
        self.assertEqual(maint_ok.returncode, 0, maint_ok.stdout + maint_ok.stderr)

        stale = lesson_text.replace("#decomposition", "#old-heading")
        (self.root / "en/01_vectors.md").write_text(stale, encoding="utf-8")
        maint_dirty = subprocess.run(
            [sys.executable, str(REPO_ROOT / "maintain.py"), "--check", "--root", str(self.root),
             str(self.root / "en")],
            capture_output=True, text=True,
        )
        self.assertEqual(maint_dirty.returncode, 1)
        maint_fix = subprocess.run(
            [sys.executable, str(REPO_ROOT / "maintain.py"), "--root", str(self.root),
             str(self.root / "en")],
            capture_output=True, text=True,
        )
        self.assertEqual(maint_fix.returncode, 0, maint_fix.stdout + maint_fix.stderr)
        self.assertEqual((self.root / "en/01_vectors.md").read_text(encoding="utf-8"), lesson_text)

        # 5. projection build embeds standalone HTML and copies scene files deterministically.
        proj = run_publish(
            "projection", "build", "--course-repo", str(self.root), "--out", str(self.out)
        )
        self.assertEqual(proj.returncode, 0, proj.stdout + proj.stderr)
        projected = read_projected(self.out, "en/vectors")
        self.assertIn('class="course-visualization-scene"', projected)
        self.assertIn('style="aspect-ratio:16 / 9"', projected)
        self.assertIn('style="height:380px"', projected)
        self.assertIn('href="/visualizations/01_vector_decomposition.html"', projected)
        self.assertIn('href="/visualizations/02_grid/index.html?cols=8"', projected)
        self.assertIn("cols=8&amp;embed=1&amp;lang=en&amp;v=", projected)
        self.assertNotIn("<!-- <visualization", projected)
        self.assertTrue((self.out / "public/visualizations/01_vector_decomposition.html").is_file())
        self.assertTrue((self.out / "public/visualizations/02_grid/grid.js").is_file())
        self.assertFalse((self.out / "public/visualizations/.hidden_ignore.html").exists())

        # 6. site build (mocked npm) writes built-in runtime CSS/JS and head entries.
        site_out = Path(self.tmp.name) / "site-out"
        from publishing.site import run_site_build
        import argparse
        with mock.patch("publishing.site.run_npm_build", return_value=(0, "ok")):
            rc = run_site_build(self.root, argparse.Namespace(out=str(site_out), check=False))
        self.assertEqual(rc, 0)
        astro_cfg = (site_out / "astro.config.mjs").read_text(encoding="utf-8")
        self.assertIn(f"/site-assets/{RUNTIME_ASSET_DIR}/{RUNTIME_CSS_NAME}?v=", astro_cfg)
        self.assertIn(f"/site-assets/{RUNTIME_ASSET_DIR}/{RUNTIME_JS_NAME}?v=", astro_cfg)
        self.assertTrue(
            (site_out / "public" / "site-assets" / RUNTIME_ASSET_DIR / RUNTIME_CSS_NAME).is_file()
        )
        self.assertTrue(
            (site_out / "public" / "site-assets" / RUNTIME_ASSET_DIR / RUNTIME_JS_NAME).is_file()
        )
        self.assertTrue((site_out / "public/visualizations/01_vector_decomposition.html").is_file())
        self.assertTrue((site_out / "public/visualizations/shared/theme.css").is_file())

    def test_hybrid_course_supports_both_cpp_traces_and_standalone_scenes(self):
        init_repo_with_origin(self.root, "https://github.com/O/R.git")
        cfg = dict(
            BASE_CONFIG,
            visualizations={
                "templates": "visualizations",
                "scenes": "visualizations/scenes",
                "roots": ["en/labs"],
            },
            site_assets={"scripts": ["visualizations/player.js"]},
        )
        write_config(self.root, cfg)
        write(self.root / "visualizations/generate.py", FAKE_TRACER)
        write(self.root / "visualizations/player.js", "")
        write(self.root / "visualizations/scenes/intro.html", SIMPLE_SCENE)
        write(self.root / "ru/lesson.md", "# R\n")
        write(
            self.root / "en/labs/common/01_computer_architecture.md",
            "# 1. Hybrid Lesson\n\n"
            "## Visual\n\n"
            '<!-- <visualization src="intro.html" title="Intro canvas"> -->\n'
            "<!-- </visualization> -->\n\n"
            "## Trace\n\n"
            "```cpp\nint a = 1;\n```\n\n"
            "<details>\n<summary>Trace</summary>\n\n"
            "<!-- <visualization> -->\n"
            "<!-- </visualization> -->\n\n"
            "</details>\n",
        )
        self.assertEqual(
            run_publish("metadata", "generate", "--course-repo", str(self.root)).returncode, 0
        )
        self.assertEqual(
            run_publish("visualizations", "generate", "--course-repo", str(self.root)).returncode, 0
        )
        pcheck = run_publish("publishing", "check", "--course-repo", str(self.root))
        self.assertEqual(pcheck.returncode, 0, pcheck.stdout + pcheck.stderr)
        prep = run_publish("ci", "prepare", "--course-repo", str(self.root))
        self.assertEqual(prep.returncode, 0, prep.stdout + prep.stderr)
        self.assertIn("visualizations=true", prep.stdout)

        proj = run_publish(
            "projection", "build", "--course-repo", str(self.root), "--out", str(self.out)
        )
        self.assertEqual(proj.returncode, 0, proj.stdout + proj.stderr)
        projected = read_projected(self.out, "en/common/labs/computer-architecture")
        # Both players embedded cleanly without class collision.
        self.assertIn('<div class="course-visualization"><script type="application/json">', projected)
        self.assertIn('<figure class="course-visualization-scene"', projected)
        self.assertIn('href="/R/visualizations/intro.html"', projected)
        # Tracer script was NOT copied into public/visualizations/.
        self.assertTrue((self.out / "public/visualizations/intro.html").is_file())
        self.assertFalse((self.out / "public/visualizations/generate.py").exists())

    def test_real_astro_site_build_with_standalone_scenes(self):
        """Real Astro build verifying HTML output, scene copying, runtime assets, and link check."""
        if not (REPO_ROOT / "renderer" / "node_modules").is_dir():
            self.skipTest("renderer/node_modules not installed")
        from publishing.site import run_npm_build as real_run_npm, run_site_build
        import argparse

        def fast_npm_build(out_dir: Path):
            nm = out_dir / "node_modules"
            if not nm.exists():
                src_nm = REPO_ROOT / "renderer" / "node_modules"
                cp = subprocess.run(
                    ["cp", "-a", "--reflink=auto", str(src_nm), str(nm)],
                    capture_output=True, text=True,
                )
                if cp.returncode != 0:
                    shutil.copytree(src_nm, nm, symlinks=True)
            return real_run_npm(out_dir)

        for label, pages_url, expected_prefix in [
            ("custom-domain", "https://collisions.curmanschii.top", "/visualizations/"),
            ("subpath", None, "/R/visualizations/"),
        ]:
            with self.subTest(mode=label):
                with tempfile.TemporaryDirectory() as td:
                    self.root = Path(td) / "course"
                    site_out = Path(td) / "out"
                    self._make_standalone_course(pages_url=pages_url)
                    self.assertEqual(
                        run_publish("metadata", "generate", "--course-repo", str(self.root)).returncode,
                        0,
                    )
                    with mock.patch("publishing.site.run_npm_build", side_effect=fast_npm_build):
                        rc = run_site_build(
                            self.root, argparse.Namespace(out=str(site_out), check=False)
                        )
                    self.assertEqual(rc, 0)
                    dist = site_out / "dist"
                    lesson_html = html.unescape(
                        (dist / "en/vectors/index.html").read_text(encoding="utf-8")
                    )
                    self.assertIn('class="course-visualization-scene"', lesson_html)
                    self.assertIn(
                        f'src="{expected_prefix}01_vector_decomposition.html?embed=1&lang=en&v=',
                        lesson_html,
                    )
                    self.assertIn(
                        f'href="{expected_prefix}02_grid/index.html?cols=8"',
                        lesson_html,
                    )
                    asset_prefix = expected_prefix.replace("visualizations/", f"site-assets/{RUNTIME_ASSET_DIR}/")
                    self.assertIn(f"{asset_prefix}{RUNTIME_CSS_NAME}?v=", lesson_html)
                    self.assertIn(f"{asset_prefix}{RUNTIME_JS_NAME}?v=", lesson_html)
                    self.assertTrue((dist / "visualizations/01_vector_decomposition.html").is_file())
                    self.assertTrue((dist / "visualizations/02_grid/index.html").is_file())
                    self.assertTrue((dist / "visualizations/02_grid/grid.js").is_file())
                    self.assertTrue((dist / "visualizations/shared/theme.css").is_file())
                    self.assertTrue(
                        (dist / "site-assets" / RUNTIME_ASSET_DIR / RUNTIME_CSS_NAME).is_file()
                    )
                    self.assertTrue(
                        (dist / "site-assets" / RUNTIME_ASSET_DIR / RUNTIME_JS_NAME).is_file()
                    )


if __name__ == "__main__":
    unittest.main()
