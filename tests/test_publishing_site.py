"""Starlight navigation + site build (issue #11, SITE-1..15 excl Mermaid).

TDD seam: publishing.navigation (pure) + publishing.site (config
generation + `site build` handler with mocked npm). All repos live in
TemporaryDirectory; never mutates live checkouts. Stdlib-only; npm is
mocked (no network/toolchain required for unit tests).
"""

import contextlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import run_publish, write


def git(*args, cwd):
    return subprocess.run(
        ["git", *args], cwd=str(cwd), capture_output=True, text=True)


def init_repo_with_origin(root: Path, origin_url="https://github.com/O/R.git"):
    root.mkdir(parents=True, exist_ok=True)
    r = git("init", "-b", "master", cwd=root)
    assert r.returncode == 0, r.stderr
    git("config", "user.email", "t@t.t", cwd=root)
    git("config", "user.name", "t", cwd=root)
    write(root / "placeholder.txt", "x\n")
    git("add", "-A", cwd=root)
    git("commit", "-m", "init", cwd=root)
    if origin_url is not None:
        r = git("remote", "add", "origin", origin_url, cwd=root)
        assert r.returncode == 0, r.stderr
    return root


BASE_CONFIG = {
    "version": 1,
    "default_language": "en",
    "languages": [
        {"code": "en", "root": "en", "label": "English"},
        {"code": "ru", "root": "ru", "label": "Русский"},
    ],
    "exclude": [],
    "route_sections": [
        {"source": "00_intro", "destination": "common"},
        {"source": "04_cpp", "destination": "cpp"},
        {"source": "05a_programming_fundamentals",
         "destination": "cpp/advanced-programming-fundamentals"},
        {"source": "08_dsa", "destination": "dsa"},
        {"source": "labs/common", "destination": "common/labs"},
        {"source": "labs/cpp", "destination": "cpp/labs"},
        {"source": "labs/algorithms", "destination": "dsa/labs"},
    ],
    "site_title": {"en": "EN Title", "ru": "RU Title"},
    "root_lesson": "en/labs/common/01_computer_architecture.md",
    "peer_repositories": [],
}
BASE_CONFIG["slug_overrides"] = {"labs/cpp/test1.md": "cpp/labs/assessment-1"}
BASE_CONFIG["navigation"] = {'group_labels': {'common': {'en': 'Common', 'ru': 'Общие темы'}, 'cpp': {'en': 'C++', 'ru': 'C++'}, 'dsa': {'en': 'Data Structures and Algorithms', 'ru': 'Структуры данных и алгоритмы'}, 'labs': {'en': 'Labs', 'ru': 'Лабораторные работы'}}, 'subject_order': ['common', 'cpp', 'dsa'], 'lab_prefixes': ['common/labs', 'cpp/labs', 'dsa/labs'], 'last_lessons': ['cpp/labs/assessment-1']}



def write_config(root: Path, cfg=None):
    cfg = BASE_CONFIG if cfg is None else cfg
    write(root / "course-publishing.json",
          json.dumps(cfg, ensure_ascii=False, indent=2))
    return root / "course-publishing.json"


def make_repo(root: Path, files: dict, cfg=None,
              origin="https://github.com/O/R.git"):
    init_repo_with_origin(root, origin)
    write_config(root, BASE_CONFIG if cfg is None else cfg)
    for rel, content in files.items():
        p = root / rel
        if isinstance(content, bytes):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
        else:
            write(p, content)
    gen = run_publish("metadata", "generate", "--course-repo", str(root))
    assert gen.returncode == 0, gen.stdout + gen.stderr
    check = run_publish("publishing", "check", "--course-repo", str(root))
    assert check.returncode == 0, check.stdout + check.stderr
    return root


def load_nav(root: Path):
    from publishing.config import load_config
    from publishing.identity import infer_identity
    from publishing.inventory import build_inventory
    from publishing.links import build_link_index
    from publishing.metadata import collect_metadata_state
    from publishing.projection import collect_projection_data
    repo = root.resolve()
    config = load_config(repo)
    identity = infer_identity(repo)
    inventory = build_inventory(repo, config)
    final, errors, _m = collect_metadata_state(
        repo, config, inventory, identity.pages_url)
    assert not errors, errors
    index = build_link_index(repo, config, identity, inventory, final)
    files, copies, nav, proj_errors = collect_projection_data(
        repo, config, identity, inventory, final, index)
    assert not proj_errors, proj_errors
    return config, identity, final, files, copies, nav


RICH_FILES = {
    # Common labs: numeric incl lettered + unnumbered (SITE-9).
    # PROJ-2: page titles derive from the H1, so H1s match titles.
    "en/labs/common/01_computer_architecture.md": "---\ntitle: Arch\n---\n# Arch\n",
    "en/labs/common/02_second.md": "---\ntitle: Second\n---\n# Second\n",
    "en/labs/common/21a_appendix.md": "---\ntitle: Appendix\n---\n# Appendix\n",
    "en/labs/common/notes.md": "---\ntitle: Notes\n---\n# Notes\n",
    # C++ labs incl Assessment 1 (test1 -> assessment-1, last).
    "en/labs/cpp/01_first.md": "---\ntitle: First\n---\n# First\n",
    "en/labs/cpp/02_second.md": "---\ntitle: Cpp Second\n---\n# Cpp Second\n",
    "en/labs/cpp/test1.md": "---\ntitle: Assessment 1\n---\n# Assessment 1\n",
    "en/labs/cpp/notes.md": "---\ntitle: Zeta\n---\n# Zeta\n",
    # DSA labs.
    "en/labs/algorithms/01_sorting.md": "---\ntitle: Sorting\n---\n# Sorting\n",
    # Common ordinary + index (Common group index).
    "en/00_intro/index.md": "---\ntitle: Common Index Title\n---\n# Common Index Title\n",
    "en/00_intro/01_intro.md": "---\ntitle: Intro\n---\n# Intro\n",
    "en/00_intro/02_basics.md": "---\ntitle: Basics\n---\n# Basics\n",
    # Unelected: guide dir with index (elected) + README + doc.
    "en/00_intro/guide/index.md": "---\ntitle: Guide Index\n---\n# Guide Index\n",
    "en/00_intro/guide/README.md": "---\ntitle: Guide Readme\n---\n# Guide Readme\n",
    "en/00_intro/guide/doc.md": "---\ntitle: Guide Doc\n---\n# Guide Doc\n",
    # Humanize: sub-topic without index/fixed.
    "en/00_intro/sub-topic/01_foo.md": "---\ntitle: Foo\n---\n# Foo\n",
    # CPP advanced subgroup with index.
    "en/05a_programming_fundamentals/index.md":
        "---\ntitle: Advanced Index\n---\n# Advanced Index\n",
    "en/05a_programming_fundamentals/01_deep.md":
        "---\ntitle: Deep\n---\n# Deep\n",
    # CPP ordinary + DSA ordinary (indexless groups).
    "en/04_cpp/01_intro.md": "---\ntitle: Cpp Intro\n---\n# Cpp Intro\n",
    "en/08_dsa/01_arrays.md": "---\ntitle: Arrays\n---\n# Arrays\n",
    # Russian counterparts (subset: missing some en lessons -> no fallback).
    "ru/labs/common/01_computer_architecture.md":
        "---\ntitle: Арх\n---\n# Арх\n",
    "ru/labs/cpp/test1.md": "---\ntitle: Оценка 1\n---\n# Оценка 1\n",
    "ru/00_intro/index.md": "---\ntitle: Общий Индекс\n---\n# Общий Индекс\n",
    "ru/00_intro/01_intro.md": "---\ntitle: Введ\n---\n# Введ\n",
}


class TestHumanize(unittest.TestCase):
    def test_humanize_basic(self):
        from publishing.navigation import humanize_segment
        self.assertEqual(
            humanize_segment("advanced-programming-fundamentals"),
            "Advanced programming fundamentals")
        self.assertEqual(humanize_segment("labs"), "Labs")
        self.assertEqual(humanize_segment("cpp"), "Cpp")
        self.assertEqual(humanize_segment("123"), "123")
        self.assertEqual(humanize_segment(""), "")

    def test_humanize_first_cased_only(self):
        from publishing.navigation import humanize_segment
        # Digits/hyphens skipped; first cased char uppercased, rest kept.
        self.assertEqual(humanize_segment("21a-foo-bar"), "21A foo bar")
        self.assertEqual(humanize_segment("-foo"), " Foo")


class TestFixedLabels(unittest.TestCase):
    def test_fixed_labels_both_locales(self):
        FIXED_LABELS = BASE_CONFIG["navigation"]["group_labels"]
        self.assertEqual(FIXED_LABELS["common"]["en"], "Common")
        self.assertEqual(FIXED_LABELS["common"]["ru"], "Общие темы")
        self.assertEqual(FIXED_LABELS["cpp"]["en"], "C++")
        self.assertEqual(FIXED_LABELS["dsa"]["en"],
                         "Data Structures and Algorithms")
        self.assertEqual(FIXED_LABELS["dsa"]["ru"],
                         "Структуры данных и алгоритмы")
        self.assertEqual(FIXED_LABELS["labs"]["ru"], "Лабораторные работы")


class TestRootLevelLessons(unittest.TestCase):
    """Lessons directly in the language root are listed (SITE-17)."""

    FILES = {
        "en/01_intro.md": "# Intro\n",
        "en/02_lab_vectors.md": "# Lab 1\n",
        "en/04_cpp/01_deep.md": "# Deep\n",
        "en/08_dsa/01_arrays.md": "# Arrays\n",
        "ru/01_intro.md": "# Введение\n",
        "ru/03_only_ru.md": "# Только\n",
        "ru/04_cpp/01_deep.md": "# Глубже\n",
    }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        cfg = dict(BASE_CONFIG, root_lesson="en/01_intro.md")
        make_repo(self.root, dict(self.FILES), cfg)
        self.config, _identity, _final, _files, _copies, self.nav = \
            load_nav(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_top_links_in_source_order_before_groups(self):
        from publishing.navigation import build_sidebars
        en = build_sidebars(self.nav, self.config)["en"]
        self.assertEqual(
            [(n["label"], n.get("slug")) for n in en],
            [("Intro", "en/intro"), ("Lab 1", "en/lab-vectors"),
             ("C++", None), ("Data Structures and Algorithms", None)])

    def test_starlight_omits_root_lesson_missing_in_default_locale(self):
        # Starlight would fail the build on a slug "en" does not publish.
        from publishing.navigation import (
            build_sidebars, build_starlight_sidebar)
        per_locale = build_sidebars(self.nav, self.config)
        self.assertIn("ru/only-ru", [n.get("slug") for n in per_locale["ru"]])
        with contextlib.redirect_stderr(io.StringIO()) as err:
            sidebar = build_starlight_sidebar(per_locale, self.config)
        self.assertEqual(sidebar[:2],
                         [{"slug": "intro"}, {"slug": "lab-vectors"}])
        self.assertTrue(all("items" in n for n in sidebar[2:]))
        self.assertIn("only-ru", err.getvalue())


class TestSidebarGeneration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        make_repo(self.root, dict(RICH_FILES))
        self.config, self.identity, self.final, self.files, \
            self.copies, self.nav = load_nav(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_top_level_fixed_order_common_cpp_dsa(self):
        from publishing.navigation import build_sidebars
        sidebars = build_sidebars(self.nav, self.config)
        for lang in ("en", "ru"):
            labels = [g["label"] for g in sidebars[lang]]
            # Fixed subjects first in Common, C++, DSA order when present.
            # ru has no dsa lessons in this fixture -> only Common/C++.
            if lang == "en":
                self.assertEqual(labels[:3], [
                    "Common Index Title",  # index title overrides fixed
                    "C++", "Data Structures and Algorithms"])
            self.assertTrue(all(g.get("collapsed") is True for g in sidebars[lang]))

    def test_index_group_label_and_overview_link(self):
        from publishing.navigation import build_sidebars
        sidebars = build_sidebars(self.nav, self.config)
        en_common = next(
            g for g in sidebars["en"] if g["label"] == "Common Index Title")
        # First item is the Overview index link (SITE-7).
        first = en_common["items"][0]
        self.assertEqual(first["label"], "Overview")
        self.assertEqual(first["slug"], "en/common")
        ru_common = next(
            g for g in sidebars["ru"] if g["label"] == "Общий Индекс")
        self.assertEqual(ru_common["items"][0]["label"], "Обзор")
        self.assertEqual(ru_common["items"][0]["slug"], "ru/common")

    def test_unelected_after_index_in_precedence(self):
        from publishing.navigation import build_sidebars
        sidebars = build_sidebars(self.nav, self.config)

        def find_group(items, label):
            for n in items:
                if n.get("label") == label and "items" in n:
                    return n
                if "items" in n:
                    r = find_group(n["items"], label)
                    if r is not None:
                        return r
            return None

        guide = find_group(sidebars["en"], "Guide Index")
        self.assertIsNotNone(guide, "guide subgroup missing")
        slugs = [x.get("slug", "") for x in guide["items"]]
        # Overview first, then README, then doc (precedence order).
        self.assertEqual(slugs[0], "en/common/guide")
        self.assertEqual(slugs[1], "en/common/guide/readme")
        self.assertEqual(slugs[2], "en/common/guide/doc")
        self.assertEqual(guide["items"][0]["label"], "Overview")

    def test_humanize_group_without_fixed_or_index(self):
        from publishing.navigation import build_sidebars
        sidebars = build_sidebars(self.nav, self.config)

        def find_group(items, label):
            for n in items:
                if n.get("label") == label and "items" in n:
                    return n
                if "items" in n:
                    r = find_group(n["items"], label)
                    if r is not None:
                        return r
            return None

        sub = find_group(sidebars["en"], "Sub topic")
        self.assertIsNotNone(sub, "humanized sub-topic group missing")

    def test_numeric_lettered_alpha_order_reuses_projection(self):
        from publishing.navigation import build_sidebars
        sidebars = build_sidebars(self.nav, self.config)
        # Common labs group: numeric 1,2,21a then unnumbered alpha.
        def find_group(items, label):
            for n in items:
                if n.get("label") == label and "items" in n:
                    return n
                if "items" in n:
                    r = find_group(n["items"], label)
                    if r is not None:
                        return r
            return None

        en_common = next(
            g for g in sidebars["en"] if g["label"] == "Common Index Title")
        labs = find_group([en_common], "Labs")
        self.assertIsNotNone(labs)
        slugs = [x["slug"] for x in labs["items"]]
        self.assertEqual(slugs, [
            "en/common/labs/computer-architecture",
            "en/common/labs/second",
            "en/common/labs/appendix",
            "en/common/labs/notes",
        ])

    def test_indexless_group_non_clickable_no_synthetic(self):
        from publishing.navigation import build_sidebars
        sidebars = build_sidebars(self.nav, self.config)
        dsa = next(g for g in sidebars["en"]
                   if g["label"] == "Data Structures and Algorithms")
        self.assertNotIn("slug", dsa)
        self.assertNotIn("link", dsa)
        self.assertTrue(dsa["collapsed"])
        # No synthetic listing file for the indexless DSA group ...
        self.assertNotIn("src/content/docs/en/dsa.md", self.files)
        # ... while the indexed Common group does have its index file.
        self.assertIn("src/content/docs/en/common.md", self.files)

    def test_all_groups_collapsed_no_custom_scroll(self):
        from publishing.navigation import build_sidebars
        sidebars = build_sidebars(self.nav, self.config)

        def walk(items):
            for n in items:
                if "items" in n:
                    self.assertTrue(n["collapsed"])
                    self.assertNotIn("slug", n)
                    self.assertNotIn("link", n)
                    walk(n["items"])
        for lang in ("en", "ru"):
            walk(sidebars[lang])

    def test_missing_translations_no_fallback_files(self):
        # en has dsa lessons; ru does not -> no ru fallback files generated.
        ru_slugs = {e["slug"] for e in self.nav if e["lang"] == "ru"}
        self.assertNotIn("ru/dsa/arrays", ru_slugs)
        self.assertNotIn("src/content/docs/ru/dsa/arrays.md", self.files)
        from publishing.navigation import build_sidebars
        sidebars = build_sidebars(self.nav, self.config)
        # Per-locale sidebars differ (no synthesized fallback entries).
        en_slugs = set()
        def collect(items, acc):
            for n in items:
                if "slug" in n:
                    acc.add(n["slug"])
                if "items" in n:
                    collect(n["items"], acc)
        collect(sidebars["en"], en_slugs)
        ru_collected: set[str] = set()
        collect(sidebars["ru"], ru_collected)
        self.assertIn("en/dsa/arrays", en_slugs)
        self.assertNotIn("ru/dsa/arrays", ru_collected)

    def test_sidebar_snapshot_deterministic(self):
        from publishing.navigation import build_sidebars
        first = build_sidebars(self.nav, self.config)
        second = build_sidebars(self.nav, self.config)
        self.assertEqual(first, second)
        snap = json.dumps(first, ensure_ascii=False, sort_keys=True)
        self.assertIn("Common Index Title", snap)
        self.assertIn("Обзор", snap)


class TestLabSequence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        make_repo(self.root, dict(RICH_FILES))
        self.config, self.identity, self.final, self.files, \
            self.copies, self.nav = load_nav(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_lab_order_common_cpp_dsa(self):
        from publishing.navigation import build_lab_sequences
        seqs = build_lab_sequences(self.nav, self.config)
        en = seqs["en"]
        # Common labs first (numeric then alpha), then C++, then DSA.
        self.assertEqual(en[:4], [
            "en/common/labs/computer-architecture",
            "en/common/labs/second",
            "en/common/labs/appendix",
            "en/common/labs/notes",
        ])
        # C++ labs: numbered, unnumbered alpha, Assessment 1 last.
        cpp = [s for s in en if "/cpp/labs/" in s]
        self.assertEqual(cpp, [
            "en/cpp/labs/first",
            "en/cpp/labs/second",
            "en/cpp/labs/notes",
            "en/cpp/labs/assessment-1",
        ])
        dsa = [s for s in en if "/dsa/labs/" in s]
        self.assertEqual(dsa, ["en/dsa/labs/sorting"])
        # Full order crosses groups: last Common -> first C++ -> ... -> DSA.
        self.assertLess(en.index("en/common/labs/notes"),
                        en.index("en/cpp/labs/first"))
        self.assertLess(en.index("en/cpp/labs/assessment-1"),
                        en.index("en/dsa/labs/sorting"))

    def test_assessment_last_despite_alpha(self):
        from publishing.navigation import build_lab_sequences
        seqs = build_lab_sequences(self.nav, self.config)
        cpp = [s for s in seqs["en"] if "/cpp/labs/" in s]
        # 'assessment-1' starts with 'a' (would sort first alphabetically
        # among unnumbered) but must be last.
        self.assertEqual(cpp[-1], "en/cpp/labs/assessment-1")

    def test_lab_pagination_crosses_groups(self):
        from publishing.navigation import lab_pagination
        pag = lab_pagination(self.nav, self.config)
        # Boundary Common->C++.
        self.assertEqual(pag["en/common/labs/notes"]["next"],
                         "en/cpp/labs/first")
        self.assertEqual(pag["en/cpp/labs/first"]["prev"],
                         "en/common/labs/notes")
        # Boundary C++->DSA.
        self.assertEqual(pag["en/cpp/labs/assessment-1"]["next"],
                         "en/dsa/labs/sorting")
        # Ends have None on the outer side.
        self.assertIsNone(
            pag["en/common/labs/computer-architecture"]["prev"])
        self.assertIsNone(pag["en/dsa/labs/sorting"]["next"])
        # Non-lab pages have no explicit pagination.
        self.assertNotIn("en/common/intro", pag)

    def test_augment_injects_lab_prev_next_and_editurl(self):
        from publishing.site import augment_projection_files
        augmented = augment_projection_files(
            self.files, self.nav, self.identity, self.root, self.config)
        lab_rel = "src/content/docs/en/common/labs/notes.md"
        self.assertIn("prev:", augmented[lab_rel])
        self.assertIn("next:", augmented[lab_rel])
        # notes follows appendix within Common labs; next crosses to C++.
        self.assertIn("/R/en/common/labs/appendix/", augmented[lab_rel])
        self.assertIn("/R/en/cpp/labs/first/", augmented[lab_rel])
        self.assertIn("editUrl:", augmented[lab_rel])
        self.assertIn("/blob/master/en/labs/common/notes.md",
                      augmented[lab_rel])
        # Non-lab keeps sidebar-order pagination (no prev/next).
        nonlab = "src/content/docs/en/common/intro.md"
        self.assertNotIn("\nprev:", augmented[nonlab])
        self.assertNotIn("\nnext:", augmented[nonlab])
        self.assertIn("editUrl:", augmented[nonlab])
        self.assertIn("\ndescription: ", augmented[lab_rel])
        # First lab prev false, last lab next false.
        first = augmented[
            "src/content/docs/en/common/labs/computer-architecture.md"]
        self.assertIn("prev: false", first)
        last = augmented["src/content/docs/en/dsa/labs/sorting.md"]
        self.assertIn("next: false", last)

    def test_augment_preserves_authored_description_with_spacing(self):
        from publishing.site import augment_projection_files
        rel = "src/content/docs/en/common/intro.md"
        for authored in ('description : "Handwritten"',
                         'description   : "Handwritten"',
                         '"description" : "Handwritten"'):
            with self.subTest(authored=authored):
                files = {rel: f"---\ntitle: Intro\n{authored}\n---\nBody.\n"}
                augmented = augment_projection_files(
                    files, self.nav, self.identity, self.root, self.config)
                self.assertIn(f"\n{authored}\n", augmented[rel])
                self.assertNotIn("\ndescription:", augmented[rel])


class TestRedirectsLocalesBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        make_repo(self.root, dict(RICH_FILES))
        self.config, self.identity, self.final, self.files, \
            self.copies, self.nav = load_nav(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_redirects(self):
        from publishing.navigation import get_redirects
        redirects = get_redirects(self.config, self.final)
        self.assertEqual(
            redirects["/"], "/en/common/labs/computer-architecture/")
        self.assertEqual(
            redirects["/en/"], "/en/common/labs/computer-architecture/")
        self.assertEqual(
            redirects["/ru/"], "/ru/common/labs/computer-architecture/")

    def test_no_locale_root_starter_pages(self):
        self.assertNotIn("src/content/docs/en.md", self.files)
        self.assertNotIn("src/content/docs/ru.md", self.files)
        self.assertNotIn("src/content/docs/en/index.md", self.files)

    def test_base_and_site(self):
        from publishing.site import astro_base, astro_site
        self.assertEqual(astro_base(self.identity), "/R/")
        self.assertEqual(astro_site(self.identity),
                         "https://O.github.io")

    def test_astro_config_locales_titles_trailing_pagefind(self):
        from publishing.navigation import (
            build_sidebars, build_starlight_sidebar, get_redirects)
        from publishing.site import generate_astro_config
        per_locale = build_sidebars(self.nav, self.config)
        sidebar = build_starlight_sidebar(per_locale, self.config)
        redirects = get_redirects(self.config, self.final)
        text = generate_astro_config(
            self.config, self.identity, sidebar, redirects)
        self.assertIn("base: \"/R/\"", text)
        self.assertIn("trailingSlash: 'always'", text)
        self.assertIn("defaultLocale: \"en\"", text)
        self.assertIn("EN Title", text)
        self.assertIn("RU Title", text)
        self.assertIn("pagefind: true", text)
        self.assertIn("redirects", text)
        # Redirect targets include the project base (SITE-2).
        self.assertIn("/R/en/common/labs/computer-architecture/", text)
        self.assertIn("remarkMath", text)
        self.assertIn("rehypeKatex", text)
        self.assertIn("blob/master", text)
        # SITE-14: no placeholder routes/labels for deferred views or
        # Slidev presentations (documentation comments may name them to
        # state their absence; placeholders would be routes/links).
        low = text.lower()
        self.assertNotIn("/views/", low)
        self.assertNotIn("/presentations/", low)
        self.assertNotIn("autogenerate", low)
        for item in sidebar:
            self.assertNotIn("views", json.dumps(item).lower())
        # Sidebar slugs must all be existing published routes.
        slugs = {e["slug"] for e in self.nav}
        def walk(items):
            for n in items:
                if "slug" in n:
                    # Starlight slugs exclude the lang prefix.
                    self.assertTrue(
                        f"en/{n['slug']}" in slugs
                        or f"ru/{n['slug']}" in slugs,
                        f"sidebar slug without published route: {n['slug']}")
                if "items" in n:
                    walk(n["items"])
        walk(sidebar)

    def test_github_blob_urls(self):
        from publishing.navigation import github_blob_url
        url = github_blob_url(self.identity, "en/labs/common/notes.md")
        self.assertEqual(
            url, "https://github.com/O/R/blob/master/en/labs/common/notes.md")
        self.assertNotIn("/edit/", url)
        self.assertNotIn("raw", url)

    def test_view_on_github_i18n(self):
        from publishing.navigation import VIEW_ON_GITHUB_LABELS
        self.assertEqual(VIEW_ON_GITHUB_LABELS["en"], "View on GitHub")
        self.assertTrue(VIEW_ON_GITHUB_LABELS["ru"])


class TestGroupRedirects(unittest.TestCase):
    """Indexless sidebar groups redirect to first descendant (SITE-15)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        make_repo(self.root, dict(RICH_FILES))
        self.config, self.identity, self.final, self.files, \
            self.copies, self.nav = load_nav(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_indexless_groups_redirect_to_first_descendant(self):
        from publishing.navigation import get_group_redirects
        redirects = get_group_redirects(self.nav, self.config)
        self.assertEqual(redirects, {
            "/en/common/labs/": "/en/common/labs/computer-architecture/",
            "/en/common/sub-topic/": "/en/common/sub-topic/foo/",
            "/en/cpp/": "/en/cpp/intro/",
            "/en/cpp/labs/": "/en/cpp/labs/first/",
            "/en/dsa/": "/en/dsa/arrays/",
            "/en/dsa/labs/": "/en/dsa/labs/sorting/",
            "/ru/common/labs/": "/ru/common/labs/computer-architecture/",
            "/ru/cpp/": "/ru/cpp/labs/assessment-1/",
            "/ru/cpp/labs/": "/ru/cpp/labs/assessment-1/",
        })

    def test_groups_with_index_get_no_redirect(self):
        from publishing.navigation import get_group_redirects
        redirects = get_group_redirects(self.nav, self.config)
        # Indexed groups serve the index lesson (no redirect).
        for key in ("/en/common/", "/en/common/guide/",
                    "/en/cpp/advanced-programming-fundamentals/",
                    "/ru/common/"):
            self.assertNotIn(key, redirects)
        # Root/locale roots are SITE-3/4, not group redirects.
        for key in ("/", "/en/", "/ru/"):
            self.assertNotIn(key, redirects)

    def test_recurse_into_first_subgroup_by_label(self):
        from types import SimpleNamespace
        from publishing.navigation import get_group_redirects
        config = SimpleNamespace(
            languages=[SimpleNamespace(code="en")],
            default_language="en")
        nav = [
            {"slug": "en/g/beta/x", "lang": "en", "title": "X",
             "source": "en/g/beta/01_x.md", "order": 1},
            {"slug": "en/g/alpha/y", "lang": "en", "title": "Y",
             "source": "en/g/alpha/01_y.md", "order": 1},
        ]
        redirects = get_group_redirects(nav, config)
        # No direct lessons under g: recurse into first subgroup by
        # label (Alpha before Beta), not by route or insertion order.
        self.assertEqual(redirects["/en/g/"], "/en/g/alpha/y/")
        self.assertEqual(redirects["/en/g/alpha/"], "/en/g/alpha/y/")
        self.assertEqual(redirects["/en/g/beta/"], "/en/g/beta/x/")

    def test_index_group_no_redirect_synthetic_nav(self):
        from types import SimpleNamespace
        from publishing.navigation import get_group_redirects
        config = SimpleNamespace(
            languages=[SimpleNamespace(code="en")],
            default_language="en")
        nav = [
            {"slug": "en/h", "lang": "en", "title": "H Index",
             "source": "en/h/index.md", "order": 0},
            {"slug": "en/h/a", "lang": "en", "title": "A",
             "source": "en/h/01_a.md", "order": 1},
        ]
        self.assertEqual(get_group_redirects(nav, config), {})

    def test_deterministic_sorted(self):
        from publishing.navigation import get_group_redirects
        first = get_group_redirects(self.nav, self.config)
        second = get_group_redirects(self.nav, self.config)
        self.assertEqual(first, second)
        self.assertEqual(list(first), sorted(first))

    def test_existing_root_redirects_unchanged(self):
        from publishing.navigation import get_group_redirects, get_redirects
        root = get_redirects(self.config, self.final)
        self.assertEqual(
            root, {"/": "/en/common/labs/computer-architecture/",
                   "/en/": "/en/common/labs/computer-architecture/",
                   "/ru/": "/ru/common/labs/computer-architecture/"})
        # No key overlap between root and group redirects.
        group = get_group_redirects(self.nav, self.config)
        self.assertFalse(set(root) & set(group))

    def test_astro_config_includes_group_redirects_with_base(self):
        from publishing.navigation import (
            build_sidebars, build_starlight_sidebar, get_group_redirects,
            get_redirects)
        from publishing.site import generate_astro_config
        per_locale = build_sidebars(self.nav, self.config)
        sidebar = build_starlight_sidebar(per_locale, self.config)
        redirects = dict(get_redirects(self.config, self.final))
        redirects.update(get_group_redirects(self.nav, self.config))
        text = generate_astro_config(
            self.config, self.identity, sidebar, redirects)
        # Group redirects use the same Astro mechanism (SITE-2 base
        # prefix) as locale roots, so Astro materializes dist redirect
        # pages for them exactly as it does for /en/ today.
        self.assertIn('"/en/cpp/": "/R/en/cpp/intro/"', text)
        self.assertIn('"/en/cpp/labs/": "/R/en/cpp/labs/first/"', text)
        self.assertIn('"/ru/cpp/": "/R/ru/cpp/labs/assessment-1/"', text)
        # No listing content is generated for those routes (SITE-10):
        # no content file exists whose route equals a redirect source.
        for key in redirects:
            if key in ("/", "/en/", "/ru/"):
                continue
            rest = key.strip("/")
            lang = rest.split("/")[0]
            self.assertNotIn(f"src/content/docs/{rest}.md", self.files)
            self.assertNotIn(f"src/content/docs/{rest}/index.md",
                             self.files)
            _ = lang


class TestPinnedVersions(unittest.TestCase):
    def test_package_json_matches_renderer_lock(self):
        from publishing.site import PINNED_VERSIONS, generate_package_json
        pkg = generate_package_json()
        for name, ver in PINNED_VERSIONS.items():
            self.assertEqual(pkg["dependencies"][name], ver)
        from pathlib import Path as _P
        renderer_pkg = json.loads(
            (_P(__file__).resolve().parent.parent
             / "renderer" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(renderer_pkg["dependencies"],
                         pkg["dependencies"])
        lock = (_P(__file__).resolve().parent.parent
                / "renderer" / "package-lock.json")
        self.assertTrue(lock.is_file(), "renderer lock missing (SITE-1)")
        data = json.loads(lock.read_text(encoding="utf-8"))
        pkgs = data.get("packages", {})
        for name, ver in PINNED_VERSIONS.items():
            key = f"node_modules/{name}"
            self.assertIn(key, pkgs)
            self.assertEqual(pkgs[key]["version"], ver)

    def test_renderer_i18n_matches_labels(self):
        from pathlib import Path as _P
        from publishing.navigation import VIEW_ON_GITHUB_LABELS
        base = _P(__file__).resolve().parent.parent / "renderer"
        for lang in ("en", "ru"):
            data = json.loads(
                (base / "src" / "content" / "i18n" / f"{lang}.json"
                 ).read_text(encoding="utf-8"))
            self.assertEqual(data["page.editLink"],
                             VIEW_ON_GITHUB_LABELS[lang])


class TestSiteBuildOp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        make_repo(self.root, dict(RICH_FILES))
        self.out = Path(self.tmp.name) / "site-out"

    def tearDown(self):
        self.tmp.cleanup()

    def _run_handler_mocked(self, argv, npm_result=(0, "mock build")):
        """Invoke the handler in-process so npm can be mocked (no network)."""
        import argparse
        from publishing.site import run_site_build
        args = argparse.Namespace(
            out=argv.get("--out"), check=argv.get("--check", False))
        with mock.patch("publishing.site.run_npm_build",
                        return_value=npm_result) as m:
            code = run_site_build(self.root, args)
            return code, m

    def test_site_build_through_shared_op_mocked(self):
        # Entirely through the shared operation: handler registered as
        # `site build` in publish.py (assert registration), invoked here
        # in-process with mocked npm for hermetic unit tests. A subprocess
        # `--check` test below proves the CLI surface without npm.
        import publish
        self.assertIn(("site", "build"), publish.COMMANDS)
        code, m = self._run_handler_mocked({"--out": str(self.out)})
        self.assertEqual(code, 0)
        self.assertEqual(m.call_count, 1)
        # Projection + renderer outputs present.
        self.assertTrue(
            (self.out / "src" / "content" / "docs" / "en" / "common"
             / "labs" / "computer-architecture.md").is_file())
        self.assertTrue((self.out / "astro.config.mjs").is_file())
        self.assertTrue((self.out / "package.json").is_file())
        self.assertTrue((self.out / "site-nav.json").is_file())
        self.assertTrue((self.out / "src" / "content.config.ts").is_file())
        self.assertTrue(
            (self.out / "src" / "content" / "i18n" / "ru.json").is_file())
        self.assertTrue((self.out / "dist").is_dir())
        # No views/presentations placeholder routes or controls.
        names = []
        for dirpath, dirnames, fns in __import__("os").walk(self.out):
            for d in dirnames:
                names.append(d.lower())
            for fn in fns:
                names.append(fn.lower())
        self.assertFalse(any(n in ("views", "presentations") for n in names))
        cfg = (self.out / "astro.config.mjs").read_text(encoding="utf-8")
        low = cfg.lower()
        self.assertNotIn("/views/", low)
        self.assertNotIn("/presentations/", low)
        nav_data = json.loads(
            (self.out / "site-nav.json").read_text(encoding="utf-8"))
        self.assertIn("en", nav_data["sidebar"])
        self.assertIn("ru", nav_data["sidebar"])
        self.assertIn("redirects", nav_data)
        # SITE-15: indexless group redirects ride along to the built
        # config (Astro materializes dist redirect pages from them).
        self.assertEqual(
            nav_data["redirects"]["/en/cpp/"], "/en/cpp/intro/")
        self.assertEqual(
            nav_data["redirects"]["/en/cpp/labs/"],
            "/en/cpp/labs/first/")
        self.assertEqual(
            nav_data["redirects"]["/ru/cpp/"],
            "/ru/cpp/labs/assessment-1/")
        cfg_text = (self.out / "astro.config.mjs").read_text(
            encoding="utf-8")
        self.assertIn('"/en/cpp/": "/R/en/cpp/intro/"', cfg_text)
        # ... and no listing content is emitted for those routes.
        docs = self.out / "src" / "content" / "docs"
        for probe in ("en/cpp.md", "en/cpp/labs.md", "ru/cpp.md",
                      "en/dsa.md", "en/common/labs.md"):
            self.assertFalse((docs / probe).is_file(),
                             f"synthetic listing emitted: {probe}")

    def test_site_check_readonly(self):
        before = {p.resolve(): p.read_bytes()
                  for p in self.root.rglob("*") if p.is_file()
                  and ".git" not in p.parts}
        proc = run_publish("site", "build", "--course-repo", str(self.root),
                           "--out", str(self.out), "--check")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(self.out.exists())
        after = {p.resolve(): p.read_bytes()
                 for p in self.root.rglob("*") if p.is_file()
                 and ".git" not in p.parts}
        self.assertEqual(before, after)

    def test_site_out_inside_rejected(self):
        inside = self.root / "site-out"
        proc = run_publish("site", "build", "--course-repo", str(self.root),
                           "--out", str(inside))
        self.assertEqual(proc.returncode, 2)
        self.assertIn("outside", (proc.stdout + proc.stderr).lower())

    def test_site_npm_failure_clear_error(self):
        code, _m = self._run_handler_mocked(
            {"--out": str(self.out)}, npm_result=(1, "npm boom"))
        self.assertNotEqual(code, 0)
        # Projection + config still written for inspection.
        self.assertTrue((self.out / "astro.config.mjs").is_file())


class TestLabNumberDisplay(unittest.TestCase):
    """Numbered lab labels prefixed to the left (SITE-16)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        make_repo(self.root, dict(RICH_FILES))
        self.config, self.identity, self.final, self.files, \
            self.copies, self.nav = load_nav(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unit_numbered_lab_unpadded(self):
        from publishing.navigation import lab_display_label
        self.assertEqual(
            lab_display_label("en/common/labs/computer-architecture",
                              "en/labs/common/01_computer_architecture.md",
                              "Arch"),
            "1. Arch")

    def test_unit_lettered(self):
        from publishing.navigation import lab_display_label
        self.assertEqual(
            lab_display_label("en/common/labs/appendix",
                              "en/labs/common/21a_appendix.md",
                              "Appendix"),
            "21a. Appendix")

    def test_unit_unnumbered_lab_plain(self):
        from publishing.navigation import lab_display_label
        self.assertEqual(
            lab_display_label("en/cpp/labs/assessment-1",
                              "en/labs/cpp/test1.md",
                              "Assessment 1"),
            "Assessment 1")
        self.assertEqual(
            lab_display_label("en/common/labs/notes",
                              "en/labs/common/notes.md",
                              "Notes"),
            "Notes")

    def test_unit_non_lab_plain_despite_numbered_source(self):
        from publishing.navigation import lab_display_label
        self.assertEqual(
            lab_display_label("en/common/intro",
                              "en/00_intro/01_intro.md",
                              "Intro"),
            "Intro")

    def test_unit_ru_same_numbers(self):
        from publishing.navigation import lab_display_label
        self.assertEqual(
            lab_display_label("ru/common/labs/computer-architecture",
                              "ru/labs/common/01_computer_architecture.md",
                              "Арх"),
            "1. Арх")

    def test_unit_labs_first_layout(self):
        from publishing.navigation import (is_lab_slug, lab_display_label,
                                           lab_subject)
        self.assertTrue(is_lab_slug("ru/labs/basic/install"))
        self.assertEqual(lab_subject("ru/labs/basic/install"), "basic")
        self.assertEqual(
            lab_display_label("ru/labs/basic/install",
                              "labs/1_basic/01_install.md",
                              "Установка .NET"),
            "1. Установка .NET")
        self.assertEqual(
            lab_display_label("ru/labs/design/exam-prep",
                              "labs/2_design/exam_prep.md",
                              "Подготовка к экзамену"),
            "Подготовка к экзамену")
        # Too short or labs-less slugs are not labs.
        self.assertFalse(is_lab_slug("ru/labs"))
        self.assertFalse(is_lab_slug("ru/labs/basic"))
        self.assertFalse(is_lab_slug("ru/basic/install"))
        self.assertIsNone(lab_subject("ru/basic/install"))
        # Subject-first layout unchanged.
        self.assertTrue(is_lab_slug("ru/cpp/labs/instruction"))
        self.assertEqual(lab_subject("ru/cpp/labs/instruction"), "cpp")

    def test_sidebar_labs_first_sections_follow_repo_order(self):
        from types import SimpleNamespace
        from publishing.navigation import build_sidebars
        lang = SimpleNamespace(code="ru")
        from publishing.options import NavigationOptions
        config = SimpleNamespace(languages=[lang], navigation=NavigationOptions(
            group_labels={"labs": {"ru": "Лабораторные работы"}}))
        nav = [
            {"slug": "ru/labs/design/field-mask", "title": "Field Mask",
             "lang": "ru", "source": "labs/2_design/01_field_mask.md",
             "order": 1},
            {"slug": "ru/labs/advanced/di-container",
             "title": "Создание DI контейнера",
             "lang": "ru", "source": "labs/3_advanced/01_di_container.md",
             "order": 1},
            {"slug": "ru/labs/basic/install", "title": "Установка .NET",
             "lang": "ru", "source": "labs/1_basic/01_install.md",
             "order": 1},
        ]
        sidebar = build_sidebars(nav, config)["ru"]
        labs = next(
            g for g in sidebar if g["label"] == "Лабораторные работы")
        self.assertEqual([g["label"] for g in labs["items"]],
                         ["Basic", "Design", "Advanced"])
        basic = labs["items"][0]
        self.assertEqual(basic["items"][0]["label"], "1. Установка .NET")

    def test_lab_sequences_labs_first_follow_repo_order(self):
        from publishing.navigation import build_lab_sequences
        nav = [
            {"slug": "ru/labs/design/field-mask", "title": "Field Mask",
             "lang": "ru", "source": "labs/2_design/01_field_mask.md",
             "order": 1},
            {"slug": "ru/labs/basic/install", "title": "Установка .NET",
             "lang": "ru", "source": "labs/1_basic/01_install.md",
             "order": 1},
            {"slug": "ru/labs/basic/project", "title": "Проект",
             "lang": "ru", "source": "labs/1_basic/02_project.md",
             "order": 2},
        ]
        self.assertEqual(build_lab_sequences(nav)["ru"], [
            "ru/labs/basic/install",
            "ru/labs/basic/project",
            "ru/labs/design/field-mask",
        ])

    def test_unit_overview_untouched_and_deterministic(self):
        from publishing.navigation import build_sidebars, lab_display_label
        first = lab_display_label(
            "en/common/labs/computer-architecture",
            "en/labs/common/01_computer_architecture.md", "Arch")
        second = lab_display_label(
            "en/common/labs/computer-architecture",
            "en/labs/common/01_computer_architecture.md", "Arch")
        self.assertEqual(first, second)
        sidebars = build_sidebars(self.nav, self.config)
        en_common = next(
            g for g in sidebars["en"] if g["label"] == "Common Index Title")
        self.assertEqual(en_common["items"][0]["label"], "Overview")
        ru_common = next(
            g for g in sidebars["ru"] if g["label"] == "Общий Индекс")
        self.assertEqual(ru_common["items"][0]["label"], "Обзор")

    def test_sidebar_prefixed_order_assessment_last_plain(self):
        from publishing.navigation import build_sidebars

        def find_group(items, label):
            for n in items:
                if n.get("label") == label and "items" in n:
                    return n
                if "items" in n:
                    r = find_group(n["items"], label)
                    if r is not None:
                        return r
            return None

        sidebars = build_sidebars(self.nav, self.config)
        en_common = next(
            g for g in sidebars["en"] if g["label"] == "Common Index Title")
        labs = find_group([en_common], "Labs")
        self.assertIsNotNone(labs)
        self.assertEqual(
            [(x["label"], x["slug"]) for x in labs["items"]],
            [
                ("1. Arch", "en/common/labs/computer-architecture"),
                ("2. Second", "en/common/labs/second"),
                ("21a. Appendix", "en/common/labs/appendix"),
                ("Notes", "en/common/labs/notes"),
            ])
        # C++ labs: numbered prefixed, unnumbered + assessment plain,
        # assessment last.
        cpp_top = next(g for g in sidebars["en"] if g["label"] == "C++")
        cpp_labs = find_group([cpp_top], "Labs")
        self.assertIsNotNone(cpp_labs)
        self.assertEqual(
            [(x["label"], x["slug"]) for x in cpp_labs["items"]],
            [
                ("1. First", "en/cpp/labs/first"),
                ("2. Cpp Second", "en/cpp/labs/second"),
                ("Zeta", "en/cpp/labs/notes"),
                ("Assessment 1", "en/cpp/labs/assessment-1"),
            ])

    def test_starlight_explicit_lab_labels_omit_nonlab(self):
        from publishing.navigation import (
            build_sidebars, build_starlight_sidebar, strip_lang)
        per_locale = build_sidebars(self.nav, self.config)
        sidebar = build_starlight_sidebar(per_locale, self.config)

        def find_link(items, rest):
            for n in items:
                if n.get("slug") == rest:
                    return n
                if "items" in n:
                    r = find_link(n["items"], rest)
                    if r is not None:
                        return r
            return None

        lab = find_link(sidebar, "common/labs/computer-architecture")
        self.assertIsNotNone(lab)
        self.assertEqual(lab.get("label"), "1. Arch")
        self.assertEqual(lab.get("translations", {}).get("ru"), "1. Арх")
        unnumbered = find_link(sidebar, "cpp/labs/assessment-1")
        self.assertIsNotNone(unnumbered)
        # Unnumbered labs keep plain title but still need an explicit
        # label (same rule, no special-casing of the Starlight shape).
        self.assertEqual(unnumbered.get("label"), "Assessment 1")
        nonlab = find_link(sidebar, "common/intro")
        self.assertIsNotNone(nonlab)
        self.assertNotIn("label", nonlab)
        # Astro config contains the prefixed strings.
        from publishing.navigation import get_redirects
        from publishing.site import generate_astro_config
        redirects = get_redirects(self.config, self.final)
        text = generate_astro_config(
            self.config, self.identity, sidebar, redirects)
        self.assertIn("1. Arch", text)
        self.assertIn("21a. Appendix", text)

    def test_prev_next_labels_match_sidebar(self):
        from publishing.site import augment_projection_files
        aug = augment_projection_files(
            self.files, self.nav, self.identity, self.root, self.config)
        notes = aug["src/content/docs/en/common/labs/notes.md"]
        # Prev is 21a appendix, next crosses to first C++ lab.
        self.assertIn("21a. Appendix", notes)
        self.assertIn("1. First", notes)


class TestPlaygroundIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "course"
        self.out = Path(self.tmp.name) / "site-out"
        pg_files = {
            "visualizations/player/playground.html": '<!doctype html><html><head><link rel="stylesheet" href="player.css"><link rel="stylesheet" href="playground.css"><script defer src="playground.js"></script></head><body></body></html>\n',
            "visualizations/player/playground.css": "body {}\n",
            "visualizations/player/playground.js": "console.log('pg');\n",
            "visualizations/player/clang-worker.js": "console.log('w');\n",
            "visualizations/player/player.css": ".course-visualization {}\n",
            "visualizations/player/clang-trace-frontend.wasm": b"\x00asm\x01\x00\x00\x00",
        }
        cfg = dict(BASE_CONFIG)
        cfg["playground"] = {
            "source": "visualizations/player",
            "route": "playground",
            "sidebar_group": "cpp",
            "label": "Execution Playground",
        }
        files = {**RICH_FILES, **pg_files}
        make_repo(self.root, files, cfg=cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def test_generate_astro_config_cache_busts_site_assets(self):
        import hashlib
        from publishing.config import load_config
        from publishing.site import generate_astro_config
        (self.root / "visualizations/player/player.js").write_text("console.log('p');\n", encoding="utf-8")
        cfg_path = self.root / "course-publishing.json"
        cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg_data["site_assets"] = {
            "scripts": ["visualizations/player/player.js"],
            "styles": ["visualizations/player/player.css"],
        }
        cfg_path.write_text(json.dumps(cfg_data), encoding="utf-8")
        config, identity, _fin, _f, _cp, _nav = load_nav(self.root)
        js_h = hashlib.sha256((self.root / "visualizations/player/player.js").read_bytes()).hexdigest()[:8]
        css_h = hashlib.sha256((self.root / "visualizations/player/player.css").read_bytes()).hexdigest()[:8]
        astro_cfg = generate_astro_config(config, identity, [], {})
        self.assertIn(f"visualizations/player/player.js?v={js_h}", astro_cfg)
        self.assertIn(f"visualizations/player/player.css?v={css_h}", astro_cfg)

    def test_playground_config_sidebar_redirects_and_copy(self):
        from publishing.config import load_config
        from publishing.navigation import (
            build_sidebars, build_starlight_sidebar, get_playground_redirects)
        from publishing.site import run_site_build
        config = load_config(self.root)
        self.assertIsNotNone(config.playground)
        self.assertEqual(config.playground.label, "Execution Playground")
        self.assertEqual(config.playground.sidebar_group, "cpp")

        self.assertEqual(
            get_playground_redirects(config),
            {
                "/en/playground/": "/playground/?lang=en",
                "/ru/playground/": "/playground/?lang=ru",
            },
        )

        _c, _id, _fin, _f, _cp, nav = load_nav(self.root)
        per_locale = build_sidebars(nav, config)
        starlight = build_starlight_sidebar(per_locale, config)
        cpp_group = next(g for g in starlight if g["label"] == "C++")
        first = cpp_group["items"][0]
        self.assertEqual(first["label"], "Execution Playground")
        self.assertEqual(first["link"], "/playground/")
        self.assertEqual(
            first["attrs"],
            {
                "class": "cv-rainbow-link cv-rainbow-sidebar",
                "data-astro-reload": "",
            },
        )

        with mock.patch("publishing.site.run_npm_build", return_value=(0, "ok")):
            from types import SimpleNamespace
            code = run_site_build(self.root, SimpleNamespace(out=str(self.out), check=False))
        self.assertEqual(code, 0)

        cfg_text = (self.out / "astro.config.mjs").read_text(encoding="utf-8")
        self.assertIn("cv-rainbow-link cv-rainbow-sidebar", cfg_text)
        self.assertIn("cv-playground-url", cfg_text)
        self.assertIn('"/R/playground/"', cfg_text)
        self.assertIn('"/en/playground/": "/R/playground/?lang=en"', cfg_text)
        self.assertIn('"/ru/playground/": "/R/playground/?lang=ru"', cfg_text)

        pub_pg = self.out / "public" / "playground"
        self.assertTrue((pub_pg / "index.html").is_file())
        self.assertTrue((pub_pg / "playground.css").is_file())
        self.assertTrue((pub_pg / "playground.js").is_file())
        self.assertTrue((pub_pg / "clang-worker.js").is_file())
        self.assertTrue((pub_pg / "player.css").is_file())
        self.assertTrue((pub_pg / "clang-trace-frontend.wasm").is_file())

        import hashlib
        from html.parser import HTMLParser
        from urllib.parse import urlsplit

        index_html = (pub_pg / "index.html").read_text(encoding="utf-8")
        # Regression: non-raw f-string `\2` used to emit ASCII STX (\x02) instead of closing quotes.
        self.assertNotIn("\x02", index_html)
        for ch in index_html:
            self.assertFalse(ord(ch) < 32 and ch not in "\n\r\t", f"control char {ord(ch):#x} in index.html")

        class _AssetParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stylesheets: list[str] = []
                self.scripts: list[str] = []

            def handle_starttag(self, tag, attrs):
                attr_map = dict(attrs)
                if tag == "link" and attr_map.get("rel") == "stylesheet" and "href" in attr_map:
                    self.stylesheets.append(attr_map["href"])
                elif tag == "script" and "src" in attr_map:
                    self.scripts.append(attr_map["src"])

        parsed = _AssetParser()
        parsed.feed(index_html)
        expected_hashes = {
            name: hashlib.sha256((pub_pg / name).read_bytes()).hexdigest()[:8]
            for name in ("player.css", "playground.css", "playground.js")
        }
        self.assertEqual(
            parsed.stylesheets,
            [
                f"player.css?v={expected_hashes['player.css']}",
                f"playground.css?v={expected_hashes['playground.css']}",
            ],
        )
        self.assertEqual(
            parsed.scripts,
            [f"playground.js?v={expected_hashes['playground.js']}"],
        )
        for url in (*parsed.stylesheets, *parsed.scripts):
            rel = urlsplit(url).path.lstrip("./")
            self.assertTrue((pub_pg / rel).is_file(), f"emitted file missing for {url}")

    def test_playground_missing_file_rejected(self):
        from publishing.config import ConfigError, load_config
        (self.root / "visualizations/player/playground.js").unlink()
        with self.assertRaises(ConfigError):
            load_config(self.root)

    def test_inject_playground_site_header(self):
        from publishing.config import load_config
        from publishing.site import inject_playground_site_header
        config = load_config(self.root)
        dist = self.out / "dist"
        (dist / "en" / "first").mkdir(parents=True, exist_ok=True)
        (dist / "ru" / "first").mkdir(parents=True, exist_ok=True)
        (dist / "playground").mkdir(parents=True, exist_ok=True)

        en_page = (
            '<!DOCTYPE html><html lang="en" dir="ltr" data-theme="dark" data-has-toc data-has-sidebar class="astro-g5ptsecz">'
            '<head>'
            '<link rel="shortcut icon" href="/favicon.svg" type="image/svg+xml"/>'
            '<template id="theme-icons"><svg class="light"></svg><svg class="dark"></svg><svg class="auto"></svg></template>'
            '<link rel="stylesheet" href="/_astro/print.123.css" media="print">'
            '<link rel="stylesheet" href="/_astro/common.456.css">'
            '<script type="module" src="/_astro/page.789.js"></script>'
            '</head>'
            '<body>'
            '<header class="header astro-yntsjkba"><div class="header astro-by6fddyj">'
            '<div class="title-wrapper sl-flex astro-by6fddyj">'
            '<a href="/en/" class="site-title sl-flex astro-6rvad3va"><span class="astro-6rvad3va" translate="no">Course EN</span></a>'
            '</div>'
            '<div class="sl-flex print:hidden astro-by6fddyj">'
            '<site-search class="astro-by6fddyj astro-b5kgnn7o" data-translations="{&quot;placeholder&quot;:&quot;Search&quot;}">'
            '<button data-open-modal disabled aria-label="Search"><span aria-hidden="true">Search</span></button>'
            '<dialog aria-label="Search"><div class="dialog-frame"><button data-close-modal>Cancel</button><div id="starlight__search"></div></div></dialog>'
            '</site-search>'
            '<script type="module" src="/_astro/Search.abc.js"></script>'
            '</div>'
            '<div class="sl-hidden md:sl-flex print:hidden right-group astro-by6fddyj">'
            '<div class="sl-flex social-icons astro-by6fddyj"></div>'
            '<a class="cv-rainbow-link cv-rainbow-header" href="/playground/">Execution Playground</a>'
            '<starlight-theme-select><label><span class="sr-only">Select theme</span>'
            '<svg class="icon label-icon"></svg>'
            '<select><option value="dark">Dark</option><option value="light">Light</option><option value="auto" selected>Auto</option></select>'
            '</label></starlight-theme-select>'
            '<starlight-lang-select><label><span class="sr-only">Select language</span>'
            '<select><option value="/en/first/" selected>English</option><option value="/ru/first/">Русский</option></select>'
            '</label></starlight-lang-select>'
            '<script type="module">var e=class extends HTMLElement{};customElements.define(`starlight-lang-select`,e);</script>'
            '</div></div></header>'
            '</body></html>'
        )
        ru_page = (
            en_page
            .replace('href="/en/"', 'href="/ru/"')
            .replace('Course EN', 'Курс RU')
            .replace('&quot;Search&quot;', '&quot;Поиск&quot;')
            .replace('aria-label="Search"', 'aria-label="Поиск"')
            .replace('>Search<', '>Поиск<')
            .replace('>Cancel<', '>Отменить<')
            .replace('>Select theme<', '>Выберите тему<')
            .replace('>Dark<', '>Тёмная<')
            .replace('>Light<', '>Светлая<')
            .replace('>Auto<', '>Авто<')
            .replace('>Select language<', '>Выберите язык<')
        )
        (dist / "en" / "first" / "index.html").write_text(en_page, encoding="utf-8")
        (dist / "ru" / "first" / "index.html").write_text(ru_page, encoding="utf-8")
        (dist / "playground" / "index.html").write_text(
            '<!doctype html>\n<html lang="en" data-theme="dark">\n'
            '<script>\nconst query = new URLSearchParams(location.search);\n</script>\n'
            '<link rel="stylesheet" href="player.css?v=12345678">\n'
            '<link rel="stylesheet" href="playground.css?v=abcdef01">\n'
            '<script defer src="playground.js?v=89abcdef"></script>\n'
            '<body>\n  <div id="playground-root" class="pg-shell"></div>\n</body>\n</html>\n',
            encoding="utf-8",
        )

        self.assertTrue(inject_playground_site_header(dist, config))
        pg_html = (dist / "playground" / "index.html").read_text(encoding="utf-8")
        self.assertIn('<header class="header astro-yntsjkba">', pg_html)
        self.assertIn('/_astro/common.456.css', pg_html)
        self.assertIn('<link rel="stylesheet" href="player.css?v=12345678">', pg_html)
        self.assertIn('/_astro/Search.abc.js', pg_html)
        self.assertIn('<template id="theme-icons">', pg_html)
        self.assertNotIn('cv-rainbow-header', pg_html)
        self.assertIn('<option value="en" selected class="astro-2z5xp7gb">English</option>', pg_html)
        self.assertIn('<option value="ru" class="astro-2z5xp7gb">Русский</option>', pg_html)
        self.assertIn('"Курс RU"', pg_html)
        self.assertIn('"Выберите тему"', pg_html)
        self.assertIn('id="playground-root"', pg_html)

    def test_playground_write_then_header_injection_preserves_all_css_and_assets(self):
        import hashlib
        import shutil
        from html.parser import HTMLParser
        from types import SimpleNamespace
        from urllib.parse import urlsplit
        from publishing.site import run_site_build

        # Match the real visualizations/player/playground.html structure verbatim.
        real_pg_html = (
            '<!doctype html>\n'
            '<html lang="en" data-theme="dark">\n'
            '<meta charset="utf-8">\n'
            '<title>Playground</title>\n'
            '<script>\nconst query = new URLSearchParams(location.search);\n</script>\n'
            '<link rel="stylesheet" href="player.css">\n'
            '<link rel="stylesheet" href="playground.css">\n'
            '<script defer src="playground.js"></script>\n'
            '<body>\n'
            '  <div id="playground-root" class="pg-shell"></div>\n'
            '</body>\n'
            '</html>\n'
        )
        (self.root / "visualizations/player/playground.html").write_text(real_pg_html, encoding="utf-8")

        en_page = (
            '<!DOCTYPE html><html lang="en" dir="ltr" data-theme="dark" data-has-toc data-has-sidebar class="astro-g5ptsecz">'
            '<head>'
            '<link rel="shortcut icon" href="/favicon.svg" type="image/svg+xml"/>'
            '<template id="theme-icons"><svg class="light"></svg><svg class="dark"></svg><svg class="auto"></svg></template>'
            '<link rel="stylesheet" href="/_astro/common.456.css">'
            '<script type="module" src="/_astro/page.789.js"></script>'
            '</head>'
            '<body>'
            '<header class="header astro-yntsjkba"><div class="header astro-by6fddyj">'
            '<a href="/en/" class="site-title"><span>Course EN</span></a>'
            '<starlight-theme-select><label><span class="sr-only">Select theme</span>'
            '<select><option value="dark">Dark</option></select></label></starlight-theme-select>'
            '<starlight-lang-select><label><span class="sr-only">Select language</span>'
            '<select><option value="/en/first/" selected>English</option></select></label></starlight-lang-select>'
            '</div></header>'
            '</body></html>'
        )

        def fake_npm_build(out_dir: Path):
            shutil.copytree(out_dir / "public", out_dir / "dist", dirs_exist_ok=True)
            (out_dir / "dist" / "en" / "first").mkdir(parents=True, exist_ok=True)
            (out_dir / "dist" / "en" / "first" / "index.html").write_text(en_page, encoding="utf-8")
            (out_dir / "dist" / "_astro").mkdir(parents=True, exist_ok=True)
            (out_dir / "dist" / "_astro" / "common.456.css").write_text("header {}\n", encoding="utf-8")
            (out_dir / "dist" / "_astro" / "page.789.js").write_text("export {};\n", encoding="utf-8")
            return 0, "ok"

        with mock.patch("publishing.site.run_npm_build", side_effect=fake_npm_build):
            code = run_site_build(self.root, SimpleNamespace(out=str(self.out), check=False))
        self.assertEqual(code, 0)

        dist_pg = self.out / "dist" / "playground"
        pg_html = (dist_pg / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("\x02", pg_html)

        class _Parser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.stylesheets: list[str] = []
                self.scripts: list[str] = []
                self.worker_url: str | None = None

            def handle_starttag(self, tag, attrs):
                attr_map = dict(attrs)
                if tag == "link" and attr_map.get("rel") == "stylesheet" and "href" in attr_map:
                    self.stylesheets.append(attr_map["href"])
                elif tag == "script" and "src" in attr_map:
                    self.scripts.append(attr_map["src"])
                elif tag == "div" and attr_map.get("id") == "playground-root":
                    self.worker_url = attr_map.get("data-worker-url")

        parsed = _Parser()
        parsed.feed(pg_html)
        hashes = {
            name: hashlib.sha256((dist_pg / name).read_bytes()).hexdigest()[:8]
            for name in ("player.css", "playground.css", "playground.js", "clang-worker.js")
        }
        # Starlight CSS loads first, followed by player.css and playground.css with matching hashes.
        self.assertEqual(
            parsed.stylesheets,
            [
                "/_astro/common.456.css",
                f"player.css?v={hashes['player.css']}",
                f"playground.css?v={hashes['playground.css']}",
            ],
        )
        self.assertNotIn("const query = new URLSearchParams(location.search);\n</script>", pg_html)
        self.assertEqual(pg_html.count("window.StarlightThemeProvider"), 1)
        self.assertEqual(pg_html.count('<header class="header'), 1)
        self.assertIn(f"playground.js?v={hashes['playground.js']}", parsed.scripts)
        self.assertEqual(parsed.worker_url, f"./clang-worker.js?v={hashes['clang-worker.js']}")
        for url in (*parsed.stylesheets, *parsed.scripts, parsed.worker_url):
            path_part = urlsplit(url).path
            target = (self.out / "dist" / path_part.lstrip("/")) if path_part.startswith("/") else (dist_pg / path_part.lstrip("./"))
            self.assertTrue(target.is_file(), f"asset {url} did not resolve to an emitted file at {target}")

    def test_inject_head_falls_back_when_script_is_not_before_player_css(self):
        from publishing.site import _inject_into_playground_html
        pg_html = (
            '<!DOCTYPE html><html lang="en"><head>'
            '<link rel="stylesheet" href="player.css?v=deadbeef">'
            '<script>console.log("later");</script>'
            '</head><body><div id="playground-root"></div></body></html>'
        )
        result = _inject_into_playground_html(
            pg_html,
            html_class_attr=' class="astro-x"',
            injected_head='<link rel="stylesheet" href="/_astro/common.css">',
            header_html='<header></header>',
            locale_sync_script='<script>sync()</script>',
        )
        self.assertIn('<link rel="stylesheet" href="/_astro/common.css">\n<link rel="stylesheet" href="player.css?v=deadbeef">', result)
        self.assertIn('<script>console.log("later");</script>', result)

    def test_rewrite_playground_html_replaces_existing_worker_url_and_ignores_other_elements(self):
        from publishing.site import _rewrite_playground_html
        html_with_existing = (
            '<div data-worker-url="./other.js"></div>'
            '<div id="playground-root" data-worker-url="./old.js" class="pg-shell"></div>'
        )
        updated = _rewrite_playground_html(html_with_existing, {}, "cafebabe")
        self.assertIn('<div data-worker-url="./other.js"></div>', updated)
        self.assertIn(
            '<div id="playground-root" data-worker-url="./clang-worker.js?v=cafebabe" class="pg-shell"></div>',
            updated,
        )
        html_with_unrelated = (
            '<div data-worker-url="./other.js"></div>'
            '<div id="playground-root" class="pg-shell"></div>'
        )
        injected = _rewrite_playground_html(html_with_unrelated, {}, "cafebabe")
        self.assertIn(
            '<div id="playground-root" class="pg-shell" data-worker-url="./clang-worker.js?v=cafebabe"></div>',
            injected,
        )
        # Do not match `data-id="playground-root"` or `x-data-worker-url=`, and preserve `/>`.
        html_with_prefixed_attrs = (
            '<div data-id="playground-root"></div>'
            '<div id="playground-root" x-data-worker-url="./keep.js"/>'
        )
        safe = _rewrite_playground_html(html_with_prefixed_attrs, {}, "cafebabe")
        self.assertIn('<div data-id="playground-root"></div>', safe)
        self.assertIn(
            '<div id="playground-root" x-data-worker-url="./keep.js" data-worker-url="./clang-worker.js?v=cafebabe"/>',
            safe,
        )

    def test_inject_head_preserves_unrelated_script_and_handles_attributed_body(self):
        from publishing.site import _inject_into_playground_html
        pg_html = (
            '<!DOCTYPE html><html lang="en"><head>'
            '<script>window.customFlag = true;</script>\n'
            '<link rel="stylesheet" href="player.css?v=deadbeef">'
            '</head><body class="pg-page"><div id="playground-root"></div></body></html>'
        )
        result = _inject_into_playground_html(
            pg_html,
            html_class_attr=' class="astro-x"',
            injected_head='<link rel="stylesheet" href="/_astro/common.css">',
            header_html='<header class="h"></header>',
            locale_sync_script='<script>sync()</script>',
        )
        self.assertIn('<script>window.customFlag = true;</script>', result)
        self.assertIn(
            '<link rel="stylesheet" href="/_astro/common.css">\n<link rel="stylesheet" href="player.css?v=deadbeef">',
            result,
        )
        self.assertIn('<body class="pg-page">\n  <header class="h"></header>\n  <script>sync()</script>', result)

        # Two inline scripts before player.css: only the adjacent bootstrap script is replaced.
        unrelated_then_bootstrap = (
            '<!DOCTYPE html><html lang="en"><head>'
            '<script>window.keep = 1;</script>\n'
            '<script>const q = new URLSearchParams(location.search);</script>\n'
            '<link rel="stylesheet" href="player.css?v=deadbeef">'
            '</head><body></body></html>'
        )
        res1 = _inject_into_playground_html(
            unrelated_then_bootstrap,
            html_class_attr='',
            injected_head='<link rel="stylesheet" href="/_astro/common.css">',
            header_html='<header></header>',
            locale_sync_script='',
        )
        self.assertIn('<script>window.keep = 1;</script>', res1)
        self.assertNotIn('URLSearchParams', res1)
        self.assertIn('<link rel="stylesheet" href="/_astro/common.css">\n<link rel="stylesheet" href="player.css?v=deadbeef">', res1)

        bootstrap_then_unrelated = (
            '<!DOCTYPE html><html lang="en"><head>'
            '<script>const q = new URLSearchParams(location.search);</script>\n'
            '<script>window.keep = 2;</script>\n'
            '<link rel="stylesheet" href="player.css?v=deadbeef">'
            '</head><body></body></html>'
        )
        res2 = _inject_into_playground_html(
            bootstrap_then_unrelated,
            html_class_attr='',
            injected_head='<link rel="stylesheet" href="/_astro/common.css">',
            header_html='<header></header>',
            locale_sync_script='',
        )
        self.assertIn('<script>window.keep = 2;</script>', res2)
        self.assertIn('<link rel="stylesheet" href="/_astro/common.css">\n<link rel="stylesheet" href="player.css?v=deadbeef">', res2)

    def test_rewrite_and_inject_handle_extra_attrs_comments_quotes_and_fallbacks(self):
        from publishing.site import (
            _inject_into_playground_html,
            _playground_locale_sync_script,
            _rewrite_playground_html,
        )
        # Comments, quoted '>' in attrs, non-div root, and data-worker-url text inside another attr.
        tricky = (
            '<!-- <div id="playground-root"></div> -->'
            '<main id="playground-root" title="a>b data-worker-url=fake"></main>'
        )
        rewritten = _rewrite_playground_html(tricky, {}, "11223344")
        self.assertIn('<!-- <div id="playground-root"></div> -->', rewritten)
        self.assertIn(
            '<main id="playground-root" title="a>b data-worker-url=fake" data-worker-url="./clang-worker.js?v=11223344"></main>',
            rewritten,
        )

        # Extra attributes on player.css link still place Starlight CSS first and replace bootstrap script.
        extra_attr_html = (
            '<!doctype html><html lang="en">'
            '<script>const q = new URLSearchParams(location.search);</script>\n'
            '<link rel="stylesheet" href="player.css?v=1" crossorigin>\n'
            '<link rel="stylesheet" href="playground.css?v=2">\n'
            '<body></body></html>'
        )
        injected = _inject_into_playground_html(
            extra_attr_html,
            html_class_attr='',
            injected_head='<link rel="stylesheet" href="/_astro/common.css">',
            header_html='<header></header>',
            locale_sync_script='',
        )
        self.assertNotIn("URLSearchParams", injected)
        self.assertLess(
            injected.index('/_astro/common.css'),
            injected.index('player.css?v=1'),
        )

        # Fallback without player.css still inserts Starlight CSS before playground.css.
        no_player_css = (
            '<!doctype html><html lang="en">'
            '<link rel="stylesheet" href="playground.css?v=2">\n'
            '<body></body></html>'
        )
        fallback = _inject_into_playground_html(
            no_player_css,
            html_class_attr='',
            injected_head='<link rel="stylesheet" href="/_astro/common.css">',
            header_html='<header></header>',
            locale_sync_script='',
        )
        self.assertLess(
            fallback.index('/_astro/common.css'),
            fallback.index('playground.css?v=2'),
        )

        # Locale sync script escapes '<' so '</script>' in labels cannot break inline script.
        script = _playground_locale_sync_script(
            {"en": {"titleText": "A </script> B"}}, "en"
        )
        self.assertNotIn("A </script> B", script)
        self.assertIn("\\u003c/script>", script)

    def test_html_parser_offsets_unquoted_attrs_comments_and_head_boundaries(self):
        from types import SimpleNamespace
        from publishing.site import (
            _inject_into_playground_html,
            _rewrite_playground_html,
            _rewrite_starlight_lang_select,
        )
        # Non-LF line breaks (\r, \f, \u2028) mixed with \n must not shift tag offsets.
        mixed_nl = (
            "<!doctype html>\r\n"
            "<!--\rform\ffeed\u2028sep-->\n"
            '<html lang="en" class="pg-custom">\n'
            '<head><title>PG</title></head>\n'
            '<body><div id="playground-root" data-worker-url=./clang-worker.js?v=old data-base=/app/></div>'
            '<script defer src="playground.js"></script></body></html>'
        )
        rewritten = _rewrite_playground_html(mixed_nl, {"playground.js": "abcdef01"}, "deadbeef")
        self.assertIn(
            '<div id="playground-root" data-worker-url="./clang-worker.js?v=deadbeef" data-base=/app/></div>',
            rewritten,
        )
        self.assertIn('<script defer src="playground.js?v=abcdef01"></script>', rewritten)

        # Missing player.css when <script> lives in <body> must still inject into <head>,
        # and merge Starlight classes into existing <html class="..."> without duplicate class attrs.
        injected = _inject_into_playground_html(
            rewritten,
            html_class_attr=' class="astro-g5ptsecz"',
            injected_head='<link rel="stylesheet" href="/_astro/common.css">',
            header_html='<header class="h"></header>',
            locale_sync_script='<script>sync()</script>',
        )
        self.assertIn('class="pg-custom astro-g5ptsecz"', injected)
        self.assertEqual(injected.split("<head>")[0].count("class="), 1)
        self.assertLess(injected.index("/_astro/common.css"), injected.index("</head>"))
        self.assertLess(injected.index("</head>"), injected.index('<header class="h"></header>'))

        # Commented <script> with URLSearchParams before an unrelated <script> must not swallow it;
        # commented <html> must not be mutated.
        commented = (
            '<!-- <html> -->\n'
            '<!doctype html><html lang="en"><head>'
            '<!-- <script>const q = new URLSearchParams(location.search); -->\n'
            '<script>window.keep = 1;</script>\n'
            '<link rel="stylesheet" href="player.css?v=1">'
            '</head><body></body></html>'
        )
        res = _inject_into_playground_html(
            commented,
            html_class_attr=' class="astro-x"',
            injected_head='<link rel="stylesheet" href="/_astro/common.css">',
            header_html='<header></header>',
            locale_sync_script='',
        )
        self.assertIn('<!-- <html> -->', res)
        self.assertIn('<script>window.keep = 1;</script>', res)
        self.assertIn('<html lang="en" dir="ltr" data-has-toc data-has-sidebar class="astro-x">', res)

        # _rewrite_starlight_lang_select must safely handle non-ASCII / '<' in default_lang.
        header = (
            '<starlight-lang-select><select><option>x</option></select></starlight-lang-select>'
            "<script>customElements.define('starlight-lang-select', class {});</script>"
        )
        rewritten_hdr = _rewrite_starlight_lang_select(
            header, [SimpleNamespace(code="en", label="EN")], "ru</script>я"
        )
        self.assertIn("\\u003c/script>", rewritten_hdr)


if __name__ == "__main__":
    unittest.main()
