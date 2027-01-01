#!/usr/bin/env python
"""Tests for mechanize.Browser."""

import base64
import copy
import gzip
import os
import re
import struct
import zlib
from io import BytesIO
from unittest import TestCase, mock, skipUnless

import mechanize
import mechanize._response
import mechanize._testcase
from mechanize._gzip import (HTTPGzipProcessor, compress_readable_output,
                             zstd)
from mechanize.polyglot import (HTTPConnection, addinfourl, codepoint_to_chr,
                                create_response_info, iteritems, quote,
                                unicode_type)

em_dash = codepoint_to_chr(0x2014)


# XXX these 'mock' classes are badly in need of simplification / removal
# (note this stuff is also used by test_useragent.py and test_browser.doctest)
class MockMethod:
    def __init__(self, meth_name, action, handle):
        self.meth_name = meth_name
        self.handle = handle
        self.action = action

    def __call__(self, *args):
        return self.handle(self.meth_name, self.action, *args)


class MockHeaders(dict):
    def getheaders(self, name):
        name = name.lower()
        return [v for k, v in iteritems(self) if name == k.lower()]

    def __delitem__(self, k):
        kmap = {q.lower(): q for q in self}
        k = kmap.get(k.lower())
        if k is not None:
            dict.__delitem__(self, k)


class MockResponse:
    closeable_response = None

    def __init__(self, url="http://example.com/", data=None, info=None):
        self.url = self._url = url
        if isinstance(data, type(u'')):
            data = data.encode('utf-8')
        self.fp = BytesIO(data)
        if info is None:
            info = {}
        self._info = self._headers = MockHeaders(info)
        self.close_called = False

    def _set_fp(self, fp):
        self.fp = fp

    def info(self):
        return self._info

    def geturl(self):
        return self.url

    def read(self, size=-1):
        return self.fp.read(size)

    def seek(self, whence):
        assert whence == 0
        self.fp.seek(0)

    def close(self):
        self.close_called = True

    def get_data(self):
        pass


def make_mock_handler(response_class=MockResponse):
    class MockHandler:
        processor_order = 500
        handler_order = -1

        def __init__(self, methods):
            self._define_methods(methods)

        def _define_methods(self, methods):
            for name, action in methods:
                if name.endswith("_open"):
                    meth = MockMethod(name, action, self.handle)
                else:
                    meth = MockMethod(name, action, self.process)
                setattr(self.__class__, name, meth)

        def handle(self, fn_name, response, *args, **kwds):
            self.parent.calls.append((self, fn_name, args, kwds))
            if response:
                if isinstance(response, mechanize.HTTPError):
                    raise response
                r = response
                r.seek(0)
            else:
                r = response_class()
            req = args[0]
            r.url = req.get_full_url()
            return r

        def process(self, fn_name, action, *args, **kwds):
            self.parent.calls.append((self, fn_name, args, kwds))
            if fn_name.endswith("_request"):
                return args[0]
            else:
                return args[1]

        def close(self):
            pass

        def add_parent(self, parent):
            self.parent = parent
            self.parent.calls = []

        def __lt__(self, other):
            if not hasattr(other, "handler_order"):
                # Try to preserve the old behavior of having custom classes
                # inserted after default ones (works only for custom user
                # classes which are not aware of handler_order).
                return True
            return self.handler_order < other.handler_order

    return MockHandler


class TestBrowser(mechanize.Browser):
    default_features = []
    default_others = []
    default_schemes = []


class TestBrowser2(mechanize.Browser):
    # XXX better name!
    # As TestBrowser, this is neutered so doesn't know about protocol handling,
    # but still knows what to do with unknown schemes, etc., because
    # UserAgent's default_others list is left intact, including classes like
    # UnknownHandler
    default_features = []
    default_schemes = []


class BrowserTests(TestCase):
    def test_robots_txt_preserves_page_and_history(self):
        requests = []

        class Handler(mechanize.BaseHandler):
            def http_open(self, request):
                url = request.get_full_url()
                requests.append(url)
                if url.endswith("/robots.txt"):
                    body = (
                        "User-agent: *\nDisallow: /private\nCrawl-delay: 5\n"
                        "Sitemap: http://example.com:8080/sitemap.xml\n"
                    )
                else:
                    body = "page"
                return mechanize.make_response(body, [], url)

        browser = TestBrowser()
        self.addCleanup(browser.close)
        browser.add_handler(Handler())
        first = "http://example.com:8080/first"
        current = "http://example.com:8080/current"
        browser.open(first)
        browser.open(current)
        request = browser.request

        rules = browser.robots_txt(current + "?q=1#section")

        self.assertEqual(requests, [first, current, "http://example.com:8080/robots.txt"])
        self.assertFalse(rules.can_fetch("MyCrawler", "http://example.com:8080/private"))
        self.assertTrue(rules.can_fetch("MyCrawler", current))
        self.assertEqual(rules.crawl_delay("MyCrawler"), 5)
        self.assertEqual(rules.site_maps(), ["http://example.com:8080/sitemap.xml"])
        self.assertIs(browser.request, request)
        self.assertEqual(browser.geturl(), current)
        self.assertEqual(browser.response().read(), b"page")
        self.assertEqual(browser.back().geturl(), first)

    def test_robots_txt_http_error_rules(self):
        url = "http://example.com/resource"
        for status, allowed in ((401, False), (403, False), (404, True)):
            with self.subTest(status=status):
                class Handler(mechanize.BaseHandler):
                    def http_open(self, request):
                        raise mechanize.HTTPError(
                            request.get_full_url(), status, "", {}, BytesIO())

                browser = TestBrowser()
                self.addCleanup(browser.close)
                browser.add_handler(Handler())
                self.assertEqual(browser.robots_txt(url).can_fetch("*", url), allowed)
                with self.assertRaises(mechanize.BrowserStateError):
                    browser.geturl()

    def _robots_browser(self, respond):
        requests = []

        class Handler(mechanize.BaseHandler):
            def http_open(self, request):
                requests.append(request)
                return respond(request)

        browser = TestBrowser()
        self.addCleanup(browser.close)
        browser.add_handler(Handler())
        return browser, requests

    def test_robots_txt_empty_allows_all(self):
        url = "http://example.com/resource"
        for status in (200, 204):
            with self.subTest(status=status):
                browser, _ = self._robots_browser(
                    lambda request: mechanize.make_response(
                        "", [], request.get_full_url(), status, "OK"))
                self.assertTrue(browser.robots_txt(url).can_fetch("*", url))

    def test_robots_txt_raises_connection_errors(self):
        def respond(request):
            raise mechanize.URLError("connection refused")

        browser, _ = self._robots_browser(respond)
        with self.assertRaises(mechanize.URLError):
            browser.robots_txt("http://example.com/")
        # The automatic robots handling still ignores such errors
        parser = mechanize._http.MechanizeRobotFileParser(
            "http://example.com/robots.txt", opener=browser)
        parser.read()
        self.assertEqual(parser.mtime(), 0)

    def test_robots_txt_url_normalization(self):
        browser, requests = self._robots_browser(
            lambda request: mechanize.make_response(
                "", [], request.get_full_url()))
        browser.robots_txt("HTTP://user:pass@example.com:8080/a?b#c",
                           timeout=7)
        self.assertEqual([r.get_full_url() for r in requests],
                         ["http://example.com:8080/robots.txt"])
        self.assertEqual(requests[0].timeout, 7)

    def test_robots_txt_follows_redirects(self):
        def respond(request):
            url = request.get_full_url()
            if url == "http://example.com/robots.txt":
                return mechanize.make_response(
                    "", [("Location", "http://other.example.com/robots.txt")],
                    url, 301, "Moved Permanently")
            return mechanize.make_response(
                "User-agent: *\nDisallow: /\n", [], url)

        browser, requests = self._robots_browser(respond)
        browser.add_handler(mechanize.HTTPErrorProcessor())
        browser.set_handle_redirect(True)
        rules = browser.robots_txt("http://example.com/")
        self.assertEqual([r.get_full_url() for r in requests], [
            "http://example.com/robots.txt",
            "http://other.example.com/robots.txt"])
        self.assertFalse(rules.can_fetch("*", "http://example.com/page"))

    def test_robots_txt_size_limit(self):
        limit = mechanize._http.MechanizeRobotFileParser.max_size
        body = "User-agent: *\nDisallow: /a\n"
        body += "#" * (limit - len(body)) + "\nDisallow: /b\n"
        browser, _ = self._robots_browser(
            lambda request: mechanize.make_response(
                body, [], request.get_full_url()))
        rules = browser.robots_txt("http://example.com/")
        self.assertFalse(rules.can_fetch("*", "http://example.com/a"))
        self.assertTrue(rules.can_fetch("*", "http://example.com/b"))

    def test_robots_txt_requires_absolute_http_url(self):
        browser = TestBrowser()
        self.addCleanup(browser.close)
        for url in ("/page", "ftp://example.com/page", "https:///page"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                browser.robots_txt(url)

    def test_referer(self):
        b = TestBrowser()
        url = "http://www.example.com/"
        r = MockResponse(url, """<html>
<head><title>Title</title></head>
<body>
<form name="form1">
 <input type="hidden" name="foo" value="bar"></input>
 <input type="submit"></input>
 </form>
<a href="http://example.com/foo/bar.html" name="apples"></a>
<a href="https://example.com/spam/eggs.html" name="secure"></a>
<a href="blah://example.com/" name="pears"></a>
</body>
</html>
""", {"content-type": "text/html"})
        b.add_handler(make_mock_handler()([("http_open", r)]))

        # Referer not added by .open()...
        req = mechanize.Request(url)
        b.open(req)
        self.assertTrue(req.get_header("Referer") is None)
        # ...even if we're visiting a document
        b.open(req)
        self.assertTrue(req.get_header("Referer") is None)
        # Referer added by .click_link() and .click()
        b.select_form("form1")
        req2 = b.click()
        self.assertEqual(req2.get_header("Referer"), url)
        b.open(req2)
        req3 = b.click_link(name="apples")
        # only the origin, as this is a link to another host
        self.assertEqual(req3.get_header("Referer"), url)
        # Referer not added when going from https to http URL
        b.add_handler(make_mock_handler()([("https_open", r)]))
        b.open(req3)
        req4 = b.click_link(name="secure")
        self.assertEqual(req4.get_header("Referer"), "http://example.com/")
        b.open(req4)
        req5 = b.click_link(name="apples")
        self.assertTrue(not req5.has_header("Referer"))
        # Referer not added for non-http, non-https requests
        b.add_handler(make_mock_handler()([("blah_open", r)]))
        req6 = b.click_link(name="pears")
        self.assertTrue(not req6.has_header("Referer"))
        # Referer not added when going from non-http, non-https URL
        b.open(req6)
        req7 = b.click_link(name="apples")
        self.assertTrue(not req7.has_header("Referer"))


    def test_referer_after_redirect(self):
        # the Referer is the URL of the page that the link or form is on, not
        # the URL that redirected to it
        html = """<html><body>
<form action="/login" method="post"><input name="user"></form>
<a href="http://www.example.com/a">plain</a>
<a href="https://www.example.com/a">secure</a>
</body></html>"""

        class RedirectHandler(mechanize.BaseHandler):
            handler_order = 100  # before the ones that use the network

            def http_open(self, request):
                url = request.get_full_url()
                if url in redirects:
                    return mechanize.make_response(
                        "", [("Location", redirects[url])], url, 302, "Found")
                return mechanize.make_response(
                    html, [("Content-Type", "text/html")], url, 200, "OK")

            https_open = http_open

        start = "http://www.example.com/start"
        redirects = {}
        b = mechanize.Browser()
        self.addCleanup(b.close)
        b.set_handle_robots(False)
        b.add_handler(RedirectHandler())

        def referers(page):
            redirects[start] = page
            b.open(start)
            self.assertEqual(b.geturl(), page)
            b.select_form(nr=0)
            return [
                request.get_header("Referer") for request in (
                    b.click(), b.click_link(text="plain"),
                    b.click_link(text="secure"))]

        # only the origin is sent to other origins
        page = "http://www.example.com/page?x=1"
        self.assertEqual(referers(page), [
            page, page, "http://www.example.com/"])
        self.assertEqual(referers(page + "#top")[0], page)
        page = "http://login.example.org/page?token=secret"
        self.assertEqual(referers(page)[1], "http://login.example.org/")
        # not sent from an https page to an http URL, even if the page was
        # reached from an http one
        page = "https://www.example.com/page"
        self.assertEqual(referers(page)[1:], [
            None, page])
        # usernames and passwords are never sent
        self.assertEqual(
            referers("http://user:pw@WWW.example.com:80/page")[1],
            "http://www.example.com/page")

        # after back(), and for pages set with set_response() and set_html()
        referers("http://www.example.com/first")
        b.open("http://www.example.com/other")
        b.back()
        self.assertEqual(
            b.click_link(text="plain").get_header("Referer"),
            "http://www.example.com/first")
        url = "http://www.example.com/set"
        for set_page in (
                lambda: b.set_html(html, url),
                lambda: b.set_response(mechanize.make_response(
                    html, [("Content-Type", "text/html")], url))):
            set_page()
            self.assertEqual(
                b.click_link(text="plain").get_header("Referer"), url)

    def test_referer_of_redirected_requests(self):
        class RedirectHandler(mechanize.BaseHandler):
            handler_order = 100  # before the ones that use the network

            def http_open(self, request):
                url = request.get_full_url()
                sent.append(request.get_header("Referer"))
                if url in redirects:
                    name, value, code = redirects[url]
                    return mechanize.make_response(
                        "", [(name, value)], url, code, "Redirect")
                return mechanize.make_response(
                    '<a href="%s">go</a>' % start,
                    [("Content-Type", "text/html")], url, 200, "OK")

            https_open = http_open

        def to(url):
            return "Location", url, 302

        page = "http://a.test/dir/page?q=1"
        origin = "http://a.test/"
        start = "http://a.test/start"
        sent, redirects = [], {}
        b = mechanize.Browser()
        self.addCleanup(b.close)
        b.set_handle_robots(False)
        b.add_handler(RedirectHandler())

        def follow(*chain):
            redirects.clear()
            b.open(page)
            url = start
            for name, value, code in chain:
                redirects[url] = name, value, code
                url = value.partition("url=")[2] or value
            del sent[:]
            b.follow_link(text="go")
            return sent

        # the page stays the referrer, and once only its origin has been sent
        # that is all that later redirects get
        self.assertEqual(
            follow(to("http://a.test/2"), to("http://b.test/3"),
                   to("http://a.test/4")),
            [page, page, origin, origin])
        # an https referrer is not sent to an http URL, nor restored later
        page = "https://a.test/page"
        self.assertEqual(
            follow(to("http://a.test/2"), to("https://a.test/3")),
            [None, None, None])
        start = "https://a.test/start"
        self.assertEqual(
            follow(to("https://a.test/2"), to("http://a.test/3")),
            [page, page, None])
        page, start = "http://a.test/dir/page?q=1", "http://a.test/start"
        # a Refresh header is followed from the page that has it
        self.assertEqual(
            follow(("Refresh", "0; url=http://a.test/2", 200)),
            [page, start])

        # nothing to keep after .open() with no Referer
        redirects.clear()
        redirects[page] = to(start)
        del sent[:]
        b.open(page)
        self.assertEqual(sent, [None, None])
        # a Referer set by the caller is kept, and cut down
        for headers in ("headers", "unredirected"):
            request = mechanize.Request(page)
            if headers == "headers":
                request.add_header("Referer", "http://c.test/x")
            else:
                request.add_unredirected_header("Referer", "http://c.test/x")
            redirects[page] = to("http://b.test/")
            del sent[:]
            b.open(request)
            self.assertEqual(sent, ["http://c.test/x", "http://c.test/"])
        # opening the same request again does not change its Referer
        del sent[:]
        b.reload()
        self.assertEqual(sent, ["http://c.test/x", "http://c.test/"])

    def test_set_cookie_uses_url_of_page(self):
        class RedirectHandler(mechanize.BaseHandler):
            handler_order = 100  # before the ones that use the network

            def http_open(self, request):
                url = request.get_full_url()
                if url == "http://www.example.com/":
                    return mechanize.make_response(
                        "", [("Location", "http://other.test/")], url, 302,
                        "Found")
                return mechanize.make_response(
                    "", [("Content-Type", "text/html")], url, 200, "OK")

        b = mechanize.Browser()
        self.addCleanup(b.close)
        b.set_handle_robots(False)
        b.add_handler(RedirectHandler())
        b.open("http://www.example.com/")
        b.set_cookie("a=1")
        self.assertEqual(
            [(c.name, c.domain) for c in b.cookiejar], [("a", "other.test")])
        # also for a page that was not opened
        b = mechanize.Browser()
        self.addCleanup(b.close)
        b.set_html("", "http://set.test/")
        b.set_cookie("b=2")
        self.assertEqual(
            [(c.name, c.domain) for c in b.cookiejar], [("b", "set.test")])

    def test_set_cookie_deletes_cookie(self):
        b = mechanize.Browser()
        self.addCleanup(b.close)
        b.set_html("", "http://set.test/")
        b.set_cookie("a=1")
        b.set_cookie("b=2")
        b.set_cookie("a=; max-age=0")
        self.assertEqual([c.name for c in b.cookiejar], ["b"])
        # and it can be set again
        b.set_cookie("a=3")
        self.assertEqual(
            sorted((c.name, c.value) for c in b.cookiejar),
            [("a", "3"), ("b", "2")])

    def test_set_html_keeps_url_of_current_page(self):
        html = '<a href="next">next</a>'
        b = TestBrowser()
        self.addCleanup(b.close)
        b.set_cookiejar(mechanize.CookieJar())
        b.set_html(html)
        self.assertEqual(b.geturl(), "http://example.com/")

        url = "https://www.test.org/dir/page"
        b.add_handler(make_mock_handler()([(
            "https_open",
            mechanize.make_response(
                "", [("Content-Type", "text/html")], url))]))
        b.open(url)
        b.set_html(html)
        self.assertEqual(b.geturl(), url)
        request = b.click_link(text="next")
        self.assertEqual(request.get_full_url(),
                         "https://www.test.org/dir/next")
        self.assertEqual(request.get_header("Referer"), url)
        b.set_cookie("a=1")
        self.assertEqual([c.domain for c in b.cookiejar], ["www.test.org"])
        # a URL that is given wins
        b.set_html(html, "http://other.test/")
        self.assertEqual(b.geturl(), "http://other.test/")

    def test_form_encoding(self):
        # forms are sent in the encoding the page is read with: the one from
        # the HTTP header wins over the one that the page declares
        html = u"""<html><head>%s</head><body>
<form action="/s"><input name="q" value="\xe9"></form></body></html>"""
        latin1 = '<meta charset="iso-8859-1">'
        utf8 = '<meta charset="utf-8">'
        cyrillic = '<meta charset="windows-1251">'
        for header, meta, page_encoding, query in [
            ("; charset=utf-8", "", "utf-8", "q=%C3%A9"),
            ("; charset=utf-8", latin1, "utf-8", "q=%C3%A9"),
            ("; charset=utf-8", cyrillic, "utf-8", "q=%C3%A9"),
            ("; charset=iso-8859-1", utf8, "iso-8859-1", "q=%E9"),
            # without a usable HTTP header, what the page declares is used
            ("", latin1, "iso-8859-1", "q=%E9"),
            ("", utf8, "utf-8", "q=%C3%A9"),
            ("; charset=blah", utf8, "utf-8", "q=%C3%A9"),
        ]:
            b = mechanize.Browser()
            b.set_response(mechanize.make_response(
                (html % meta).encode(page_encoding),
                [("Content-Type", "text/html" + header)],
                "http://example.com/", 200, "OK"))
            b.select_form(nr=0)
            self.assertEqual(
                b.click().get_full_url(), "http://example.com/s?" + query)

    def test_declared_encoding(self):
        # forms are sent in the encoding that the page declares, however the
        # declaration is written
        pragma = '<meta http-equiv=Content-Type content=%s>'
        declared = '<meta charset="iso-8859-2">'
        for meta in [
            declared,
            "<meta charset=iso-8859-2>",
            "<META CHARSET = ISO-8859-2 />",
            '<meta charset=" iso-8859-2 ">',
            '<meta name="x" charset="iso-8859-2">',
            pragma % '"text/html; charset=iso-8859-2"',
            pragma % "text/html;charset=iso-8859-2",
            pragma % '"text/html; charset = \'iso-8859-2\'"',
            '<?xml version="1.0" encoding="iso-8859-2"?>',
            # these don't declare the encoding of the page
            '<!-- <meta charset="utf-8"> -->' + declared,
            '<script>"<meta charset=utf-8>"</script>' + declared,
            '<meta name="description" content="charset=koi8-r">' + declared,
            '<meta charset="">' + declared,
            '<meta charset="blah">' + declared,
            # the first one is used
            declared + '<meta charset="utf-8">',
            declared + pragma % '"text/html; charset=utf-8"',
            '<meta charset=x-cp1250>' + pragma % '"text/html; charset=utf-8"',
            '<script>"<meta charset=utf-8>"</script>' +
            pragma % '"text/html; charset=iso-8859-2"',
            '<?xml version="1.0" encoding="utf-8"?>' + declared,
        ]:
            # open() also turns http-equiv into headers
            for equiv in (False, True):
                response = mechanize.make_response(
                    (meta + '<form action="/s"><input name="q"></form>'
                     ).encode("ascii"),
                    [("Content-Type", "text/html")],
                    "http://example.com/", 200, "OK")
                if equiv:
                    response = mechanize.HTTPEquivProcessor().http_response(
                        None, response)
                b = mechanize.Browser()
                b.set_response(response)
                b.select_form(nr=0)
                b["q"] = u"\u0159"
                self.assertEqual(
                    b.click().get_full_url(), "http://example.com/s?q=%F8",
                    (meta, equiv))

    def test_declared_utf_16(self):
        # as in browsers, a page whose <meta> can be read is not UTF-16
        html = u"""<html><head>%s<title>\xe9</title></head><body>
<form action="/s"><input name="q" value="\xe9"></form></body></html>"""
        for name in ("utf-16", "utf-16le", "utf-16be", "unicode", "ucs-2",
                     "csunicode", "unicodefffe"):
            for meta in (
                    '<meta charset="%s">' % name,
                    '<meta http-equiv="content-type" '
                    'content="text/html; charset=%s">' % name):
                response = mechanize.make_response(
                    (html % meta).encode("utf-8"),
                    [("Content-Type", "text/html")],
                    "http://example.com/", 200, "OK")
                b = mechanize.Browser()
                b.set_response(mechanize.HTTPEquivProcessor().http_response(
                    None, response))
                self.assertEqual(b.title(), u"\xe9", meta)
                b.select_form(nr=0)
                self.assertEqual(
                    b.click().get_full_url(),
                    "http://example.com/s?q=%C3%A9", meta)

    def test_equiv_negative_character_reference(self):
        # A malformed numeric character reference in a meta value must
        # not crash the http-equiv parser.
        for ref in ("&#-1;", "&#x-1;"):
            response = mechanize.make_response(
                ('<meta http-equiv="refresh" content="0; url=/x?a=%s">'
                 % ref).encode("ascii"),
                [("Content-Type", "text/html")],
                "http://example.com/", 200, "OK")
            response = mechanize.HTTPEquivProcessor().http_response(
                None, response)
            self.assertEqual(
                response.info().get("Refresh"), "0; url=/x?a=" + ref)

    def test_equiv_surrogate_character_reference(self):
        # surrogates cannot be encoded, which used to lose the whole header
        for ref in ("&#xD800;", "&#57343;"):
            response = mechanize.make_response(
                ('<meta http-equiv="refresh" content="0; url=/x?a=%s">'
                 % ref).encode("ascii"),
                [("Content-Type", "text/html")],
                "http://example.com/", 200, "OK")
            response = mechanize.HTTPEquivProcessor().http_response(
                None, response)
            self.assertEqual(
                response.info().get("Refresh"), "0; url=/x?a=?", ref)

    def test_template_contents_are_not_links_or_title(self):
        b = mechanize.Browser()
        b.set_html(
            '<template><title>no</title><a href="/no">no</a></template>'
            '<title>yes</title>'
            '<a href="/yes">y<template>no</template>es</a>')
        self.assertEqual(b.title(), 'yes')
        self.assertEqual([(x.url, x.text) for x in b.links()],
                         [('/yes', 'yes')])

    def test_late_declared_encoding(self):
        # forms are sent in the encoding that the page was read with, even if
        # the parser did not see the declaration
        b = mechanize.Browser()
        b.set_response(mechanize.make_response(
            b'<p>' + b'x' * 60000 + b'</p><meta charset=iso-8859-2>'
            b'<form action="/s"><input name="q" value="\xc5\x99"></form>',
            [("Content-Type", "text/html")],
            "http://example.com/", 200, "OK"))
        b.select_form(nr=0)
        self.assertEqual(
            b.click().get_full_url(), "http://example.com/s?q=%C5%99")

    def test_unusable_encoding(self):
        # charsets that are unknown or cannot encode text are ignored
        html = u"""<html><head>%s</head><body>
<form action="/s"><input name="q" value="\xe9"></form></body></html>"""
        utf8 = '<meta charset="utf-8">'
        for charset in ("blah", "base64", "rot13", "hex", "undefined"):
            declared = '<meta charset="%s">' % charset
            for header, meta in [
                ("; charset=" + charset, utf8),
                ("; charset=" + charset, ""),
                ("", declared),
            ]:
                b = mechanize.Browser()
                b.set_response(mechanize.make_response(
                    (html % meta).encode("utf-8"),
                    [("Content-Type", "text/html" + header)],
                    "http://example.com/", 200, "OK"))
                b.select_form(nr=0)
                self.assertEqual(b.encoding(), "utf-8")
                self.assertEqual(
                    b.click().get_full_url(),
                    "http://example.com/s?q=%C3%A9")

    def test_byte_order_mark(self):
        html = u"""\ufeff<html><body>
<form action="/s"><input name="q" value="\xe9"></form></body></html>"""
        for page_encoding in ("utf-8", "utf-16-le", "utf-16-be"):
            b = mechanize.Browser()
            b.set_response(mechanize.make_response(
                html.encode(page_encoding),
                [("Content-Type", "text/html; charset=iso-8859-1")],
                "http://example.com/", 200, "OK"))
            b.select_form(nr=0)
            self.assertEqual(b.form["q"], u"\xe9")
            # forms are never sent as UTF-16
            self.assertEqual(
                b.click().get_full_url(), "http://example.com/s?q=%C3%A9")

    def test_form_value_encoding(self):
        html = b'''<html><body>
<form action="/s"><input name="q"></form></body></html>'''
        for charset, value, query in [
            # latin-1 and ASCII mean windows-1252, as in browsers
            ("iso-8859-1", u"\u20ac\u2019", "q=%80%92"),
            ("us-ascii", u"\xe9", "q=%E9"),
            ("iso-8859-1", u"\x81\x9d", "q=%81%9D"),
            # browsers use larger versions of these encodings than Python
            ("shift_jis", u"\u2460\uff5e\u3231", "q=%87%40%81%60%87%8A"),
            ("shift_jis", u"\xa5\u203e", "q=%5C~"),
            ("euc-kr", u"\uac02\ubdc1\ub620", "q=%81A%94%EE%8Cc"),
            ("big5", u"\xf8\u0401", "q=%C8%FB%C7%F9"),
            # but they don't send all characters of the larger one
            ("big5", u"\xc0", "q=%26%23192%3B"),
            ("iso-8859-9", u"\u20ac\u0152\u2019", "q=%80%8C%92"),
            ("iso-8859-11", u"\u20ac\u2013", "q=%80%96"),
            ("tis-620", u"\u20ac\u2013", "q=%80%96"),
            ("shift_jis", u"\ue000\uf8f0", "q=%26%2357344%3B%26%2363728%3B"),
            ("iso-8859-9", u"\x81\x9e", "q=%81%9E"),
            ("iso-8859-11", u"\x81\x9f", "q=%81%9F"),
            ("tis-620", u"\x81", "q=%81"),
            ("windows-1254", u"\x81", "q=%81"),
            ("windows-874", u"\x81", "q=%81"),
            ("big5", u"\u256d\u256e\u256f\u2570", "q=%A2~%A2%A1%A2%A3%A2%A2"),
            ("big5", u"\u5ef4\u65e0\u7676\u96b6", "q=%C6%CF%C6%D3%C6%D5%C6%D7"),
            ("big5", u"\u5605\u5ed0\u60a4\u732a", "q=%FBH%FB%F9%FCl%FER"),
            ("shift_jis", u"\u2170\u4e28", "q=%FA%40%FAh"),
            # characters that cannot be encoded become character references
            ("iso-8859-1", u"a\u65e5", "q=a%26%2326085%3B"),
            ("windows-1251", u"\xe9", "q=%26%23233%3B"),
        ]:
            b = mechanize.Browser()
            b.set_response(mechanize.make_response(
                html, [("Content-Type", "text/html; charset=" + charset)],
                "http://example.com/", 200, "OK"))
            b.select_form(nr=0)
            b["q"] = value
            self.assertEqual(
                b.click().get_full_url(), "http://example.com/s?" + query)

    def test_encoding_names_that_only_browsers_know(self):
        html = b"""<html><head>%s<title>%s</title></head><body>
<form action="/s"><input name="q"></form></body></html>"""
        for name, encoding, text in [
            ("x-sjis", "shift_jis", u"\u65e5\u672c"),
            ("X-EUC-JP", "euc_jp", u"\u65e5\u672c"),
            ("x-gbk", "gbk", u"\u4e2d\u6587"),
            ("windows-949", "euc_kr", u"\ud55c\uad6d"),
            ("x-cp1251", "cp1251", u"\u0434\u0430"),
            ("iso88592", "iso8859-2", u"\u0159\u010d"),
            ("windows-874", "cp874", u"\u0e44\u0e17\u0e22"),
            ("x-mac-cyrillic", "mac-cyrillic", u"\u0434\u0430"),
            ("unicode-1-1-utf-8", "utf-8", u"\u65e5"),
        ]:
            title = text.encode(encoding)
            charset = name.encode("ascii")
            for content_type, meta in [
                ("text/html; charset=" + name, b""),
                ("text/html", b'<meta charset="%s">' % charset),
                ("text/html", b'<meta http-equiv="content-type" '
                              b'content="text/html; charset=%s">' % charset),
            ]:
                response = mechanize.make_response(
                    html % (meta, title), [("Content-Type", content_type)],
                    "http://example.com/", 200, "OK")
                b = mechanize.Browser()
                b.set_response(mechanize.HTTPEquivProcessor().http_response(
                    mechanize.Request("http://example.com/"), response))
                self.assertEqual(b.title(), text)
                b.select_form(nr=0)
                b["q"] = text
                self.assertEqual(
                    b.click().get_full_url(),
                    "http://example.com/s?q=" + quote(title))

            # the title isn't checked, html5lib ignores XML declarations
            b = mechanize.Browser()
            b.set_response(mechanize.make_response(
                b'<?xml version="1.0" encoding="%s"?>' % charset +
                html % (b"", title), [("Content-Type", "text/html")],
                "http://example.com/", 200, "OK"))
            b.select_form(nr=0)
            b["q"] = text
            self.assertEqual(
                b.click().get_full_url(),
                "http://example.com/s?q=" + quote(title))

    def test_accept_charset(self):
        html = b'''<html><body>
<form action="/s" accept-charset="%s"><input name="q"></form></body></html>'''
        for accept_charset, query in [
            (b"utf-8", "q=%C5%99"),
            (b" UTF-8 ", "q=%C5%99"),
            (b"windows-1251", "q=%26%23345%3B"),
            # the first one that is known is used
            (b"utf-8 windows-1251", "q=%C5%99"),
            (b"windows-1251, utf-8", "q=%26%23345%3B"),
            (b"blah utf-8", "q=%C5%99"),
            (b"base64 utf-8", "q=%C5%99"),
            # forms are never sent as UTF-16
            (b"utf-16", "q=%C5%99"),
            # only the names that browsers know are used
            (b"idna", "q=%F8"),
            (b"punycode", "q=%F8"),
            (b"utf-8-sig", "q=%F8"),
            (b"utf-32", "q=%F8"),
            (b"cp037", "q=%F8"),
            (b"utf-7", "q=%F8"),
            (b"unicode_escape", "q=%F8"),
            (b"UTF_8", "q=%F8"),
            (b"utf-8;", "q=%F8"),
            (b"utf-8&nbsp;x", "q=%F8"),
            (b"x-user-defined", "q=%F8"),
            (b"utf_8_sig utf-8", "q=%C5%99"),
            (b"\tutf-8\n", "q=%C5%99"),
            # these mean the same as in browsers, not as in Python
            (b"x-cp1251", "q=%26%23345%3B"),
            (b"iso-8859-9", "q=%26%23345%3B"),
            # browsers send UTF-8 for the encodings that they refuse to read
            (b"hz-gb-2312", "q=%C5%99"),
            (b"ISO-2022-KR", "q=%C5%99"),
            (b"iso-2022-cn", "q=%C5%99"),
            (b"replacement", "q=%C5%99"),
            # without a known one, the encoding of the page is used
            (b"", "q=%F8"),
            (b" ", "q=%F8"),
            (b"blah", "q=%F8"),
            (b"unknown", "q=%F8"),
        ]:
            b = mechanize.Browser()
            b.set_response(mechanize.make_response(
                html % accept_charset,
                [("Content-Type", "text/html; charset=iso-8859-2")],
                "http://example.com/", 200, "OK"))
            b.select_form(nr=0)
            b["q"] = u"\u0159"
            self.assertEqual(
                b.click().get_full_url(), "http://example.com/s?" + query,
                accept_charset)

    def test_euro_sign_in_chinese_encodings(self):
        html = b'''<meta charset="%s">
<form action="/s" accept-charset="%s"><input name="q"></form>'''
        for page, accept_charset, query in [
            (b"utf-8", b"gbk", "q=a%80b%80"),
            (b"utf-8", b"gb2312", "q=a%80b%80"),
            (b"utf-8", b"big5", "q=a%A3%E1b%A3%E1"),
            (b"utf-8", b"big5-hkscs", "q=a%A3%E1b%A3%E1"),
            (b"gbk", b"", "q=a%80b%80"),
            (b"gb2312", b"", "q=a%80b%80"),
            (b"big5", b"", "q=a%A3%E1b%A3%E1"),
            # the standard encoder of gb18030 has its own bytes for it
            (b"utf-8", b"gb18030", "q=a%A2%E3b%A2%E3"),
        ]:
            b = mechanize.Browser()
            b.set_response(mechanize.make_response(
                html % (page, accept_charset),
                [("Content-Type", "text/html")],
                "http://example.com/", 200, "OK"))
            b.select_form(nr=0)
            b["q"] = u"a\u20acb\u20ac"
            self.assertEqual(
                b.click().get_full_url(), "http://example.com/s?" + query,
                (page, accept_charset))

    def test_multipart_name_encoding(self):
        html = b'''<html><body>
<form action="/s" method="post" enctype="multipart/form-data">
<input name="n\xe9" value="v\xe9"></form></body></html>'''
        b = mechanize.Browser()
        b.set_response(mechanize.make_response(
            html, [("Content-Type", "text/html; charset=iso-8859-1")],
            "http://example.com/", 200, "OK"))
        b.select_form(nr=0)
        self.assertIn(b'name="n\xe9"\r\n\r\nv\xe9\r\n', b.click().data)

    def test_encoding(self):
        import mechanize
        # always take first encoding, since that's the one from the real HTTP
        # headers, rather than from HTTP-EQUIV
        b = mechanize.Browser()
        for s, ct in [
            ("", mechanize._html.DEFAULT_ENCODING),
            ("Foo: Bar\r\n\r\n", mechanize._html.DEFAULT_ENCODING),
            ("Content-Type: text/html; charset=UTF-8\r\n\r\n", "UTF-8"),
            ("Content-Type: text/html; charset=UTF-8\r\n"
             "Content-Type: text/html; charset=KOI8-R\r\n\r\n", "UTF-8"),
        ]:
            if not isinstance(s, bytes):
                s = s.encode('ascii')
            msg = create_response_info(BytesIO(s))
            r = addinfourl(BytesIO(b""), msg, "http://www.example.com/")
            b.set_response(r)
            self.assertEqual(b.encoding(), ct)

    def test_history(self):
        import mechanize
        from mechanize import _response

        def same_response(ra, rb):
            return ra.wrapped is rb.wrapped

        class Handler(mechanize.BaseHandler):
            def http_open(self, request):
                r = _response.test_response(url=request.get_full_url())
                # these tests aren't interested in auto-.reload() behaviour of
                # .back(), so read the response to prevent that happening
                r.get_data()
                return r

        b = TestBrowser2()
        b.add_handler(Handler())
        self.assertRaises(mechanize.BrowserStateError, b.back)
        r1 = b.open("http://example.com/")
        self.assertRaises(mechanize.BrowserStateError, b.back)
        b.open("http://example.com/foo")
        self.assertTrue(same_response(b.back(), r1))
        r3 = b.open("http://example.com/bar")
        b.open("http://example.com/spam")
        self.assertTrue(same_response(b.back(), r3))
        self.assertTrue(same_response(b.back(), r1))
        self.assertEqual(b.geturl(), "http://example.com/")
        self.assertRaises(mechanize.BrowserStateError, b.back)
        # reloading does a real HTTP fetch rather than using history cache
        r5 = b.reload()
        self.assertTrue(not same_response(r5, r1))
        # .geturl() gets fed through to b.response
        self.assertEqual(b.geturl(), "http://example.com/")
        # can go back n times
        b.open("spam")
        self.assertEqual(b.geturl(), "http://example.com/spam")
        r7 = b.open("/spam")
        self.assertTrue(same_response(b.response(), r7))
        self.assertEqual(b.geturl(), "http://example.com/spam")
        self.assertTrue(same_response(b.back(2), r5))
        self.assertEqual(b.geturl(), "http://example.com/")
        self.assertRaises(mechanize.BrowserStateError, b.back, 2)
        r8 = b.open("/spam")

        # even if we get an HTTPError, history, .response() and .request should
        # still get updated
        class Handler2(mechanize.BaseHandler):
            def https_open(self, request):
                r = mechanize.HTTPError("https://example.com/bad", 503, "Oops",
                                        MockHeaders(), BytesIO())
                return r

        b.add_handler(Handler2())
        self.assertRaises(mechanize.HTTPError, b.open,
                          "https://example.com/badreq")
        self.assertEqual(b.response().geturl(), "https://example.com/bad")
        self.assertEqual(b.request.get_full_url(),
                         "https://example.com/badreq")
        self.assertTrue(same_response(b.back(), r8))

        # .close() should make use of Browser methods and attributes complain
        # noisily, since they should not be called after .close()
        b.form = "blah"
        b.close()
        for attr in ("form open error retrieve add_handler "
                     "request response set_response geturl reload back "
                     "clear_history set_cookie links forms viewing_html "
                     "encoding title select_form click submit click_link "
                     "follow_link find_link".split()):
            self.assertTrue(getattr(b, attr) is None)

    def test_reload_read_incomplete(self):
        import mechanize
        from mechanize._response import test_response

        class Browser(TestBrowser):
            def __init__(self):
                TestBrowser.__init__(self)
                self.reloaded = False

            def reload(self):
                self.reloaded = True
                TestBrowser.reload(self)

        br = Browser()
        data = "<html><head><title></title></head><body>%s</body></html>"
        data = data % ("The quick brown fox jumps over the lazy dog." * 100)

        class Handler(mechanize.BaseHandler):
            def http_open(self, requst):
                return test_response(data, [("content-type", "text/html")])

        br.add_handler(Handler())

        # .reload() on .back() if the whole response hasn't already been read
        # (.read_incomplete is True)
        r = br.open("http://example.com")
        r.read(10)
        br.open('http://www.example.com/blah')
        self.assertFalse(br.reloaded)
        br.back()
        self.assertTrue(br.reloaded)

        # don't reload if already read
        br.reloaded = False
        br.response().read()
        br.open('http://www.example.com/blah')
        br.back()
        self.assertFalse(br.reloaded)

    def test_viewing_html(self):
        # XXX not testing multiple Content-Type headers
        url = "http://example.com/"

        for allow_xhtml in False, True:
            for ct, expect in [
                (None, False),
                ("text/plain", False),
                ("text/html", True),

                    # don't try to handle XML until we can do it right!
                ("text/xhtml", allow_xhtml),
                ("text/xml", allow_xhtml),
                ("application/xml", allow_xhtml),
                ("application/xhtml+xml", allow_xhtml),
                ("text/html; charset=blah", True),
                (" text/html ; charset=ook ", True),
            ]:
                b = TestBrowser(allow_xhtml=allow_xhtml)
                hdrs = {}
                if ct is not None:
                    hdrs["Content-Type"] = ct
                b.add_handler(make_mock_handler()([("http_open", MockResponse(
                    url, "", hdrs))]))
                b.open(url)
                self.assertEqual(b.viewing_html(), expect)

        for allow_xhtml in False, True:
            for ext, expect in [
                (".htm", True),
                (".html", True),

                    # don't try to handle XML until we can do it right!
                (".xhtml", allow_xhtml),
                (".html?foo=bar&a=b;whelk#kool", True),
                (".txt", False),
                (".xml", False),
                ("", False),
            ]:
                b = TestBrowser(allow_xhtml=allow_xhtml)
                url = "http://example.com/foo" + ext
                b.add_handler(make_mock_handler()([("http_open", MockResponse(
                    url, "", {}))]))
                b.open(url)
                self.assertEqual(b.viewing_html(), expect)

    def test_empty(self):
        import mechanize
        url = "http://example.com/"

        b = TestBrowser()

        self.assertTrue(b.response() is None)

        # To open a relative reference (often called a "relative URL"), you
        # have to have already opened a URL for it "to be relative to".
        self.assertRaises(mechanize.BrowserStateError, b.open, "relative_ref")

        # we can still clear the history even if we've not visited any URL
        b.clear_history()

        # most methods raise BrowserStateError...
        def test_state_error(method_names):
            for attr in method_names:
                method = getattr(b, attr)
                # print attr
                self.assertRaises(mechanize.BrowserStateError, method)
            self.assertRaises(
                mechanize.BrowserStateError, b.select_form, name="blah")
            self.assertRaises(
                mechanize.BrowserStateError, b.find_link, name="blah")

        # ...if not visiting a URL...
        test_state_error(("geturl reload back viewing_html encoding "
                          "click links forms title select_form".split()))
        self.assertRaises(mechanize.BrowserStateError, b.set_cookie, "foo=bar")
        self.assertRaises(mechanize.BrowserStateError, b.submit, nr=0)
        self.assertRaises(mechanize.BrowserStateError, b.click_link, nr=0)
        self.assertRaises(mechanize.BrowserStateError, b.follow_link, nr=0)
        self.assertRaises(mechanize.BrowserStateError, b.find_link, nr=0)
        # ...and lots do so if visiting a non-HTML URL
        b.add_handler(
            make_mock_handler()([("http_open", MockResponse(url, "", {}))]))
        r = b.open(url)
        self.assertTrue(not b.viewing_html())
        test_state_error("click links forms title select_form".split())
        self.assertRaises(mechanize.BrowserStateError, b.submit, nr=0)
        self.assertRaises(mechanize.BrowserStateError, b.click_link, nr=0)
        self.assertRaises(mechanize.BrowserStateError, b.follow_link, nr=0)
        self.assertRaises(mechanize.BrowserStateError, b.find_link, nr=0)

        b = TestBrowser()
        r = MockResponse(url, """<html>
<head><title>Title</title></head>
<body>
</body>
</html>
""", {"content-type": "text/html"})
        b.add_handler(make_mock_handler()([("http_open", r)]))
        r = b.open(url)
        self.assertEqual(b.title(), "Title")
        self.assertEqual(len(list(b.links())), 0)
        self.assertEqual(len(list(b.forms())), 0)
        self.assertRaises(ValueError, b.select_form)
        self.assertRaises(
            mechanize.FormNotFoundError, b.select_form, name="blah")
        self.assertRaises(
            mechanize.FormNotFoundError,
            b.select_form,
            predicate=lambda form: form is not b.global_form())
        self.assertRaises(
            mechanize.LinkNotFoundError, b.find_link, name="blah")
        self.assertRaises(
            mechanize.LinkNotFoundError, b.find_link, predicate=lambda x: True)

    def test_forms(self):
        import mechanize

        b = TestBrowser()
        b.set_html("""\
<html>
<head><title>Title</title></head>
<body>
<form name="form1">
 <input type="text"></input>
 <input type="checkbox" name="cheeses" value="cheddar"></input>
 <input type="checkbox" name="cheeses" value="edam"></input>
 <input type="submit" name="one"></input>
</form>
<a href="http://example.com/foo/bar.html" name="apples">
<form name="form2">
 <input type="submit" name="two">
</form>
</body>
</html>
""")

        forms = list(b.forms())
        self.assertEqual(len(forms), 2)
        for got, expect in zip([f.name for f in forms], ["form1", "form2"]):
            self.assertEqual(got, expect)

        self.assertRaises(mechanize.FormNotFoundError, b.select_form, "foo")

        # no form is set yet
        self.assertRaises(AttributeError, getattr, b, "possible_items")
        b.select_form("form1")
        # now unknown methods are fed through to selected mechanize.HTMLForm
        self.assertEqual([i.name for i in b.find_control("cheeses").items],
                         ["cheddar", "edam"])
        b["cheeses"] = ["cheddar", "edam"]
        self.assertEqual(b.click_pairs(), [("cheeses", "cheddar"),
                                           ("cheeses", "edam"),
                                           ("one", "Submit")])

        b.select_form(nr=1)
        self.assertEqual(b.name, "form2")
        self.assertEqual(b.click_pairs(), [("two", "Submit")])

    def test_link_encoding(self):
        import mechanize
        from mechanize._rfc3986 import clean_url
        url = "http://example.com/"
        for encoding in ["UTF-8", "latin-1"]:
            encoding_decl = "; charset=%s" % encoding
            b = TestBrowser()
            r = MockResponse(url, """\
<a href="http://example.com/foo/bar&mdash;&#x2014;.html"
   name="name0&mdash;&#x2014;">blah&mdash;&#x2014;</a>
""", {"content-type": "text/html%s" % encoding_decl})
            b.add_handler(make_mock_handler()([("http_open", r)]))
            r = b.open(url)

            Link = mechanize.Link
            mdashx2 = em_dash.encode('utf-8') * 2
            qmdashx2 = clean_url(mdashx2, encoding)
            # base_url, url, text, tag, attrs
            exp = Link(
                url, "http://example.com/foo/bar%s.html" % qmdashx2,
                unicode_type("blah") + (em_dash * 2), "a",
                [("href", unicode_type("http://example.com/foo/bar%s.html") % (
                    em_dash*2)),
                 ("name", unicode_type("name0") + em_dash + em_dash)])
            # nr
            link = b.find_link()
            #             print
            #             print exp
            #             print link
            self.assertEqual(link, exp)

    def test_link_whitespace(self):
        from mechanize import Link
        base_url = "http://example.com/"
        url = "  http://example.com/foo.html%20+ "
        stripped_url = url.strip()
        html = '<a href="%s"></a>' % url
        b = TestBrowser()
        r = MockResponse(base_url, html, {"content-type": "text/html"})
        b.add_handler(make_mock_handler()([("http_open", r)]))
        r = b.open(base_url)
        link = b.find_link(nr=0)
        self.assertEqual(
            link, Link(base_url, stripped_url, "", "a", [("href", url)]))

    def test_links(self):
        import mechanize
        from mechanize import Link
        url = "http://example.com/"

        b = TestBrowser()
        r = MockResponse(url, """<html>
<head><title>Title</title></head>
<body>
<a href="http://example.com/foo/bar.html" name="apples"></a>
<a name="pears"></a>
<a href="spam" name="pears"></a>
<area href="blah" name="foo"></area>
<form name="form2">
 <input type="submit" name="two">
</form>
<iframe name="name" href="href" src="src"></iframe>
<iframe name="name2" href="href" src="src"></iframe>
<a name="name3" href="one">yada yada</a>
<a name="pears" href="two" weird="stuff">rhubarb</a>
<a></a>
<iframe src="foo"></iframe>
</body>
</html>
""", {"content-type": "text/html"})
        b.add_handler(make_mock_handler()([("http_open", r)]))
        r = b.open(url)

        exp_links = [
            # base_url, url, text, tag, attrs
            Link(url, "http://example.com/foo/bar.html", "", "a",
                 [("href", "http://example.com/foo/bar.html"),
                  ("name", "apples")]),
            Link(url, "spam", "", "a", [("href", "spam"), ("name", "pears")]),
            Link(url, "blah", '', "area", [("href", "blah"), ("name", "foo")]),
            Link(url, "src", '', "iframe",
                 [("name", "name"), ("href", "href"), ("src", "src")]),
            Link(url, "src", '', "iframe",
                 [("name", "name2"), ("href", "href"), ("src", "src")]),
            Link(url, "one", "yada yada", "a",
                 [("name", "name3"), ("href", "one")]),
            Link(url, "two", "rhubarb", "a",
                 [("name", "pears"), ("href", "two"), ("weird", "stuff")]),
            Link(url, "foo", '', "iframe", [("src", "foo")]),
        ]
        links = list(b.links())
        for got, expect in zip(links, exp_links):
            self.assertEqual(got, expect)
        self.assertEqual(len(links), len(exp_links))
        # nr
        lnk = b.find_link()
        self.assertEqual(lnk.url, "http://example.com/foo/bar.html")
        lnk = b.find_link(nr=1)
        self.assertEqual(lnk.url, "spam")
        # text
        lnk = b.find_link(text="yada yada")
        self.assertEqual(lnk.url, "one")
        self.assertRaises(
            mechanize.LinkNotFoundError, b.find_link, text="da ya")
        lnk = b.find_link(text_regex=re.compile("da ya"))
        self.assertEqual(lnk.url, "one")
        lnk = b.find_link(text_regex="da ya")
        self.assertEqual(lnk.url, "one")
        # name
        lnk = b.find_link(name="name3")
        self.assertEqual(lnk.url, "one")
        lnk = b.find_link(name_regex=re.compile("oo"))
        self.assertEqual(lnk.url, "blah")
        lnk = b.find_link(name_regex="oo")
        self.assertEqual(lnk.url, "blah")
        # url
        lnk = b.find_link(url="spam")
        self.assertEqual(lnk.url, "spam")
        lnk = b.find_link(url_regex=re.compile("pam"))
        self.assertEqual(lnk.url, "spam")
        lnk = b.find_link(url_regex="pam")
        self.assertEqual(lnk.url, "spam")
        # tag
        lnk = b.find_link(tag="area")
        self.assertEqual(lnk.url, "blah")
        # predicate
        lnk = b.find_link(
            predicate=lambda lnk: dict(lnk.attrs).get("weird") == "stuff")
        self.assertEqual(lnk.url, "two")
        # combinations
        lnk = b.find_link(name="pears", nr=1)
        self.assertEqual(lnk.text, "rhubarb")
        lnk = b.find_link(url="src", nr=0, name="name2")
        self.assertEqual(lnk.tag, "iframe")
        self.assertEqual(lnk.url, "src")
        self.assertRaises(
            mechanize.LinkNotFoundError,
            b.find_link,
            url="src",
            nr=1,
            name="name2")
        lnk = b.find_link(
            tag="a", predicate=lambda lnk: dict(lnk.attrs).get(
                "weird") == "stuff")
        self.assertEqual(lnk.url, "two")

        # .links()
        self.assertEqual(
            list(b.links(url="src")), [
                Link(
                    url,
                    url="src",
                    text='',
                    tag="iframe",
                    attrs=[("name", "name"), ("href", "href"),
                           ("src", "src")]),
                Link(
                    url,
                    url="src",
                    text='',
                    tag="iframe",
                    attrs=[("name", "name2"), ("href", "href"),
                           ("src", "src")]),
            ])

    def test_base_uri(self):
        url = "http://example.com/"

        for html, urls in [
            ("""<base href="http://www.python.org/foo/">
<a href="bar/baz.html"></a>
<a href="/bar/baz.html"></a>
<a href="http://example.com/bar %2f%2Fblah;/baz@~._-.html"></a>
""", [
                "http://www.python.org/foo/bar/baz.html",
                "http://www.python.org/bar/baz.html",
                "http://example.com/bar%20%2f%2Fblah;/baz@~._-.html",
            ]),
            ("""<a href="bar/baz.html"></a>
<a href="/bar/baz.html"></a>
<a href="http://example.com/bar/baz.html"></a>
""", [
                "http://example.com/bar/baz.html",
                "http://example.com/bar/baz.html",
                "http://example.com/bar/baz.html",
            ]),
        ]:
            b = TestBrowser()
            r = MockResponse(url, html, {"content-type": "text/html"})
            b.add_handler(make_mock_handler()([("http_open", r)]))
            r = b.open(url)
            self.assertEqual([link.absolute_url for link in b.links()], urls)

    def test_link_and_base_with_non_ascii_host(self):
        url = "http://example.com/"
        for html in (
                u'<a href="http://\u4f8b\u3048.jp/x">go</a>',
                u'<base href="http://\u4f8b\u3048.jp/"><a href="x">go</a>',
        ):
            b = TestBrowser()
            self.addCleanup(b.close)
            r = mechanize.make_response(
                html.encode("utf-8"),
                [("Content-Type", "text/html; charset=utf-8")], url, 200, "OK")
            b.add_handler(make_mock_handler()([("http_open", r)]))
            b.open(url)
            req = b.click_link(text="go")
            self.assertEqual(req.get_full_url(), "http://xn--r8jz45g.jp/x")
            self.assertEqual(req.get_host(), "xn--r8jz45g.jp")

    def test_set_cookie(self):
        class CookieTestBrowser(TestBrowser):
            default_features = list(
                TestBrowser.default_features) + ["_cookies"]

        # have to be visiting HTTP/HTTPS URL
        url = "ftp://example.com/"
        br = CookieTestBrowser()
        r = mechanize.make_response(
            "<html><head><title>Title</title></head><body></body></html>",
            [("content-type", "text/html")],
            url,
            200,
            "OK", )
        br.add_handler(make_mock_handler()([("http_open", r)]))
        handler = br._ua_handlers["_cookies"]
        cj = handler.cookiejar
        self.assertRaises(mechanize.BrowserStateError, br.set_cookie,
                          "foo=bar")
        self.assertEqual(len(cj), 0)

        url = "http://example.com/"
        br = CookieTestBrowser()
        r = mechanize.make_response(
            "<html><head><title>Title</title></head><body></body></html>",
            [("content-type", "text/html")],
            url,
            200,
            "OK", )
        br.add_handler(make_mock_handler()([("http_open", r)]))
        handler = br._ua_handlers["_cookies"]
        cj = handler.cookiejar

        # have to be visiting a URL
        self.assertRaises(mechanize.BrowserStateError, br.set_cookie,
                          "foo=bar")
        self.assertEqual(len(cj), 0)

        # normal case
        br.open(url)
        br.set_cookie("foo=bar")
        self.assertEqual(len(cj), 1)
        self.assertEqual(cj._cookies["example.com"]["/"]["foo"].value, "bar")

    def test_clone_browser(self):
        from mechanize import Browser
        br = Browser()
        br.set_handle_refresh(True, max_time=237, honor_time=True)
        br.set_handle_robots(False)
        cbr = copy.copy(br)
        for h, ch in zip(br.handlers, cbr.handlers):
            self.assertIsNot(h, ch)
            self.assertIs(ch.parent, cbr)
            self.assertIs(h.__class__, ch.__class__)
        self.assertEqual(set(br._ua_handlers), set(cbr._ua_handlers))
        self.assertIs(br._ua_handlers['_cookies'].cookiejar,
                      cbr._ua_handlers['_cookies'].cookiejar)
        self.assertIsNot(br.addheaders, cbr.addheaders)
        self.assertEqual(br.addheaders, cbr.addheaders)
        self.assertIs(br.finalize_request_headers, cbr.finalize_request_headers)
        h = cbr._ua_handlers['_refresh']
        self.assertEqual((h.honor_time, h.max_time), (True, 237))

    def test_gzip(self):
        p = HTTPGzipProcessor()
        requested = 'gzip, deflate' + (', zstd' if zstd else '')
        url = "https://www.example.com/"
        req = p.https_request(mechanize.Request(url))
        self.assertIsNone(req.get_header('Accept-Encoding'))
        p.request_gzip = True
        req = p.https_request(mechanize.Request(url))
        self.assertEqual(req.get_header('Accept-Encoding'), requested)
        req = mechanize.Request(url)
        req.add_header('Accept-Encoding', 'moo, *')
        req = p.https_request(req)
        # the caller's header is unchanged, the one that is sent has more
        self.assertEqual(req.get_header('Accept-Encoding'), 'moo, *')
        self.assertEqual(req.unredirected_hdrs['Accept-Encoding'],
                         'moo, *, ' + requested)
        data = os.urandom(1024 * 1024)
        cdata = b''.join(compress_readable_output(BytesIO(data)))
        r = MockResponse(
            url,
            data=cdata,
            info={
                'Content-Encoding': 'gzip',
                'Content-Length': str(len(cdata))
            })
        r = p.https_response(req, r)
        self.assertEqual(r.read(), data)
        h = r.info()
        self.assertFalse(h.getheaders('content-encoding'))
        self.assertFalse(h.getheaders('content-length'))

    def test_gzip_content_encoding_case(self):
        url = "https://www.example.com/"
        p = HTTPGzipProcessor()
        r = MockResponse(
            url,
            data=b''.join(compress_readable_output(BytesIO(b'payload'))),
            info={'Content-Encoding': 'GZip', 'Content-Length': '1'})
        r = p.https_response(mechanize.Request(url), r)
        self.assertEqual(r.read(), b'payload')

    def test_gzip_content_encoding_layers(self):
        url = 'https://example.com/'
        payload = b'response data'
        compressed = gzip.compress(payload, mtime=0)
        deflated = zlib.compress(payload)
        layered = gzip.compress(deflated, mtime=0)
        cases = (
            ([], payload, payload, [], False),
            (['other-gzip'], payload, payload, ['other-gzip'], False),
            (['X-GZip'], compressed, payload, [], True),
            (['deflate, GZip'], layered, payload, [], True),
            (['br, gzip'], compressed, payload, ['br'], True),
            (['gzip, deflate'], zlib.compress(compressed), payload, [], True),
            (['DeFlate'], deflated, payload, [], True),
            (['x-deflate'], deflated, deflated, ['x-deflate'], False),
            (['deflate, ,gzip', 'x-gzip'], gzip.compress(layered, mtime=0),
             payload, [], True),
            (['gzip, identity'], compressed, payload, [], True),
            (['identity', 'gzip'], compressed, payload, [], True),
            (['gzip, foo'], compressed, payload, ['foo'], True),
            (['gzip, br'], compressed, compressed, ['gzip, br'], False),
        )

        for encodings, wire_data, decoded, remaining, changed in cases:
            with self.subTest(encodings=encodings):
                headers = [('Content-Encoding', e) for e in encodings]
                headers.append(('Content-Length', str(len(wire_data))))
                r = mechanize.make_response(wire_data, headers, url).wrapped
                try:
                    r = HTTPGzipProcessor().https_response(
                        mechanize.Request(url), r)
                    self.assertEqual(r.read(), decoded)
                    self.assertEqual(r.info().getheaders('Content-Encoding'),
                                     remaining)
                    length = [] if changed else [str(len(wire_data))]
                    self.assertEqual(r.info().getheaders('Content-Length'),
                                     length)
                finally:
                    r.close()

    def test_deflate_content_encoding(self):
        url = 'https://example.com/'

        def response(data):
            r = mechanize.make_response(
                data, [('Content-Encoding', 'deflate')], url).wrapped
            r = HTTPGzipProcessor().https_response(mechanize.Request(url), r)
            self.addCleanup(r.close)
            return r

        payload = b''.join(b'line %d\n' % i for i in range(2000))
        wrapped = zlib.compress(payload)
        compressor = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        bare = compressor.compress(payload) + compressor.flush()

        # the expected results are those of Chromium and Firefox
        for data in (wrapped, bare, wrapped[:-4], wrapped + b'junk' * 500,
                     bare + b'j'):
            self.assertEqual(response(data).read(), payload)
            self.assertEqual(b''.join(iter(response(data).readline, b'')),
                             payload)
            r = response(data)
            self.assertEqual(b''.join(iter(lambda: r.read(7), b'')), payload)
        for data in (wrapped[:len(wrapped) // 2], bare[:len(bare) // 2]):
            partial = response(data).read()
            self.assertTrue(partial)
            self.assertTrue(payload.startswith(partial))
        for data in (b'', b'x', wrapped[:2]):
            self.assertEqual(response(data).read(), b'')
        bad_checksum = wrapped[:-1] + bytes([wrapped[-1] ^ 1])
        for data in (bad_checksum, payload, bare + b'junk', bare + bare):
            r = response(data)
            # the error does not go away on reading again
            for i in range(2):
                self.assertRaisesRegex(ValueError, 'corrupted', r.read)

    @skipUnless(zstd, 'needs compression.zstd')
    def test_zstd_content_encoding(self):
        url = 'https://example.com/'

        def response(data, coding='zstd'):
            r = mechanize.make_response(
                data, [('Content-Encoding', coding)], url).wrapped
            r = HTTPGzipProcessor().https_response(mechanize.Request(url), r)
            self.addCleanup(r.close)
            return r

        def compress(data, **options):
            c = zstd.ZstdCompressor(options={
                getattr(zstd.CompressionParameter, k): v
                for k, v in options.items()})
            return c.compress(data) + c.flush()

        payload = b''.join(b'line %d\n' % i for i in range(2000))
        frame = compress(payload, checksum_flag=1)
        skippable = b'\x50\x2a\x4d\x18\x04\x00\x00\x00abcd'

        # the expected results are those of Chromium and Firefox
        for data, expected in (
            (frame, payload), (frame[:-4], payload), (frame * 3, payload * 3),
            (skippable + frame + skippable + frame, payload * 2),
            (frame + frame[:4], payload),
            (compress(payload, window_log=23), payload),
            (b'', b''), (frame[:4], b''), (skippable, b''),
        ):
            self.assertEqual(response(data).read(), expected)
            self.assertEqual(b''.join(iter(response(data).readline, b'')),
                             expected)
            r = response(data)
            self.assertEqual(b''.join(iter(lambda: r.read(7), b'')), expected)
        self.assertEqual(
            response(gzip.compress(frame), 'zstd, gzip').read(), payload)
        bad_checksum = frame[:-1] + bytes([frame[-1] ^ 1])
        for data in (bad_checksum, payload, b'x', frame + b'j',
                     frame + bytes(8), compress(payload, window_log=24)):
            r = response(data)
            # the error does not go away on reading again
            for i in range(2):
                self.assertRaisesRegex(ValueError, 'corrupted', r.read)

    def test_zstd_only_for_secure_origins(self):
        p = HTTPGzipProcessor(request_gzip=True)
        secure = 'gzip, deflate' + (', zstd' if zstd else '')
        insecure = 'gzip, deflate'
        for url, expected in (
            ('https://example.com/', secure),
            ('http://localhost:8000/', secure),
            ('http://a.localhost./', secure),
            ('http://127.1.2.3/', secure),
            ('http://[::1]:80/', secure),
            ('http://example.com/', insecure),
            ('http://192.168.1.5/', insecure),
            ('http://localhost.example.com/', insecure),
            ('http://127.0.0.1.example.com/', insecure),
        ):
            req = p.http_request(mechanize.Request(url))
            self.assertEqual(req.get_header('Accept-Encoding'), expected, url)

        # the codings are chosen again for the target of a redirect
        for value, sent in ((None, insecure), ('br', 'br, ' + insecure)):
            req = mechanize.Request('https://example.com/')
            if value:
                req.add_header('Accept-Encoding', value)
            req = p.https_request(req)
            new = mechanize.HTTPRedirectHandler().redirect_request(
                req, BytesIO(), 302, 'Found', {}, 'http://example.com/')
            new = p.http_request(new)
            headers = dict(new.headers)
            headers.update(new.unredirected_hdrs)
            self.assertEqual(headers['Accept-Encoding'], sent)

    @skipUnless(zstd, 'needs compression.zstd')
    def test_zstd_from_insecure_origin_is_not_decoded(self):
        url = 'http://example.com/'
        data = zstd.compress(b'payload')
        r = mechanize.make_response(
            data, [('Content-Encoding', 'zstd')], url).wrapped
        r = HTTPGzipProcessor().http_response(mechanize.Request(url), r)
        self.assertEqual(r.read(), data)
        self.assertEqual(r.info().getheaders('Content-Encoding'), ['zstd'])

    def test_gzip_empty_stream(self):
        compressed = b''.join(compress_readable_output(BytesIO(b'')))
        self.assertEqual(b'', gzip.decompress(compressed))

    def test_gzip_size_of_huge_stream(self):
        # pretend the input is more than 4GB long
        with mock.patch('mechanize._gzip.len', create=True,
                        return_value=(1 << 32) + 7):
            compressed = b''.join(
                compress_readable_output(BytesIO(b'payload')))
        self.assertEqual(struct.pack('<L', 7), compressed[-4:])

    def test_gzip_extra_field(self):
        data = b'compressed response with an optional header'
        compressed = b''.join(compress_readable_output(BytesIO(data)))
        for size in (0, 4, 260):
            # RFC 1952 stores XLEN as a little-endian 16-bit integer.
            extra = b'XY' + struct.pack('<H', size - 4) + b'x' * (size - 4) if size else b''
            encoded = (compressed[:3] + b'\x04' + compressed[4:10] +
                       struct.pack('<H', len(extra)) + extra + compressed[10:])
            with gzip.GzipFile(fileobj=BytesIO(encoded)) as decoded:
                self.assertEqual(decoded.read(), data)
            response = MockResponse('https://example.com/', data=encoded,
                                    info={'Content-Encoding': 'gzip'})
            response = HTTPGzipProcessor().https_response(
                mechanize.Request(response.geturl()), response)
            self.assertEqual(response.read(), data)

    def test_gzip_zero_padding(self):
        class ShortReads(BytesIO):
            def read(self, size=-1):
                return BytesIO.read(self, min(size, 7) if size >= 0 else size)

        for data in (b'', b'compressed response with trailing padding'):
            output = BytesIO()
            with gzip.GzipFile(fileobj=output, mode='wb') as writer:
                writer.write(data)
            for padding in (0, 1, 2048):
                encoded = output.getvalue() + b'\0' * padding
                for stream in (BytesIO, ShortReads):
                    response = MockResponse('https://example.com/',
                                            info={'Content-Encoding': 'gzip'})
                    response.fp = stream(encoded)
                    response = HTTPGzipProcessor().https_response(
                        mechanize.Request(response.geturl()), response)
                    self.assertEqual(response.read(3) + response.read(), data)
                    self.assertEqual(response.read(), b'')

    def test_gzip_readline(self):
        from mechanize._gzip import create_gzip_decompressor

        def decompressor(data):
            return create_gzip_decompressor(BytesIO(
                b''.join(compress_readable_output(BytesIO(data)))))

        data = b'\na\n\nbb\nccc'
        lines = data.splitlines(True)
        self.assertEqual(list(decompressor(data)), lines)
        f = decompressor(data)
        self.assertEqual(
            [f.readline() for _ in range(len(lines) + 1)], lines + [b''])
        for size in (1, 2, 3, 100):
            expected = BytesIO(data)
            f = decompressor(data)
            for _ in range(len(data) + 1):
                self.assertEqual(f.readline(size), expected.readline(size))

    def gzip_response(self, data):
        class StaticResponse(mechanize.BaseHandler):
            handler_order = 100

            def http_open(self, request):
                return mechanize.make_response(
                    gzip.compress(data, mtime=0),
                    [('Content-Encoding', 'gzip')], request.full_url).wrapped

        opener = mechanize.build_opener(
            mechanize.ProxyHandler({}), StaticResponse(), HTTPGzipProcessor())
        return opener.open('http://example.test/compressed')

    def test_gzip_response_readlines(self):
        for data in (b'', b'\nfirst\n\nsecond\x00\xff\nlast'):
            for hint in (None, -2, -1, 0, 1, 2, 7, 8, 1000):
                with self.subTest(data=data, hint=hint):
                    response, expected = self.gzip_response(data), BytesIO(data)
                    self.assertEqual(response.readlines(hint), expected.readlines(hint))
                    self.assertEqual(response.read(), expected.read())
                    self.assertEqual(response.readlines(), [])

    def test_gzip_response_mixed_reads(self):
        data = b'first\nsecond\n\nthird\nlast'
        response, expected = self.gzip_response(data), BytesIO(data)
        for method, size in (('read', 2), ('readline', 0), ('readlines', 1),
                             ('read', 1), ('readline', None), ('readlines', 1),
                             ('read', None), ('readline', None), ('readlines', None)):
            with self.subTest(method=method, size=size):
                self.assertEqual(getattr(response, method)(size), getattr(expected, method)(size))
        for method in ('read', 'readline'):
            response = self.gzip_response(data)
            self.assertEqual(getattr(response, method)(None), getattr(BytesIO(data), method)(None))

    def test_gzip_readlines_checks_trailer(self):
        from mechanize._gzip import create_gzip_decompressor

        encoded = gzip.compress(b'first\nsecond\n', mtime=0)
        for damaged, error in ((encoded[:-8] + b'\0' * 4 + encoded[-4:], ValueError),
                               (encoded[:-1], EOFError),
                               (encoded + b'garbage', ValueError)):
            with self.subTest(damaged=damaged):
                response = create_gzip_decompressor(BytesIO(damaged))
                with self.assertRaises(error):
                    response.readlines()

    def test_gzip_readline_decompresses_only_what_it_needs(self):
        from mechanize._gzip import create_gzip_decompressor

        data = b''.join(b'line %d\n' % i for i in range(20000))
        raw = BytesIO(
            b''.join(compress_readable_output(BytesIO(data))))
        f = create_gzip_decompressor(raw)
        self.assertEqual(f.readline(), b'line 0\n')
        self.assertLess(raw.tell(), len(raw.getvalue()) // 2)
        self.assertEqual(f.readline(), b'line 1\n')
        self.assertEqual(f.read(3), b'lin')
        self.assertEqual(f.readline(), b'e 2\n')
        self.assertEqual(f.read(), data[len(b'line 0\nline 1\nline 2\n'):])
        self.assertEqual(f.readline(), b'')

    def test_gzip_padding_does_not_hide_bad_crc(self):
        encoded = b''.join(compress_readable_output(BytesIO(b'payload')))
        encoded = encoded[:-8] + b'\0' * 4 + encoded[-4:] + b'\0'
        response = MockResponse('https://example.com/', data=encoded,
                                info={'Content-Encoding': 'gzip'})
        response = HTTPGzipProcessor().https_response(
            mechanize.Request(response.geturl()), response)
        with self.assertRaises(ValueError):
            response.read()

    def test_gzip_nonzero_trailing_data(self):
        def gz(data):
            return b''.join(compress_readable_output(BytesIO(data)))

        class ShortReads(BytesIO):
            def read(self, size=-1):
                return BytesIO.read(self, min(size, 7) if size >= 0 else size)

        for encoded in (
                gz(b'first') + gz(b'second'),  # multiple members
                gz(b'payload') + b'garbage',
                gz(b'payload') + b'\0' * 2048 + b'x',  # beyond first read
        ):
            for stream in (BytesIO, ShortReads):
                response = MockResponse('https://example.com/',
                                        info={'Content-Encoding': 'gzip'})
                response.fp = stream(encoded)
                response = HTTPGzipProcessor().https_response(
                    mechanize.Request(response.geturl()), response)
                # the error must persist, not turn into an end of file
                for method in (response.read, response.read,
                               response.fp.readline):
                    with self.assertRaises(ValueError):
                        method()

    def test_gzip_truncated_trailer(self):
        encoded = b''.join(compress_readable_output(BytesIO(b'payload')))
        response = MockResponse('https://example.com/', data=encoded[:-1],
                                info={'Content-Encoding': 'gzip'})
        response = HTTPGzipProcessor().https_response(
            mechanize.Request(response.geturl()), response)
        with self.assertRaises(EOFError):
            response.read()


class ResponseTests(TestCase):
    def test_set_response(self):
        import copy
        from mechanize import response_seek_wrapper

        br = TestBrowser()
        url = "http://example.com/"
        html = b"""<html><body><a href="spam">click me</a></body></html>"""
        headers = {"content-type": "text/html"}
        r = response_seek_wrapper(MockResponse(url, html, headers))
        br.add_handler(make_mock_handler()([("http_open", r)]))

        r = br.open(url)
        self.assertEqual(r.read(), html)
        r.seek(0)
        self.assertEqual(copy.copy(r).read(), html)
        self.assertEqual(list(br.links())[0].url, "spam")

        newhtml = b"""<html><body><a href="eggs">click me</a></body></html>"""

        r.set_data(newhtml)
        self.assertEqual(r.read(), newhtml)
        self.assertEqual(br.response().read(), html)
        br.response().set_data(newhtml)
        self.assertEqual(br.response().read(), html)
        self.assertEqual(list(br.links())[0].url, "spam")
        r.seek(0)

        br.set_response(r)
        self.assertEqual(br.response().read(), newhtml)
        self.assertEqual(list(br.links())[0].url, "eggs")

    def test_select_form_nr_counts_forms_matching_the_attributes(self):
        browser = TestBrowser()
        self.addCleanup(browser.close)
        browser.set_response(mechanize.make_response(
            b'<form name="a" class="other"></form>'
            b'<form name="b" class="x"></form>'
            b'<form name="c" class="x"></form>',
            [('Content-Type', 'text/html')], 'http://example.com/', 200,
            'OK'))
        browser.select_form(class_='x', nr=0)
        self.assertEqual(browser.form.name, 'b')
        browser.select_form(class_='x', nr=1)
        self.assertEqual(browser.form.name, 'c')

    def test_select_form_global_form_does_not_match_attributes(self):
        browser = TestBrowser()
        self.addCleanup(browser.close)
        browser.set_response(mechanize.make_response(
            b'<input name="q"><form name="a" class="x"></form>',
            [('Content-Type', 'text/html')], 'http://example.com/', 200,
            'OK'))
        browser.select_form(predicate=lambda form: True)
        self.assertIs(browser.form, browser.global_form())
        browser.select_form(predicate=lambda form: True, class_='x')
        self.assertEqual(browser.form.name, 'a')
        self.assertRaises(
            mechanize.FormNotFoundError, browser.select_form,
            predicate=lambda form: True, class_='y')

    def test_links_are_parsed_once_per_response(self):
        browser = TestBrowser()
        self.addCleanup(browser.close)

        def load(body):
            browser.set_response(mechanize.make_response(
                body, [('Content-Type', 'text/html')], 'http://example.com/',
                200, 'OK'))

        load(b'<a href="/first">first</a>')
        links = browser.links()
        self.assertIs(browser.links(), links)
        load(b'<a href="/second">second</a>')
        self.assertEqual([link.url for link in browser.links()], ['/second'])

    def test_select_form(self):
        from mechanize import _response
        br = TestBrowser()
        fp = BytesIO(b'''<html>
            <form name="a"></form>
            <form name="b" data-ac="123"></form>
            <form name="c" class="x"></form>
            </html>''')
        headers = create_response_info(
            BytesIO(b"Content-type: text/html"))
        response = _response.response_seek_wrapper(
            _response.closeable_response(fp, headers, "http://example.com/",
                                         200, "OK"))
        br.set_response(response)
        for i, n in enumerate('abc'):
            br.select_form(nr=i)
            self.assertEqual(br.form.name, n)
            br.select_form(nr=0), br.select_form(name=n)
            self.assertEqual(br.form.name, n)
        br.select_form(data_ac=re.compile(r'\d+'))
        self.assertEqual(br.form.name, 'b')
        br.select_form(class_=lambda x: x == 'x')
        self.assertEqual(br.form.name, 'c')

    def test_str(self):
        from mechanize import _response

        br = TestBrowser()
        self.assertEqual(str(br), "<TestBrowser (not visiting a URL)>")

        fp = BytesIO(b'<html><form name="f"><input /></form></html>')
        headers = create_response_info(
            BytesIO(b"Content-type: text/html"))
        response = _response.response_seek_wrapper(
            _response.closeable_response(fp, headers, "http://example.com/",
                                         200, "OK"))
        br.set_response(response)
        self.assertEqual(str(br), "<TestBrowser visiting http://example.com/>")

        br.select_form(nr=0)
        self.assertEqual(
            str(br), """\
<TestBrowser visiting http://example.com/
 selected form:
 <f GET http://example.com/ application/x-www-form-urlencoded
  <TextControl(<None>=)>>
>""")


class HttplibTests(mechanize._testcase.TestCase):
    def make_browser(self):
        class TestBrowser(mechanize.Browser):
            default_features = []
            default_schemes = ["http"]

        return TestBrowser()

    def monkey_patch_httplib(self, putheader):
        def do_nothing(*args, **kwds):
            return

        def getresponse(self_):
            class Response(object):
                msg = create_response_info(BytesIO(b""))
                status = 200
                reason = "OK"
                fp = BytesIO(b'')

                def read(self__, sz=-1):
                    return b""

                def close(self):
                    self.fp = None

                def readinto(self__, b):
                    pass

            return Response()

        self.monkey_patch(HTTPConnection, "putheader", putheader)
        self.monkey_patch(HTTPConnection, "connect", do_nothing)
        self.monkey_patch(HTTPConnection, "send", do_nothing)
        self.monkey_patch(HTTPConnection, "close", do_nothing)
        self.monkey_patch(HTTPConnection, "getresponse", getresponse)

    def test_add_host_header(self):
        headers = []

        def putheader(self_, header, value):
            headers.append((header, value))

        self.monkey_patch_httplib(putheader)
        browser = self.make_browser()
        request = mechanize.Request("http://example.com/")
        browser.addheaders = [("Host", "myway.example.com")]
        browser.finalize_request_headers = lambda req, headers: headers.__setitem__('Test-Header', 'Yay')
        browser.open(request)
        self.assertIn(("Host", "myway.example.com"), headers)
        self.assertIn(("Test-Header", "Yay"), headers)

    def test_misc_browser_tests(self):

        class TestHttpHandler(mechanize.BaseHandler):
            def http_open(self, request):
                return mechanize._response.test_response(
                        url=request.get_full_url())

        class TestHttpBrowser(TestBrowser2):
            handler_classes = TestBrowser2.handler_classes.copy()
            handler_classes["http"] = TestHttpHandler
            default_schemes = ["http"]

        def response_impl(response):
            return response.wrapped.fp.__class__.__name__

        br = TestHttpBrowser()
        r = br.open("http://example.com")
        self.assertEqual('BytesIO', response_impl(r))
        r2 = br.open("http://example.com")
        self.assertEqual('BytesIO', response_impl(r2))
        self.assertEqual('eofresponse', response_impl(r))
        br.set_response(mechanize._response.test_response())
        self.assertEqual('eofresponse', response_impl(r2))

        br = TestHttpBrowser()
        r = br.open("http://example.com")
        r2 = mechanize._response.test_response(url="http://example.com/2")
        self.assertEqual(response_impl(r2), 'BytesIO')
        br.visit_response(r2)
        self.assertEqual(response_impl(r), 'eofresponse')
        self.assertEqual(br.geturl(), br.request.get_full_url())
        self.assertEqual(br.geturl(), "http://example.com/2")
        br.back()
        self.assertEqual(br.geturl(), br.request.get_full_url())
        self.assertEqual(br.geturl(), "http://example.com")

        class ReloadCheckBrowser(TestHttpBrowser):
            reloaded = False

            def reload(self):
                self.reloaded = True
                return TestHttpBrowser.reload(self)

        br = ReloadCheckBrowser()
        old = br.open("http://example.com")
        br.open("http://example.com/2")
        new = br.back()
        self.assertTrue(br.reloaded)
        self.assertIsNot(new.wrapped, old.wrapped)

        br = TestBrowser2()
        self.assertRaises(ValueError, br.set_response, 'blah')
        self.assertRaises(ValueError, br.set_response, BytesIO())
        self.assertRaises(mechanize.URLError, br.open, "http://example.com")
        self.assertRaises(mechanize.URLError, br.reload)

        br = TestBrowser2()
        br.add_handler(make_mock_handler(mechanize._response.test_response)([("http_open", None)]))

        self.assertIsNone(br.response())
        self.assertEqual(len(br._history._history), 0)
        br.open("http://example.com/1")
        self.assertIsNotNone(br.response())
        self.assertEqual(len(br._history._history), 0)
        br.clear_history()
        self.assertIsNotNone(br.response())
        self.assertEqual(len(br._history._history), 0)
        br.open("http://example.com/2")
        br.response() is not None
        self.assertIsNotNone(br.response())
        self.assertEqual(len(br._history._history), 1)
        br.clear_history()
        self.assertIsNotNone(br.response())
        self.assertEqual(len(br._history._history), 0)

        from test.test_urllib2 import MockHTTPHandler

        def make_browser_with_redirect():
            br = TestBrowser2()
            hh = MockHTTPHandler(302, "Location: http://example.com/\r\n\r\n")
            br.add_handler(hh)
            br.add_handler(mechanize.HTTPRedirectHandler())
            return br

        def test_state(br):
            self.assertIsNone(br.request)
            self.assertIsNone(br.response())
            self.assertRaises(mechanize.BrowserStateError, br.back)

        br = make_browser_with_redirect()
        test_state(br)
        req = mechanize.Request("http://example.com")
        req.visit = False
        br.open(req)
        test_state(br)

        br = make_browser_with_redirect()
        test_state(br)

        req = mechanize.Request("http://example.com")
        self.assertIsNone(req.visit)
        br.open_novisit(req)
        test_state(br)
        self.assertFalse(req.visit)

        def test_one_visit(handlers):
            br = TestBrowser2()
            for handler in handlers:
                br.add_handler(handler)
            req = mechanize.Request("http://example.com")
            req.visit = True
            br.open(req)
            return br

        def test_state(br):
            # XXX the _history._history check is needed because of the weird
            # throwing-away of history entries by .back() where response is
            # None, which makes the .back() check insufficient to tell if a
            # history entry was .add()ed.  I don't want to change this until
            # post-stable.
            self.assertTrue(br.response())
            self.assertTrue(br.request)
            self.assertEqual(len(br._history._history), 0)
            self.assertRaises(mechanize.BrowserStateError, br.back)

        from test.test_urllib2 import HTTPRedirectHandler
        hh = MockHTTPHandler(302, "Location: http://example.com/\r\n\r\n")
        br = test_one_visit([hh, HTTPRedirectHandler()])
        test_state(br)

        class MockPasswordManager:

            def add_password(self, realm, uri, user, password):
                pass

            def find_user_password(self, realm, authuri):
                return '', ''

        ah = mechanize.HTTPBasicAuthHandler(MockPasswordManager())
        hh = MockHTTPHandler(
            401, 'WWW-Authenticate: Basic realm="realm"\r\n\r\n')
        test_state(test_one_visit([hh, ah]))
        ph = mechanize.ProxyHandler(dict(http="proxy.example.com:3128"))
        ah = mechanize.ProxyBasicAuthHandler(MockPasswordManager())
        hh = MockHTTPHandler(
            407, 'Proxy-Authenticate: Basic realm="realm"\r\n\r\n')
        test_state(test_one_visit([ph, hh, ah]))

        br = TestBrowser2()
        html = b"""\
        <html><body>
        <input type="text" name="a" />
        <form><input type="text" name="b" /></form>
        </body></html>
        """
        self.assertRaises(mechanize.BrowserStateError, br.global_form)
        br.set_html(html)
        self.assertEqual(str(br.global_form().find_control(nr=0).name), 'a')
        self.assertEqual(len(list(br.forms())), 1)
        self.assertEqual(str(next(iter(br.forms())).find_control(nr=0).name), 'b')

        br = TestBrowser2()
        br.set_html("""\
<html><head><title></title></head><body>
<input type="text" name="a" value="b"></input>
<form>
    <input type="text" name="p" value="q"></input>
</form>
</body></html>""")

        def has_a(form):
            try:
                form.find_control(name="a")
            except mechanize.ControlNotFoundError:
                return False
            else:
                return True
        br.select_form(predicate=has_a)
        self.assertEqual(str(br.form.find_control(name="a").value), 'b')


class URLCredentialsTests(TestCase):

    def browser(self, credentials="u:p", digest=False):
        log = self.log = []

        class Server(mechanize.BaseHandler):
            handler_order = 100  # before the ones that use the network

            def http_open(self, request):
                url = request.get_full_url()
                host = request.get_host()
                path = request.get_selector()
                auth = request.get_header("Authorization")
                sent = None
                if auth is not None and digest:
                    sent = auth.partition(",")[0]
                elif auth is not None:
                    sent = base64.b64decode(
                        auth.partition(" ")[2]).decode("utf-8")
                log.append((host + path, sent))
                headers = [("Content-Type", "text/html")]
                body, code = '<a href="next">x</a>', 200
                if path == "/robots.txt":
                    body = ""
                if path == "/away":
                    code = 302
                    headers.append(("Location", "http://other.test/"))
                elif path == "/other-user":
                    code = 302
                    headers.append(("Location", "http://e:f@a.test/"))
                elif path == "/absolute" and sent == credentials:
                    code = 302
                    headers.append(("Location", "http://a.test/"))
                elif path == "/here":
                    code = 302
                    headers.append(("Location", "/"))
                elif path != "/open" and sent != credentials:
                    code = 401
                    headers.append((
                        "WWW-Authenticate",
                        'Digest realm="r", nonce="n"' if digest else
                        'Basic realm="r"'))
                else:
                    headers.append(("Set-Cookie", "a=1"))
                return mechanize.make_response(body, headers, url, code, "")

        b = mechanize.Browser()
        self.addCleanup(b.close)
        b.set_handle_robots(False)
        b.add_handler(Server())
        return b

    def test_sent_only_when_asked_for(self):
        b = self.browser()
        b.open("http://u:p@a.test/open")
        self.assertEqual(self.log, [("a.test/open", None)])
        # relative URLs keep them
        b.follow_link(nr=0)
        self.assertEqual(
            self.log[1:], [("a.test/next", None), ("a.test/next", "u:p")])

    def test_cookies(self):
        for jar in (mechanize.CookieJar(), mechanize.LWPCookieJar(),
                    mechanize.MozillaCookieJar()):
            with self.subTest(jar=jar.__class__.__name__):
                b = self.browser()
                b.set_cookiejar(jar)
                b.open("http://u:p@a.test:81/")
                b.set_cookie("b=2")
                self.assertEqual(
                    sorted((c.name, c.domain) for c in jar),
                    [("a", "a.test"), ("b", "a.test")])
                for url in ("http://a.test:81/x", "http://u:p@a.test:81/x"):
                    request = mechanize.Request(url)
                    jar.add_cookie_header(request)
                    self.assertEqual(request.get_header("Cookie"), "a=1; b=2")
                    self.assertEqual(request.get_full_url(), url)

    def test_values(self):
        for userinfo, expected in [
                ("u:p", "u:p"),
                ("us%40r:p%3Aw%2F", "us@r:p:w/"),
                ("u:p:w", "u:p:w"),
                ("u@x:p", "u@x:p"),
                ("u", "u:"),
                (":p", ":p"),
                (u"\xfc:p", u"\xfc:p"),
        ]:
            with self.subTest(userinfo=userinfo):
                b = self.browser(expected)
                b.open(u"http://%s@a.test:81/" % userinfo)
                self.assertEqual(
                    self.log, [("a.test:81/", None), ("a.test:81/", expected)])
        for userinfo in ("", ":"):
            with self.subTest(userinfo=userinfo):
                b = self.browser()
                self.assertRaises(
                    mechanize.HTTPError, b.open, "http://%s@a.test/" % userinfo)
                self.assertEqual(self.log, [("a.test/", None)])

    def test_wrong_password(self):
        b = self.browser()
        self.assertRaises(
            mechanize.HTTPError, b.open, "http://u:wrong@a.test/")
        self.assertEqual(
            self.log, [("a.test/", None), ("a.test/", "u:wrong")])

    def test_win_over_added_password(self):
        b = self.browser()
        b.add_password("http://a.test/", "x", "y")
        b.open("http://u:p@a.test/")
        self.assertEqual(self.log[1:], [("a.test/", "u:p")])
        # an added password is found for a URL with an empty user name
        b = self.browser()
        b.add_password("http://a.test/", "u", "p")
        b.open("http://@a.test/")
        self.assertEqual(self.log[1:], [("a.test/", "u:p")])

    def test_redirects(self):
        b = self.browser()
        self.assertRaises(
            mechanize.HTTPError, b.open, "http://u:p@a.test/away")
        self.assertEqual(
            self.log, [("a.test/away", None), ("other.test/", None)])
        b = self.browser()
        b.open("http://u:p@a.test/here")
        self.assertEqual(self.log, [
            ("a.test/here", None), ("a.test/", None), ("a.test/", "u:p")])

    def test_digest(self):
        b = self.browser('Digest username="us@r"', digest=True)
        b.open("http://us%40r:p@a.test/")
        self.assertEqual(self.log, [
            ("a.test/", None), ("a.test/", 'Digest username="us@r"')])

    def test_robots_txt(self):
        b = self.browser()
        b.set_handle_robots(True)
        b.open("http://u:p@a.test/")
        self.assertEqual(self.log, [
            ("a.test/robots.txt", None), ("a.test/robots.txt", "u:p"),
            ("a.test/", None), ("a.test/", "u:p")])

    def test_not_sent_in_referer(self):
        processor = mechanize.HTTPRefererProcessor()
        url = "http://u:p@a.test:81/x?y"
        processor.http_response(
            mechanize.Request(url),
            mechanize.make_response("", [], url, 200, "OK"))
        request = processor.http_request(
            mechanize.Request("http://other.test/"))
        self.assertEqual(
            request.get_header("Referer"), "http://a.test:81/x?y")

    def test_added_password_wins_over_one_from_a_redirect(self):
        b = self.browser()
        b.add_password("http://a.test/", "u", "p")
        b.open("http://a.test/other-user")
        self.assertEqual(self.log[-1], ("a.test/", "u:p"))
        # without an added password, the one in the redirect is used
        b = self.browser("e:f")
        b.open("http://a.test/other-user")
        self.assertEqual(self.log[-1], ("a.test/", "e:f"))

    def test_remembered(self):
        for digest in (False, True):
            with self.subTest(digest=digest):
                expected = 'Digest username="u"' if digest else "u:p"
                b = self.browser(expected, digest=digest)
                # a redirect to an absolute URL, then an absolute link
                b.open("http://u:p@a.test/absolute")
                b.open("http://a.test/x")
                self.assertEqual(self.log[-1], ("a.test/x", expected))
                for url in ("http://other.test/", "https://a.test:80/"):
                    del self.log[:]
                    try:
                        b.open(mechanize.Request(url))
                    except mechanize.URLError:
                        pass  # there is no fake HTTPS server
                    self.assertEqual(
                        [sent for _, sent in self.log if sent], [])

    def test_ftp_userinfo_is_not_idna_encoded(self):
        request = mechanize.Request(u"ftp://j.doe:p\xe4.ss@b\xfccher.test/a")
        self.assertEqual(
            request.get_full_url(),
            "ftp://j.doe:p%C3%A4.ss@xn--bcher-kva.test/a")
        self.assertEqual(
            request.get_host(), u"j.doe:p\xe4.ss@xn--bcher-kva.test")

    def test_not_sent_to_proxy(self):
        request = mechanize.Request("http://u:p@a.test/x?y")
        request.set_proxy("proxy.test:3128", "http")
        self.assertEqual(request.get_host(), "proxy.test:3128")
        self.assertEqual(request.get_selector(), "http://a.test/x?y")
        self.assertTrue(request.has_proxy())
        request = mechanize.Request("https://u:p@a.test/x")
        request.set_proxy("proxy.test:3128", "http")
        self.assertEqual(request._tunnel_host, "a.test")

        class ProxyServer(mechanize.BaseHandler):
            handler_order = 100
            auth = []

            def http_open(self, request):
                self.auth.append(request.get_header("Proxy-Authorization"))
                return mechanize.make_response(
                    "", [("Proxy-Authenticate", 'Basic realm="r"'),
                         ("Proxy-Authenticate", 'Digest realm="r", nonce="n"')],
                    request.get_full_url(), 407, "")

        b = mechanize.Browser()
        self.addCleanup(b.close)
        b.set_handle_robots(False)
        b.add_handler(ProxyServer())
        self.assertRaises(mechanize.HTTPError, b.open, "http://u:p@a.test/")
        self.assertEqual(ProxyServer.auth, [None])


if __name__ == "__main__":
    import unittest
    unittest.main()
