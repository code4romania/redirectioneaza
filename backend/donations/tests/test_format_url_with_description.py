import logging

from django.test import SimpleTestCase

from donations.views import redirections as module_under_test
from donations.views.redirections import format_url_with_description


class FormatUrlWithDescriptionTests(SimpleTestCase):
    def assertFormats(self, cases: dict[str | None, tuple[str, str]]):
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(format_url_with_description(value), expected)

    def test_empty_values_return_empty_strings(self):
        self.assertFormats(
            {
                None: ("", ""),
                "": ("", ""),
            }
        )

    def test_happy_paths(self):
        self.assertFormats(
            {
                "https://example.com/about": ("https://example.com/about", "example.com/about"),
                "https://example.com": ("https://example.com", "example.com"),
                "http://www.example.com": ("http://www.example.com", "www.example.com"),
            }
        )

    def test_missing_scheme_defaults_to_http(self):
        self.assertFormats(
            {
                "example.com": ("http://example.com", "example.com"),
                "www.example.com": ("http://www.example.com", "www.example.com"),
                "//example.com/path": ("http://example.com/path", "example.com/path"),
                "example.com/some/path": ("http://example.com/some/path", "example.com/some/path"),
                "sub.example.org/a/b/c": ("http://sub.example.org/a/b/c", "sub.example.org/a/b/c"),
            }
        )

    def test_trailing_slash_is_stripped_from_description_only(self):
        self.assertFormats(
            {
                "https://example.com/page/": ("https://example.com/page/", "example.com/page"),
                "https://example.com/": ("https://example.com/", "example.com"),
                "example.com/": ("http://example.com/", "example.com"),
            }
        )

    def test_query_and_fragment_are_stripped_from_description_only(self):
        self.assertFormats(
            {
                "https://example.com/page?a=1#top": ("https://example.com/page?a=1#top", "example.com/page"),
                "example.com/page?a=1#top": ("http://example.com/page?a=1#top", "example.com/page"),
                "example.com?a=1": ("http://example.com?a=1", "example.com"),
            }
        )

    def test_invalid_url_returns_empty_and_is_logged(self):
        with self.assertLogs(module_under_test.logger, level=logging.ERROR) as logs:
            result = format_url_with_description("http://[::1")

        self.assertEqual(result, ("", ""))
        self.assertIsNotNone(logs.records[0].exc_info)
