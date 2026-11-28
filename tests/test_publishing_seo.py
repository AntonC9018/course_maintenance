"""Search-engine metadata helpers (robots.txt, page descriptions)."""

import unittest

from publishing.seo import (
    derive_description, parse_google_site_verification, robots_txt,
    verification_files)


class TestRobotsTxt(unittest.TestCase):
    def test_custom_domain_root(self):
        self.assertEqual(
            robots_txt("https://csharp.example.top", "/"),
            "User-agent: *\nAllow: /\n\n"
            "Sitemap: https://csharp.example.top/sitemap-index.xml\n")

    def test_project_base(self):
        self.assertIn("Sitemap: https://O.github.io/R/sitemap-index.xml",
                      robots_txt("https://O.github.io", "/R/"))


class TestDeriveDescription(unittest.TestCase):
    BODY = (
        "<!-- course-site-backlink:start -->\n[Site](https://x/)\n"
        "<!-- course-site-backlink:end -->\n"
        "# 1. Install .NET\n\n- [Video](https://youtube.com/x)\n\n"
        "## Task\n\n```sh\ndotnet run\n```\n\n"
        "1. Install **.NET** on your [computer](https://dot.net).\n"
        "2. Check that `dotnet` runs.\n")

    def test_takes_prose_skipping_noise(self):
        self.assertEqual(
            derive_description("Install .NET", self.BODY),
            "Install .NET. Install .NET on your computer. "
            "Check that dotnet runs.")

    def test_truncates_at_word(self):
        text = derive_description("T", "word " * 100, limit=40)
        self.assertLessEqual(len(text), 40)
        self.assertTrue(text.endswith("word…"))

    def test_title_fallback(self):
        self.assertEqual(derive_description("Only", "# H\n```\nx\n```\n"),
                         "Only")

    def test_skips_tables_but_keeps_pipe_prose(self):
        body = ("Column A | Column B\n--- | ---:\n--- | two\n"
                "| three | four |\n\nUse A | B in prose.\n"
                "| This is also prose.")
        self.assertEqual(derive_description("T", body),
                         "T. Use A | B in prose. | This is also prose.")

    def test_fence_closer_matches_character_length_and_has_no_suffix(self):
        body = ("````python\n~~~\nStill code.\n```\nStill code.\n"
                "```` trailing text\nStill code.\n"
                "````<!-- trailing comment -->\nStill code.\n"
                "`````  \t\nProse.")
        self.assertEqual(derive_description("T", body), "T. Prose.")

    def test_skips_indented_code_but_keeps_list_prose(self):
        body = "    code\n\tcode\n  \tcode\n   - List prose."
        self.assertEqual(derive_description("T", body), "T. List prose.")

    def test_preserves_inline_code_while_cleaning_surrounding_markup(self):
        body = ("<!-- hidden --><b>Use</b> **this**: "
                "``<T>  a_b * ` [x](url) <!-- literal -->``.")
        self.assertEqual(derive_description("T", body),
                         "T. Use this: <T>  a_b * ` [x](url) <!-- literal -->.")
        self.assertEqual(derive_description("T", "```a_b``` is code."),
                         "T. a_b is code.")


class TestGoogleSiteVerification(unittest.TestCase):
    def test_files(self):
        names = parse_google_site_verification(["google0a1b.html"])
        self.assertEqual(verification_files(names), {
            "google0a1b.html": "google-site-verification: google0a1b.html"})

    def test_absent(self):
        self.assertEqual(parse_google_site_verification(None), ())

    def test_rejects_paths(self):
        for bad in ("../x.html", ["../google1.html"], ["index.html"]):
            with self.assertRaises(ValueError):
                parse_google_site_verification(bad)


if __name__ == "__main__":
    unittest.main()
