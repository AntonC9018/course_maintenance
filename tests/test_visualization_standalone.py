"""Standalone interactive web visualizations: parsing, config, validation, embedding, and build."""
from __future__ import annotations

import argparse
import html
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
    list_scene_files,
    scene_version_hash,
    standalone_embed_css,
    standalone_embed_js,
    standalone_player,
)
from publishing.visualization_site import (
    broken_site_links,
    standalone_link_label,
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
            ('<!-- <visualization src="a.html?embed=0"> -->' + close, "reserved parameter"),
            ('<!-- <visualization src="a.html?lang=en"> -->' + close, "reserved parameter"),
            ('<!-- <visualization src="a.html?v=123"> -->' + close, "reserved parameter"),
            ('<!-- <visualization src="node_modules/pkg/demo.html"> -->' + close, "canonical relative"),
            ('<!-- <visualization src="__pycache__/demo.html"> -->' + close, "canonical relative"),
            ('<!-- <visualization src="a.html" template="mem"> -->' + close, "template"),
            ('<!-- <visualization src="a.html" types> -->' + close, "bare flags"),
            ('<!-- <visualization src="a.html" foo="bar"> -->' + close, "unknown standalone"),
            ('<!-- <visualization src="a.html" src="b.html"> -->' + close, "duplicate"),
            ('<!-- <visualization title="Only title"> -->' + close, "expected src="),
            ('<!-- <visualization src="a.html" title="Bad [bracket]"> -->' + close, "title"),
            ('<!-- <visualization src="a.html" title="Trailing \\"> -->' + close, "title"),
            ('<!-- <visualization src="a.html" title=""> -->' + close, "title"),
            ('<!-- <visualization src="a.html" height="50"> -->' + close, "between 120 and 2000"),
            ('<!-- <visualization src="a.html" height="abc"> -->' + close, "pixel integer"),
            ('<!-- <visualization src="a.html" height="٤٢٠"> -->' + close, "pixel integer"),
            ('<!-- <visualization src="a.html" aspect="0/9"> -->' + close, "positive"),
            ('<!-- <visualization src="a.html" aspect="١٦/٩"> -->' + close, "W/H"),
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
                {"scenes": "visualizations", "scenes_route": "pt-br"},
                {"scenes": "visualizations", "scenes_route": "playground"},
                {"scenes": "visualizations", "scenes_route": "playground/sub"},
                # Hybrid cannot set scenes == templates or overlapping traces.
                {"scenes": "visualizations", "templates": "visualizations", "roots": ["en"]},
                {"scenes": "visualizations", "traces": "visualizations/cache", "roots": ["en"]},
                # Labels cannot contain trailing backslashes.
                {"scenes": "visualizations", "labels": {"standalone": {"en": "Demo\\"}}},
            ]
            for raw in invalid_cases:
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    parse_visualizations(
                        raw,
                        root,
                        default_roots=("en", "ru"),
                        reserved_routes=("en", "ru", "pt-BR", "playground"),
                    )

            # Hybrid symlink alias scenes -> templates must be rejected.
            (root / "scenes_alias").symlink_to(root / "visualizations", target_is_directory=True)
            with self.assertRaises(ValueError):
                parse_visualizations(
                    {"scenes": "scenes_alias", "templates": "visualizations", "roots": ["en"]},
                    root,
                )

            # Standalone-only mode ignores unconfigured default templates/traces paths.
            with tempfile.TemporaryDirectory() as outside:
                (root / ".cache").symlink_to(outside, target_is_directory=True)
                (root / "demos").mkdir()
                standalone = parse_visualizations(
                    {"scenes": "demos", "roots": ["en"]},
                    root,
                )
                self.assertFalse(standalone.tracer)
                self.assertEqual(standalone.scenes, "demos")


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

    def test_case_mismatch_root_absolute_assets_symlink_cycles_hidden_targets_and_dupes(self):
        # Case mismatch in src.
        write(
            self.root / "en/lesson.md",
            '<!-- <visualization src="01_VEC.html"> -->\n<!-- </visualization> -->\n',
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("case" in e for e in errors), errors)

        # Case mismatch in local asset reference.
        write(
            self.root / "visualizations/grid/bad_case.html",
            '<html><body><script src="./Grid.js"></script></body></html>\n',
        )
        write(
            self.root / "en/lesson.md",
            '<!-- <visualization src="grid/bad_case.html"> -->\n<!-- </visualization> -->\n',
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("case mismatch" in e for e in errors), errors)
        (self.root / "visualizations/grid/bad_case.html").unlink()

        # Root-absolute asset reference rejected.
        write(
            self.root / "visualizations/root_abs.html",
            '<html><body><script src="/visualizations/grid/grid.js"></script></body></html>\n',
        )
        write(
            self.root / "en/lesson.md",
            '<!-- <visualization src="root_abs.html"> -->\n<!-- </visualization> -->\n',
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("relative path" in e for e in errors), errors)
        (self.root / "visualizations/root_abs.html").unlink()

        # <base> tag inside scene HTML rejected cleanly.
        write(
            self.root / "visualizations/with_base.html",
            '<html><head><base href="./shared/"></head><body></body></html>\n',
        )
        write(
            self.root / "en/lesson.md",
            '<!-- <visualization src="with_base.html"> -->\n<!-- </visualization> -->\n',
        )
        errors = validate(self.root, self.config)
        self.assertTrue(any("<base>" in e for e in errors), errors)
        (self.root / "visualizations/with_base.html").unlink()

        # Internal directory symlink cycle rejected cleanly (no infinite recursion).
        cycle = self.root / "visualizations/grid/loop"
        cycle.symlink_to(self.root / "visualizations", target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "cycle"):
            list_scene_files(self.root / "visualizations")
        cycle.unlink()

        # Non-hidden symlink pointing to a hidden file rejected cleanly.
        write(self.root / "visualizations/.secret.html", SIMPLE_SCENE)
        alias = self.root / "visualizations/alias.html"
        alias.symlink_to(self.root / "visualizations/.secret.html")
        with self.assertRaisesRegex(ValueError, "hidden or skipped"):
            list_scene_files(self.root / "visualizations")
        alias.unlink()
        (self.root / "visualizations/.secret.html").unlink()

        # Case-folded duplicate filenames rejected cleanly (on case-sensitive FS).
        dup = self.root / "visualizations/01_VEC.html"
        write(dup, SIMPLE_SCENE)
        if (self.root / "visualizations/01_vec.html").stat().st_ino != dup.stat().st_ino:
            with self.assertRaisesRegex(ValueError, "case-folded duplicate"):
                list_scene_files(self.root / "visualizations")
            dup.unlink()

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
            'title="Rays & Grids" height="400"> -->\n<!-- </visualization> -->\n'
        )
        tag = scan_document(md).tags[0]
        html_line = standalone_player(tag, self.options, "/course/", "en", "deadbeef")
        self.assertNotIn("\n", html_line)
        self.assertIn('class="course-visualization-scene"', html_line)
        self.assertIn('data-vis-fixed-size="1"', html_line)
        self.assertIn('href="/course/visualizations/grid/index.html?mode=diag"', html_line)
        self.assertIn(
            'src="/course/visualizations/grid/index.html?mode=diag&amp;embed=1&amp;lang=en&amp;v=deadbeef"',
            html_line,
        )
        self.assertIn('style="height:400px"', html_line)
        self.assertIn("Rays &amp; Grids", html_line)
        self.assertIn('[style*="aspect-ratio:"]', standalone_embed_css())

        # Aspect-sized frames also carry data-vis-fixed-size="1".
        aspect_tag = scan_document(
            '<!-- <visualization src="01_vec.html" aspect="16/9"> -->\n<!-- </visualization> -->\n'
        ).tags[0]
        aspect_html = standalone_player(aspect_tag, self.options, "/", "en", "12345678")
        self.assertIn('data-vis-fixed-size="1"', aspect_html)
        self.assertIn('style="aspect-ratio:16 / 9"', aspect_html)

        # SEO description strips embedded visualization markup while preserving inline prose.
        desc = derive_description("Vectors", html_line + "\n\nReal lesson summary here.\n")
        self.assertNotIn("Open standalone", desc)
        self.assertIn("Real lesson summary here.", desc)
        inline_desc = derive_description(
            "Vectors", f"Before embed {html_line} after embed.\n"
        )
        self.assertNotIn("Open standalone", inline_desc)
        self.assertIn("Before embed", inline_desc)
        self.assertIn("after embed.", inline_desc)

    def test_hint_script_is_added_at_the_end_of_every_scene(self):
        from publishing.visualization_scenes import _with_hint_script
        page = "<html><body><script>'</body>'</script><p>x</p></BODY></html>"
        for dest, up in (("viz/a.html", "../"), ("viz/sub/a.html", "../../")):
            head, _, tail = _with_hint_script(page, dest).partition(
                f'<script src="{up}site-assets/{RUNTIME_ASSET_DIR}/visualizations-hint.js?v=')
            self.assertEqual(head, page[:page.index("</BODY>")])
            self.assertTrue(tail.endswith(" defer></script>\n</BODY></html>"))
        self.assertIn("visualizations-hint.js", _with_hint_script("<p>no body tag", "viz/a.html"))

    def test_runtime_embed_js_behavior(self):
        """Execute standalone_embed_js in Node with a minimal DOM mock."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node not available")
        harness = r"""
const fs = require('fs');
const assert = require('assert');
const code = fs.readFileSync(process.argv[2], 'utf8');

const winListeners = {};
const docListeners = {};
let mutationCb = null;

function makeEl(attrs = {}) {
  const listeners = {};
  return {
    ...attrs,
    dataset: attrs.dataset || {},
    style: attrs.style || {},
    addEventListener(type, fn) { (listeners[type] ||= []).push(fn); },
    dispatch(type) { (listeners[type] || []).forEach((fn) => fn({ currentTarget: this })); },
  };
}

function makeIframe(opts) {
  const posted = [];
  const iframeDoc = {
    readyState: opts.readyState || 'complete',
    URL: opts.url || 'https://example.test/visualizations/a.html',
    documentElement: { dataset: {}, lang: 'en' },
  };
  const viewport = makeEl({ dataset: opts.fixed ? { visFixedSize: '1' } : {}, style: {} });
  const figure = makeEl({ dataset: { visLang: opts.lang || 'ru' } });
  const contentWindow = { postMessage(msg, origin) { posted.push({ msg, origin }); } };
  const iframe = makeEl({
    contentDocument: iframeDoc,
    contentWindow,
    posted,
    viewport,
    closest(sel) {
      if (sel === '.course-visualization-scene') return figure;
      if (sel === '.course-visualization-scene-viewport') return viewport;
      if (sel === 'details') return opts.details || null;
      return null;
    },
  });
  return iframe;
}

const outerDetails = makeEl({ open: false, parentElement: null });
const innerDetails = makeEl({ open: false, parentElement: { closest: (s) => (s === 'details' ? outerDetails : null) } });

const visibleIframe = makeIframe({ lang: 'ru', details: outerDetails });
const nestedHiddenIframe = makeIframe({ lang: 'ru', details: innerDetails });
const lazyBlankIframe = makeIframe({ lang: 'en', url: 'about:blank' });
const fixedIframe = makeIframe({ lang: 'en', fixed: true });

outerDetails.querySelectorAll = () => [visibleIframe, nestedHiddenIframe];
innerDetails.querySelectorAll = () => [nestedHiddenIframe];

const allIframes = [visibleIframe, nestedHiddenIframe, lazyBlankIframe, fixedIframe];

global.window = {
  location: { origin: 'https://example.test' },
  matchMedia: () => ({ matches: false }),
  addEventListener(type, fn) { (winListeners[type] ||= []).push(fn); },
};
global.document = {
  readyState: 'complete',
  documentElement: { dataset: { theme: 'dark' }, lang: 'ru' },
  querySelectorAll(sel) { return sel === '.course-visualization-scene-iframe' ? allIframes : []; },
  addEventListener(type, fn) { (docListeners[type] ||= []).push(fn); },
};
global.MutationObserver = class {
  constructor(cb) { mutationCb = cb; }
  observe() {}
};

eval(code);

// Initial bind syncs loaded non-blank frames and skips about:blank.
assert.strictEqual(visibleIframe.contentDocument.documentElement.dataset.theme, 'dark');
assert.strictEqual(visibleIframe.contentDocument.documentElement.lang, 'ru');
assert.strictEqual(lazyBlankIframe.posted.length, 0);

// Opening outer details notifies visibleIframe, NOT nestedHiddenIframe inside closed inner details.
visibleIframe.posted.length = 0;
nestedHiddenIframe.posted.length = 0;
outerDetails.open = true;
outerDetails.dispatch('toggle');
assert.strictEqual(visibleIframe.posted.length, 1);
assert.strictEqual(visibleIframe.posted[0].msg.type, 'course-visualization:visible');
assert.strictEqual(nestedHiddenIframe.posted.length, 0);

// Ready handshake triggers immediate theme sync.
visibleIframe.posted.length = 0;
winListeners.message.forEach((fn) => fn({
  origin: 'https://example.test',
  source: visibleIframe.contentWindow,
  data: { type: 'course-visualization:ready' },
}));
assert.strictEqual(visibleIframe.posted.length, 1);
assert.strictEqual(visibleIframe.posted[0].msg.type, 'course-visualization:theme');

// Resize clamps height and respects fixed-height frames and origin checks.
winListeners.message.forEach((fn) => fn({
  origin: 'https://example.test',
  source: visibleIframe.contentWindow,
  data: { type: 'course-visualization:resize', height: 9999 },
}));
assert.strictEqual(visibleIframe.viewport.style.height, '2000px');

winListeners.message.forEach((fn) => fn({
  origin: 'https://evil.test',
  source: visibleIframe.contentWindow,
  data: { type: 'course-visualization:resize', height: 250 },
}));
assert.strictEqual(visibleIframe.viewport.style.height, '2000px');

winListeners.message.forEach((fn) => fn({
  origin: 'https://example.test',
  source: fixedIframe.contentWindow,
  data: { type: 'course-visualization:resize', height: 500 },
}));
assert.strictEqual(fixedIframe.viewport.style.height, undefined);

// Theme mutation syncs light theme across loaded frames.
document.documentElement.dataset.theme = 'light';
mutationCb();
assert.strictEqual(visibleIframe.contentDocument.documentElement.dataset.theme, 'light');
"""
        with tempfile.TemporaryDirectory() as td:
            js_file = Path(td) / "embed.js"
            harness_file = Path(td) / "harness.js"
            js_file.write_text(standalone_embed_js(), encoding="utf-8")
            harness_file.write_text(harness, encoding="utf-8")
            proc = subprocess.run(
                [node, str(harness_file), str(js_file)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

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
        copied_grid_html = (self.out / "public/visualizations/02_grid/index.html").read_text(
            encoding="utf-8"
        )
        self.assertIn("../shared/theme.css?v=", copied_grid_html)
        self.assertIn("./grid.js?v=", copied_grid_html)
        self.assertFalse((self.out / "public/visualizations/.hidden_ignore.html").exists())

        # 6. site build (mocked npm) writes built-in runtime CSS/JS and head entries.
        site_out = Path(self.tmp.name) / "site-out"
        from publishing.site import run_site_build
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

    def test_custom_scenes_route_and_direct_projection_error_paths(self):
        self._make_standalone_course(pages_url="https://collisions.curmanschii.top")
        cfg_path = self.root / "course-publishing.json"
        cfg = cfg_path.read_text(encoding="utf-8").replace(
            '"scenes": "visualizations"',
            '"scenes": "visualizations", "scenes_route": "demos/interactive"',
        )
        cfg_path.write_text(cfg, encoding="utf-8")
        self.assertEqual(
            run_publish("metadata", "generate", "--course-repo", str(self.root)).returncode, 0
        )

        # Projection build uses custom scenes_route.
        proj = run_publish(
            "projection", "build", "--course-repo", str(self.root), "--out", str(self.out)
        )
        self.assertEqual(proj.returncode, 0, proj.stdout + proj.stderr)
        projected = read_projected(self.out, "en/vectors")
        self.assertIn('href="/demos/interactive/01_vector_decomposition.html"', projected)
        self.assertTrue(
            (self.out / "public/demos/interactive/01_vector_decomposition.html").is_file()
        )

        # Direct projection build --check catches escaping symlink in scenes without crashing.
        with tempfile.TemporaryDirectory() as outside:
            (Path(outside) / "x.js").write_text("x", encoding="utf-8")
            bad_link = self.root / "visualizations/escape.js"
            bad_link.symlink_to(Path(outside) / "x.js")
            chk = run_publish("projection", "build", "--check", "--course-repo", str(self.root))
            self.assertEqual(chk.returncode, 1)
            self.assertIn("escapes", chk.stderr)
            self.assertNotIn("Traceback", chk.stderr)
            bad_link.unlink()

        # Direct projection build catches missing local asset inside a scene.
        (self.root / "visualizations/02_grid/grid.js").unlink()
        broken = run_publish("projection", "build", "--check", "--course-repo", str(self.root))
        self.assertEqual(broken.returncode, 1)
        self.assertIn("cannot embed standalone visualization", broken.stderr)
        self.assertIn("missing local asset", broken.stderr)
        self.assertNotIn("Traceback", broken.stderr)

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
