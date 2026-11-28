"""Search-engine metadata helpers (robots.txt, page descriptions)."""

import unittest

from publishing.seo import derive_description, robots_txt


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


if __name__ == "__main__":
    unittest.main()
