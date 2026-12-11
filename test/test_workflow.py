import re
from collections import deque
from unittest import TestCase
from unittest.mock import patch

import mechanize


class FixtureBrowser(mechanize.Browser):
    default_schemes = []
    default_features = ["_cookies"]


class FixtureHandler(mechanize.BaseHandler):
    def __init__(self, exchanges):
        self.exchanges = deque(exchanges)
        self.requests = []

    def https_open(self, request):
        self.requests.append(request)
        if not self.exchanges:
            raise AssertionError("unexpected request")
        method, url, result = self.exchanges.popleft()
        if (method, url) != (request.get_method(), request.get_full_url()):
            raise AssertionError("request did not match fixture")
        if isinstance(result, Exception):
            raise result
        return mechanize.make_response(result[1], [("Content-Type", "text/html")], url, code=result[0])


class WorkflowTests(TestCase):
    def browser(self, *exchanges):
        browser = FixtureBrowser()
        handler = FixtureHandler(exchanges)
        browser.add_handler(handler)
        self.addCleanup(browser.close)
        return browser, handler

    def test_offline_form_and_paginated_extraction(self):
        home = "https://example.com/"
        results = home + "search"
        page2 = results + "?page=2"
        browser, fixtures = self.browser(
            ("GET", home, (200, '<form name="search" method="POST" action="/search"><input name="query"></form>')),
            ("POST", results, (200, '<title>Results</title><a href="/item/1">One</a><a href="?page=2">Next</a>')),
            ("GET", page2, (200, '<a href="/item/2">Two</a>')),
        )

        def product_links(page):
            return [(link.text, link.absolute_url) for link in page.links(url_regex=re.compile(r"^/item/"))]

        workflow = (
            mechanize.Workflow().open(home).select_form(name="search")
            .fill(query="notebooks").submit().expect_title("Results")
            .paginate(product_links, next_link={"text": "Next"}, max_pages=4)
        )
        result = workflow.run(browser)
        self.assertTrue(result.ok, [step.error for step in result.steps])
        self.assertEqual([step.name for step in result.steps],
                         ["open", "select_form", "fill", "submit", "expect_title", "paginate"])
        self.assertEqual(result.items, [("One", home + "item/1"), ("Two", home + "item/2")])
        self.assertEqual(fixtures.requests[1].get_data(), "query=notebooks")
        self.assertEqual(browser.geturl(), page2)
        self.assertFalse(fixtures.exchanges)

    def test_pagination_stops_at_limit_or_repeated_url(self):
        home = "https://example.com/"
        for path, limit in (("/other", 1), ("/#top", 3)):
            with self.subTest(path=path, limit=limit):
                browser, fixtures = self.browser(("GET", home, (200, f'<a href="{path}">Next</a>')))
                result = (
                    mechanize.Workflow().open(home)
                    .paginate(lambda page: [page.geturl()], next_link={"text": "Next"}, max_pages=limit)
                    .run(browser)
                )
                self.assertTrue(result.ok)
                self.assertEqual(result.items, [home])
                self.assertEqual(len(fixtures.requests), 1)

    def test_get_retries_and_visits_only_the_successful_response(self):
        home = "https://example.com/"
        page2 = home + "second"
        browser, fixtures = self.browser(
            ("GET", home, (200, "<title>First</title>")),
            ("GET", page2, (503, "")),
            ("GET", page2, mechanize.URLError(TimeoutError())),
            ("GET", page2, (200, "<title>Second</title>")),
        )
        retry = mechanize.RetryPolicy(attempts=3, delay=0.2)
        workflow = (
            mechanize.Workflow(retry=retry).open(home).extract(lambda page: [page.title()]).open("second")
            .extract(lambda page: [page.title()])
        )
        with patch("mechanize._workflow.time.sleep") as sleep:
            result = workflow.run(browser)
        self.assertTrue(result.ok, [step.error for step in result.steps])
        self.assertEqual(result.items, ["First", "Second"])
        self.assertEqual([step.retries for step in result.steps], [0, 0, 2, 0])
        self.assertEqual([call.args for call in sleep.call_args_list], [(0.2,), (0.2,)])
        self.assertEqual(browser.back().geturl(), home)
        self.assertFalse(fixtures.exchanges)

    def test_pagination_retries_only_the_next_page(self):
        home = "https://example.com/"
        page2 = home + "second"
        browser, fixtures = self.browser(
            ("GET", home, (200, '<a href="/second">Next</a>')),
            ("GET", page2, (503, "")),
            ("GET", page2, (200, "")),
        )
        result = (
            mechanize.Workflow(retry=mechanize.RetryPolicy(attempts=2)).open(home)
            .paginate(lambda page: [page.geturl()], next_link={"text": "Next"}, max_pages=2)
            .run(browser)
        )
        self.assertTrue(result.ok)
        self.assertEqual(result.items, [home, page2])
        self.assertEqual(result.steps[-1].retries, 1)
        self.assertFalse(fixtures.exchanges)

    def test_form_submission_is_never_retried(self):
        home = "https://example.com/"
        browser, fixtures = self.browser(
            ("GET", home, (200, '<form method="POST"><input name="query"></form>')),
            ("POST", home, (503, "")),
        )
        result = (
            mechanize.Workflow(retry=mechanize.RetryPolicy(attempts=3))
            .open(home).select_form(nr=0).fill(query="notebooks").submit().expect_title("Results")
            .run(browser)
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.steps[-1].name, "submit")
        self.assertEqual(result.steps[-1].error.code, 503)
        self.assertEqual(result.steps[-1].retries, 0)
        self.assertEqual(len(fixtures.requests), 2)

    def test_unlisted_status_is_not_retried(self):
        home = "https://example.com/"
        browser, fixtures = self.browser(("GET", home, (503, "")))
        result = (
            mechanize.Workflow(retry=mechanize.RetryPolicy(attempts=3, statuses=(429,)))
            .open(home).run(browser)
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.steps[0].error.code, 503)
        self.assertEqual(len(fixtures.requests), 1)

    def test_failure_retains_extracted_items_and_stops_later_steps(self):
        home = "https://example.com/"
        browser, fixtures = self.browser(("GET", home, (200, "<title>Catalog</title>")))
        result = (
            mechanize.Workflow().open(home).extract(lambda page: [page.title()])
            .expect_title("Different title").open(home + "later").run(browser)
        )
        self.assertFalse(result.ok)
        self.assertEqual(result.items, ["Catalog"])
        self.assertEqual(result.steps[-1].name, "expect_title")
        self.assertIsInstance(result.steps[-1].error, ValueError)
        self.assertEqual(len(fixtures.requests), 1)
