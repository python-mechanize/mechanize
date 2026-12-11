"""Run reusable browser workflows and collect per-step results."""

import math
import time
from dataclasses import dataclass, field
from urllib.parse import urldefrag

from ._mechanize import LinkNotFoundError
from .polyglot import HTTPError, URLError


@dataclass(frozen=True)
class RetryPolicy:
    """Retry selected HTTP statuses, connection errors, and timeouts on GETs."""

    attempts: int = 1
    delay: float = 0
    statuses: tuple = (429, 502, 503, 504)

    def __post_init__(self):
        if type(self.attempts) is not int or self.attempts < 1:
            raise ValueError("attempts must be a positive integer")
        if not math.isfinite(self.delay) or self.delay < 0:
            raise ValueError("delay must be finite and nonnegative")
        object.__setattr__(self, "statuses", tuple(self.statuses))

    def _matches(self, error):
        if isinstance(error, HTTPError):
            return error.code in self.statuses
        if isinstance(error, URLError):
            error = error.reason
        return isinstance(error, (ConnectionError, TimeoutError))


@dataclass(frozen=True)
class WorkflowStepResult:
    """Result of one executed step. A successful step has no error."""

    name: str
    elapsed: float
    retries: int
    error: Exception | None = field(default=None, repr=False)


@dataclass
class WorkflowResult:
    """Results and extracted items in execution order."""

    steps: list = field(default_factory=list)
    items: list = field(default_factory=list)

    @property
    def ok(self):
        """Whether all executed steps succeeded."""
        return all(step.error is None for step in self.steps)


class _Run:
    def __init__(self, browser, policy, items):
        self.browser = browser
        self.policy = policy
        self.items = items
        self.retries = 0

    def visit(self, make_request):
        for attempt in range(self.policy.attempts):
            request = make_request()
            try:
                response = self.browser.open_novisit(request)
            except (HTTPError, URLError, ConnectionError, TimeoutError) as error:
                if attempt + 1 == self.policy.attempts or not self.policy._matches(error):
                    raise
                if isinstance(error, HTTPError):
                    error.close()
                self.retries += 1
                if self.policy.delay:
                    time.sleep(self.policy.delay)
            else:
                self.browser.visit_response(response)
                return

    def paginate(self, extract, next_link, max_pages):
        seen = set()
        for page in range(max_pages):
            url = urldefrag(self.browser.geturl()).url
            if url in seen:
                break
            seen.add(url)
            self.items.extend(extract(self.browser))
            if page + 1 == max_pages:
                break
            try:
                link = self.browser.find_link(**next_link)
            except LinkNotFoundError:
                break
            if urldefrag(link.absolute_url).url in seen:
                break
            self.visit(lambda: self.browser.click_link(link))


class Workflow:
    """Build a reusable sequence of steps to run against a Browser."""

    def __init__(self, *, retry=None):
        self._retry = RetryPolicy() if retry is None else retry
        self._steps = []

    def _add(self, name, action):
        self._steps.append((name, action))
        return self

    def open(self, url):
        """Visit a URL with a GET request."""
        if not isinstance(url, str):
            raise TypeError("open expects a URL string")
        return self._add("open", lambda run: run.visit(lambda: url))

    def select_form(self, **selector):
        """Select a form using the Browser.select_form keyword arguments."""
        return self._add("select_form", lambda run: run.browser.select_form(**selector))

    def fill(self, **values):
        """Set fields on the selected form by name."""
        def fill_fields(run):
            for name, value in values.items():
                run.browser[name] = value

        return self._add("fill", fill_fields)

    def submit(self, **selector):
        """Submit the selected form once using the Browser.submit keyword arguments."""
        return self._add("submit", lambda run: run.browser.submit(**selector))

    def expect_title(self, title):
        """Fail the workflow if the current page title differs."""
        def check_title(run):
            if run.browser.title() != title:
                raise ValueError("page title did not match")

        return self._add("expect_title", check_title)

    def extract(self, extractor):
        """Append the items yielded by extractor(browser) for the current page."""
        return self._add("extract", lambda run: run.items.extend(extractor(run.browser)))

    def paginate(self, extractor, *, next_link, max_pages):
        """Extract the current and subsequent pages using a find_link selector."""
        if type(max_pages) is not int or max_pages < 1:
            raise ValueError("max_pages must be a positive integer")
        selector = dict(next_link)
        return self._add("paginate", lambda run: run.paginate(extractor, selector, max_pages))

    def run(self, browser):
        """Run against the supplied browser, returning results up to the first failure."""
        result = WorkflowResult()
        run = _Run(browser, self._retry, result.items)
        for name, action in tuple(self._steps):
            run.retries = 0
            started = time.monotonic()
            error = None
            try:
                action(run)
            except Exception as exc:
                error = exc
            result.steps.append(WorkflowStepResult(name, time.monotonic() - started, run.retries, error))
            if error is not None:
                break
        return result
