"""Slice C demo checks: files exist, zero external resources, contract hooks.

Run from the repo root: python3 -m unittest tests.test_demo
(or python3 tests/test_demo.py). Paths resolve relative to this file so the
tests also pass from any working directory.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


def read(*parts):
    with open(os.path.join(*parts), encoding="utf-8") as fh:
        return fh.read()


class DemoFilesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = read(WEB, "index.html")
        cls.js = read(WEB, "sundial.js")
        cls.css = read(WEB, "style.css")
        cls.all = cls.html + cls.js + cls.css

    def test_demo_files_exist_and_nonempty(self):
        for name in ("index.html", "sundial.js", "style.css"):
            path = os.path.join(WEB, name)
            self.assertTrue(os.path.isfile(path), name)
            self.assertGreater(os.path.getsize(path), 500, name)

    def test_root_redirects_to_web(self):
        self.assertIn("url=web/", read(ROOT, "index.html"))

    def test_zero_external_resources(self):
        # No fetched subresources: no http(s) src/href, no CSS url()/import,
        # no protocol-relative or CDN references. The SVG favicon's xmlns
        # namespace identifier is a name, not a fetch, and is allowed.
        self.assertNotRegex(self.all, r'(?:src|href)\s*=\s*["\']https?://')
        self.assertNotRegex(self.all, r'(?:src|href)\s*=\s*["\']//')
        self.assertNotIn("@import", self.css)
        self.assertNotRegex(self.css, r"url\(\s*['\"]?https?:")
        self.assertNotIn("https://", self.all)
        for match in re.findall(r"http://[^\s\"')]+", self.all):
            self.assertTrue(match.startswith("http://www.w3.org/2000/svg"),
                            "external URL: " + match)
        # Local assets are referenced relatively.
        self.assertIn('href="style.css"', self.html)
        self.assertIn('src="sundial.js"', self.html)

    def test_favicon_inline_data_uri(self):
        self.assertRegex(self.html, r'rel="icon" href="data:image/svg\+xml,')

    def test_simulation_label_and_authoritative_bench(self):
        self.assertIn("In-browser simulation", self.html)
        self.assertIn("bench/results.json", self.html)
        self.assertIn("authoritative", self.html)

    def test_policy_toggle_all_four(self):
        for policy in ("sundial", "raw", "ntp", "clock"):
            self.assertIn('name="policy" value="%s"' % policy, self.html)
        self.assertIn("sundial_raw", self.html)

    def test_scenario_selector_all_seven(self):
        for scenario in ("clear", "cloudy", "overcast_week", "clock_drift",
                         "ntp_outage", "high_latitude_winter",
                         "equation_of_time_peak"):
            self.assertIn('value="%s"' % scenario, self.html)
            self.assertIn(scenario, self.js)

    def test_counters_in_words_hooks(self):
        for counter in ("counter-error", "counter-availability",
                        "counter-missed"):
            self.assertIn('id="%s"' % counter, self.html)
        self.assertIn("minutesWords", self.js)
        self.assertIn("missed", self.html)

    def test_animated_sundial_cloud_and_eot_visuals(self):
        self.assertIn('<canvas id="scene"', self.html)
        for token in ("gnomon", "cloudCover", "equationOfTime",
                      "NO READING", "sunrise", "requestAnimationFrame"):
            self.assertIn(token, self.js, token)
        self.assertIn('id="eot-track"', self.html)

    def test_loading_keyboard_and_reduced_motion(self):
        self.assertIn('id="loading"', self.html)
        self.assertIn("prefers-reduced-motion", self.css)
        self.assertIn("prefers-reduced-motion", self.js)
        self.assertIn("keydown", self.js)
        for key in ("ArrowRight", "ArrowLeft"):
            self.assertIn(key, self.js)


if __name__ == "__main__":
    unittest.main()
