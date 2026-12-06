"""Site links in tag bodies, players in the projection, and site-wide assets."""
from __future__ import annotations

import json
from pathlib import Path
import hashlib
import tempfile
import unittest

from publishing.site_assets import (
    head_entries,
    parse_site_assets,
    short_content_hash,
    version_html_asset_urls,
    versioned_url,
)
from publishing.visualization_site import (
    broken_site_links, decoy_body, heading_anchors, link_body, player, with_players, with_site_links,
)
from tests.helpers import run_publish, write
from tests.test_publishing_projection import (
    BASE_CONFIG, init_repo_with_origin, read_projected, write_config,
)

TAG = '<!-- <visualization> -->\n<!-- </visualization> -->'
PAGE = 'https://o.github.io/r/en/cpp/labs/variables/'


def lesson(heading='### 4. Assigning one variable to another', marker=TAG):
    return (f'# 2. Variables\n\n{heading}\n```cpp\nint a = 5;\na = 7;\n```\n\n'
            f'<details>\n<summary>Execution trace</summary>\n\n{marker}\n\n</details>\n')


class AnchorTest(unittest.TestCase):
    def test_github_slugger_rules(self):
        for heading, expected in [
            ('### 4. Assigning one variable to another', '4-assigning-one-variable-to-another'),
            ('### 5. Literals, variables and operators are expressions',
             '5-literals-variables-and-operators-are-expressions'),
            ('## `const` and `int&` -- references', 'const-and-int--references'),
            ('## `a--b` --- c', 'a--b--c'),
            ('### 1. Объявление переменной', '1-объявление-переменной'),
            ('### **Bold** [link](x.md) _it_', 'bold-link-it'),
            ('## `vector<int>`', 'vectorint'),
            ('## A &amp; B', 'a--b'),
            ('## `&amp;` and \\*x\\*', 'amp-and-x'),
            ('## ``a ` b``', 'a--b'),
        ]:
            with self.subTest(heading=heading):
                self.assertEqual(heading_anchors(heading + '\n')[0][1], expected)

    def test_duplicates_fences_and_the_page_title(self):
        text = ('# Title\n## A\n```cpp\n# not a heading\n```\n## A\n## A-1\n## A\n')
        self.assertEqual([slug for _, slug in heading_anchors(text)], ['a', 'a-1', 'a-1-1', 'a-2'])
        two = '# One\n# Two\n'
        self.assertEqual([slug for _, slug in heading_anchors(two)], ['one', 'two'])


class LinkTest(unittest.TestCase):
    def test_body_links_to_the_nearest_heading_and_is_idempotent(self):
        linked = with_site_links(lesson(), 'en', PAGE)
        expected = link_body('en', PAGE, '4-assigning-one-variable-to-another')
        self.assertIn('<!-- <visualization> -->' + expected + '<!-- </visualization> -->', linked)
        self.assertEqual(with_site_links(linked, 'en', PAGE), linked)
        stale = linked.replace('#4-assigning', '#3-assigning')
        self.assertEqual(with_site_links(stale, 'en', PAGE), linked)

    def test_localized_label_and_no_heading(self):
        self.assertIn('[▶ Пошаговое выполнение на сайте курса](' + PAGE + ')',
                      with_site_links(lesson(heading=''), 'ru', PAGE))
        self.assertIn('[▶ Step through', link_body('de', PAGE, None))

    def test_template_labels_override_only_their_tags_and_languages(self):
        labels = {'layout': {'en': 'Explore this layout'}}
        layout = '<!-- <visualization template="layout"> -->\n<!-- </visualization> -->'
        self.assertIn('[Explore this layout](',
                      with_site_links(lesson(marker=layout), 'en', PAGE, labels))
        self.assertIn('[▶ Пошаговое', with_site_links(lesson(marker=layout), 'ru', PAGE, labels))
        self.assertIn('[▶ Step through', with_site_links(lesson(), 'en', PAGE, labels))
        decoy = '<!-- <visualization decoy> -->\n<!-- </visualization> -->'
        en_decoy = with_site_links(lesson(marker=decoy), 'en', PAGE)
        self.assertIn(decoy_body('en'), en_decoy)
        self.assertNotIn('http', en_decoy)
        ru_decoy = with_site_links(lesson(marker=decoy), 'ru', PAGE)
        self.assertIn(decoy_body('ru'), ru_decoy)
        self.assertNotIn('http', ru_decoy)
        unsup = '<!-- <visualization decoy unsupported> -->\n<!-- </visualization> -->'
        en_unsup = with_site_links(lesson(marker=unsup), 'en', PAGE)
        self.assertIn(decoy_body('en', unsupported=True), en_unsup)
        self.assertNotIn('does not compile', en_unsup)
        ru_unsup = with_site_links(lesson(marker=unsup), 'ru', PAGE)
        self.assertIn(decoy_body('ru', unsupported=True), ru_unsup)

    def test_labels_are_validated(self):
        from publishing.visualization_config import parse_visualizations
        base = {'roots': ['en']}
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'en').mkdir()
            self.assertEqual(parse_visualizations({**base, 'labels': {'layout': {'en': 'A'}}},
                                                  Path(tmp)).labels, {'layout': {'en': 'A'}})
            for labels in ([], {'Bad': {}}, {'layout': []}, {'layout': {'en': ''}},
                           {'layout': {'en': 'a ] b'}}, {'layout': {'en': 'a\nb'}}):
                with self.subTest(labels=labels), self.assertRaises(ValueError):
                    parse_visualizations({**base, 'labels': labels}, Path(tmp))


class BuiltSiteTest(unittest.TestCase):
    def test_links_are_checked_against_built_heading_ids(self):
        from types import SimpleNamespace
        from publishing.visualization_config import VisualizationOptions
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / 'en/lab.md', with_site_links(lesson(), 'en', PAGE))
            config = SimpleNamespace(visualizations=VisualizationOptions(roots=('en',)))
            page = root / 'dist/en/cpp/labs/variables/index.html'
            self.assertIn('missing page', broken_site_links(root, config, 'https://o.github.io/r',
                                                            root / 'dist')[0])
            write(page, '<h3 id="4-assigning-one-variable">')
            self.assertIn('not a heading id', broken_site_links(
                root, config, 'https://o.github.io/r', root / 'dist')[0])
            write(page, '<h3 id="4-assigning-one-variable-to-another">')
            self.assertEqual(broken_site_links(root, config, 'https://o.github.io/r', root / 'dist'), [])

    def test_decoy_tags_are_ignored_by_broken_site_links(self):
        from types import SimpleNamespace
        from publishing.visualization_config import VisualizationOptions
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            broken_url = 'https://o.github.io/r/en/lab/#missing-anchor'
            decoy_md = (
                lesson(
                    marker=(
                        f'<!-- <visualization decoy> -->\n'
                        f'[Broken]({broken_url})\n'
                        f'<!-- </visualization> -->'
                    )
                )
                + '\n'
                + lesson(
                    marker=(
                        f'<!-- <visualization decoy unsupported> -->\n'
                        f'[Broken]({broken_url})\n'
                        f'<!-- </visualization> -->'
                    )
                )
            )
            write(root / 'en/lab.md', decoy_md)
            config = SimpleNamespace(visualizations=VisualizationOptions(roots=('en',)))
            self.assertEqual(broken_site_links(root, config, 'https://o.github.io/r', root / 'dist'), [])
            # An identical broken URL inside a non-decoy tag IS reported.
            non_decoy_md = lesson(
                marker=(
                    f'<!-- <visualization> -->\n'
                    f'[Broken]({broken_url})\n'
                    f'<!-- </visualization> -->'
                )
            )
            write(root / 'en/lab.md', non_decoy_md)
            self.assertEqual(
                len(broken_site_links(root, config, 'https://o.github.io/r', root / 'dist')),
                1,
            )


class PlayerTest(unittest.TestCase):
    def test_player_is_one_line_and_cannot_close_its_script(self):
        html = player(json.dumps({'source': ['</script><b>', 'a b'], 'n': 1}, indent=2))
        self.assertNotIn('\n', html)
        self.assertNotIn('</script><b>', html)
        self.assertTrue(html.startswith('<div class="course-visualization">'
                                        '<script type="application/json">'))
        data = html.split('json">', 1)[1].rsplit('</script>', 1)[0]
        self.assertEqual(json.loads(data)['source'][0], '</script><b>')

    def test_with_players_replaces_tags_and_reports_missing_ones(self):
        text = lesson() + lesson(marker=TAG.replace('<visualization>', '<visualization template="x">'))
        projected, missing = with_players(text, lambda tag: None if tag.template else '{"a":1}')
        self.assertEqual(projected.count('course-visualization'), 1)
        self.assertEqual([tag.template for tag in missing], ['x'])
        self.assertIn('template="x"', projected)


class SiteAssetsTest(unittest.TestCase):
    def test_parse_and_head_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write(root / 'p/player.js', '')
            write(root / 'p/player.css', '')
            assets = parse_site_assets({'scripts': ['p/player.js'], 'styles': ['p/player.css']}, root)
            self.assertEqual(head_entries(assets, '/r/'), [
                {'tag': 'link', 'attrs': {'rel': 'stylesheet', 'href': '/r/site-assets/p/player.css'}},
                {'tag': 'script', 'attrs': {'src': '/r/site-assets/p/player.js', 'defer': True}},
            ])
            css_hash = hashlib.sha256((root / 'p/player.css').read_bytes()).hexdigest()[:8]
            js_hash = hashlib.sha256((root / 'p/player.js').read_bytes()).hexdigest()[:8]
            busted = head_entries(assets, '/r/', root)
            self.assertEqual(busted[0]['attrs']['href'], f'/r/site-assets/p/player.css?v={css_hash}')
            self.assertEqual(busted[1]['attrs']['src'], f'/r/site-assets/p/player.js?v={js_hash}')
            self.assertEqual(head_entries(assets, '/r/', root), busted)
            write(root / 'p/player.js', 'console.log(2);\n')
            js_hash2 = hashlib.sha256((root / 'p/player.js').read_bytes()).hexdigest()[:8]
            busted2 = head_entries(assets, '/r/', root)
            self.assertEqual(busted2[1]['attrs']['src'], f'/r/site-assets/p/player.js?v={js_hash2}')
            self.assertNotEqual(busted[1]['attrs']['src'], busted2[1]['attrs']['src'])
            for raw in ({'scripts': ['p/player.css']}, {'scripts': ['missing.js']},
                        {'scripts': ['../x.js']}, {'fonts': []}, {'scripts': 'p/player.js'}):
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    parse_site_assets(raw, root)

    def test_versioned_url_and_html_asset_rewriting(self):
        with tempfile.TemporaryDirectory() as tmp:
            asset = Path(tmp) / 'app.js'
            asset.write_text('console.log(1);\n', encoding='utf-8')
            digest = short_content_hash(asset)
            self.assertEqual(len(digest), 8)
            self.assertEqual(versioned_url('/a/app.js', None), '/a/app.js')
            self.assertEqual(versioned_url('/a/app.js', asset), f'/a/app.js?v={digest}')
            html_in = (
                '<link rel="stylesheet" href="./player.css?v=old">'
                "<script src='app.js'></script>"
                '<a data-href="app.js">keep</a>'
            )
            rewritten = version_html_asset_urls(
                html_in, {'player.css': '11223344', 'app.js': digest}
            )
            self.assertEqual(
                rewritten,
                '<link rel="stylesheet" href="./player.css?v=11223344">'
                f"<script src='app.js?v={digest}'></script>"
                '<a data-href="app.js">keep</a>',
            )
            # Comments, script literals, other attr values, and namespaced attrs stay untouched;
            # case-insensitive / padded attrs and #fragments are handled cleanly.
            tricky = (
                '<!-- <link rel="stylesheet" href="player.css"> -->'
                '<script>const s = \'src="app.js"\';</script>'
                '<div title=\'href="player.css"\'></div>'
                '<use xlink:href="player.css"></use>'
                '<link rel="stylesheet" HREF = "player.css#top">'
            )
            tricky_out = version_html_asset_urls(
                tricky, {'player.css': '11223344', 'app.js': digest}
            )
            self.assertIn('<!-- <link rel="stylesheet" href="player.css"> -->', tricky_out)
            self.assertIn("const s = 'src=\"app.js\"';", tricky_out)
            self.assertIn('<div title=\'href="player.css"\'></div>', tricky_out)
            self.assertIn('<use xlink:href="player.css"></use>', tricky_out)
            self.assertIn('<link rel="stylesheet" HREF="player.css?v=11223344#top">', tricky_out)


FAKE_TRACER = '''import json, sys
if sys.argv[1] == "revision":
    print("fake-1")
else:
    source = open(sys.argv[sys.argv.index("--source") + 1]).read()
    print(json.dumps({"format": 1, "source": source}))
'''


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'course'
        self.out = Path(self.tmp.name) / 'out'
        init_repo_with_origin(self.root, 'https://github.com/O/R.git')
        config = dict(BASE_CONFIG, visualizations={'roots': ['en/labs']},
                      site_assets={'scripts': ['visualizations/player.js']})
        write_config(self.root, config)
        write(self.root / 'visualizations/generate.py', FAKE_TRACER)
        write(self.root / 'visualizations/player.js', '')
        write(self.root / 'en/labs/common/01_computer_architecture.md', lesson())
        write(self.root / 'ru/lesson.md', '# R\n')

    def tearDown(self):
        self.tmp.cleanup()

    def publish(self, *args):
        return run_publish(*args, '--course-repo', str(self.root))

    def test_generate_link_trace_check_and_project(self):
        self.assertEqual(self.publish('metadata', 'generate').returncode, 0)
        source = (self.root / 'en/labs/common/01_computer_architecture.md').read_text()
        self.assertIn('[▶ Step through this example on the course site](https://O.github.io/R/'
                      'en/common/labs/computer-architecture/#4-assigning-one-variable-to-another)',
                      source)
        check = self.publish('publishing', 'check')
        self.assertNotEqual(check.returncode, 0)
        self.assertIn('missing trace', check.stderr)
        self.assertEqual(self.publish('visualizations', 'generate').returncode, 0)
        check = self.publish('publishing', 'check')
        self.assertEqual(check.returncode, 0, check.stderr)
        stale = source.replace('#4-assigning', '#9-assigning')
        (self.root / 'en/labs/common/01_computer_architecture.md').write_text(stale)
        check = self.publish('publishing', 'check')
        self.assertIn('[VIS] missing or stale site link', check.stderr)
        (self.root / 'en/labs/common/01_computer_architecture.md').write_text(source)
        build = run_publish('projection', 'build', '--course-repo', str(self.root),
                            '--out', str(self.out))
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        projected = read_projected(self.out, 'en/common/labs/computer-architecture')
        self.assertIn('<div class="course-visualization"><script type="application/json">'
                      '{"format":1,"source":"int a = 5;\\na = 7;\\n"}</script></div>', projected)
        self.assertNotIn('Step through', projected)
        self.assertNotIn('visualization> -->', projected)

    def test_a_corrupt_trace_is_a_projection_error_not_a_crash(self):
        self.assertEqual(self.publish('metadata', 'generate').returncode, 0)
        self.assertEqual(self.publish('visualizations', 'generate').returncode, 0)
        for trace in (self.root / '.cache/visualizations').glob('*.json'):
            trace.write_text('not json')
        build = run_publish('projection', 'build', '--course-repo', str(self.root),
                            '--out', str(self.out))
        self.assertNotEqual(build.returncode, 0)
        self.assertIn('[VIS] cannot embed traces', build.stdout + build.stderr)
        self.assertNotIn('Traceback', build.stderr)

    def test_decoy_and_decoy_unsupported_end_to_end(self):
        decoy_tracer = '''import json, sys
if sys.argv[1] == "revision":
    print("fake-decoy-1")
    sys.exit(0)
source = open(sys.argv[sys.argv.index("--source") + 1]).read()
flags = set(sys.argv[2:])
if "--decoy" in flags and "--unsupported" in flags:
    if "int* p = x;" in source:
        sys.stderr.write("unsupported: this example does not compile; drop unsupported\\n")
        sys.exit(1)
    print(json.dumps({"format": 1, "kind": "decoy", "reason": "unsupported", "diagnostic": "unsupported: loops"}))
elif "--decoy" in flags:
    print(json.dumps({"format": 1, "kind": "decoy", "reason": "ill-formed", "diagnostic": "error: type mismatch"}))
else:
    print(json.dumps({"format": 1, "source": source}))
'''
        config = dict(BASE_CONFIG, visualizations={'roots': ['en/labs', 'ru/labs']},
                      site_assets={'scripts': ['visualizations/player.js']})
        write_config(self.root, config)
        write(self.root / 'visualizations/generate.py', decoy_tracer)
        (self.root / 'ru/lesson.md').unlink()

        def doc(title, summary, bad_marker, unsup_marker):
            return (
                f'# {title}\n\n'
                f'### 1. Bad\n\n```cpp\nint x = 1;\nint* p = x;\n```\n\n'
                f'<details>\n<summary>{summary}</summary>\n\n{bad_marker}\n\n</details>\n\n'
                f'### 2. Loop\n\n```cpp\nint s = 0;\nfor (int i = 0; i < 3; i++) s += i;\n```\n\n'
                f'<details>\n<summary>{summary}</summary>\n\n{unsup_marker}\n\n</details>\n'
            )

        decoy_tag = '<!-- <visualization decoy> -->\n<!-- </visualization> -->'
        unsup_tag = '<!-- <visualization decoy unsupported> -->\n<!-- </visualization> -->'

        # Verify `visualizations generate` propagates non-zero tracer failure and stderr
        # (compile verification itself lives in the tracer).
        write(self.root / 'en/labs/common/01_computer_architecture.md',
              doc('1. Architecture', 'Execution trace', unsup_tag, unsup_tag))
        write(self.root / 'ru/labs/common/01_computer_architecture.md',
              doc('1. Архитектура', 'Выполнение по шагам', unsup_tag, unsup_tag))
        bad_gen = self.publish('visualizations', 'generate')
        self.assertNotEqual(bad_gen.returncode, 0)
        self.assertIn('drop unsupported', bad_gen.stderr)

        # Valid `decoy` (ill-formed) and `decoy unsupported` (valid C++) succeed in both EN and RU.
        write(self.root / 'en/labs/common/01_computer_architecture.md',
              doc('1. Architecture', 'Execution trace', decoy_tag, unsup_tag))
        write(self.root / 'ru/labs/common/01_computer_architecture.md',
              doc('1. Архитектура', 'Выполнение по шагам', decoy_tag, unsup_tag))
        self.assertEqual(self.publish('metadata', 'generate').returncode, 0)
        en_md = (self.root / 'en/labs/common/01_computer_architecture.md').read_text()
        ru_md = (self.root / 'ru/labs/common/01_computer_architecture.md').read_text()
        self.assertIn(decoy_body('en'), en_md)
        self.assertIn(decoy_body('en', unsupported=True), en_md)
        self.assertNotIn('Step through', en_md)
        self.assertIn(decoy_body('ru'), ru_md)
        self.assertIn(decoy_body('ru', unsupported=True), ru_md)
        self.assertNotIn('Пошаговое выполнение', ru_md)
        self.assertEqual(ru_md.count('<summary>Выполнение по шагам</summary>'), 2)

        gen = self.publish('visualizations', 'generate')
        self.assertEqual(gen.returncode, 0, gen.stderr)
        # Shared across EN and RU: exactly 2 trace files (one ill-formed, one unsupported).
        self.assertEqual(len(list((self.root / '.cache/visualizations').glob('*.json'))), 2)
        check = self.publish('publishing', 'check')
        self.assertEqual(check.returncode, 0, check.stderr)

        build = run_publish('projection', 'build', '--course-repo', str(self.root),
                            '--out', str(self.out))
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        for slug, summary, notice in [
            ('en/common/labs/computer-architecture', 'Execution trace', 'This example does not compile'),
            ('ru/common/labs/computer-architecture', 'Выполнение по шагам', 'Этот пример не компилируется'),
        ]:
            projected = read_projected(self.out, slug)
            self.assertIn(f'<summary>{summary}</summary>', projected)
            self.assertIn('"kind":"decoy","reason":"ill-formed"', projected)
            self.assertIn('"kind":"decoy","reason":"unsupported"', projected)
            self.assertNotIn(notice, projected)
            self.assertNotIn('visualization decoy', projected)


if __name__ == '__main__':
    unittest.main()
