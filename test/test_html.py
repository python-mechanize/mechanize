#!/usr/bin/env python

from unittest import TestCase

import mechanize
import mechanize._form
from mechanize._response import test_html_response
from mechanize._html import content_parser, get_title, Factory


class RegressionTests(TestCase):

    def test_close_base_tag(self):
        # any document containing a </base> tag used to cause an exception
        br = mechanize.Browser()
        br.set_html("</base>")
        list(br.links())

    def test_bad_base_tag(self):
        # a document with a base tag with no href used to cause an exception
        br = mechanize.Browser()
        br.set_html(
            "<BASE TARGET='_main'><a href='http://example.com/'>eg</a>",
            url="http://example.com/",
        )
        list(br.links())


class BaseURLTests(TestCase):

    document_url = 'https://example.test/docs/index.html'
    relative_bases = [
        ('assets/', 'https://example.test/docs/assets/'),
        ('../assets/', 'https://example.test/assets/'),
        ('/assets/', 'https://example.test/assets/'),
        ('//cdn.example.test/assets/', 'https://cdn.example.test/assets/'),
        ('https://cdn.example.test/assets/', 'https://cdn.example.test/assets/'),
        (' /assets/ ', 'https://example.test/assets/'),
    ]

    def browser(self, html, url=document_url):
        br = mechanize.Browser()
        br.set_html(html, url=url)
        return br

    def link_urls(self, br):
        return [link.absolute_url for link in br.links()]

    def form_actions(self, br):
        return [form.action for form in br.forms()]

    def test_relative_base_links(self):
        for href, expected_base in self.relative_bases:
            with self.subTest(href=href):
                br = self.browser(
                    '<base href="%s"><a href="chapter.html">chapter</a>' % href)
                self.assertEqual(br.find_link().absolute_url,
                                 expected_base + 'chapter.html')
                self.assertEqual(br.click_link().get_full_url(),
                                 expected_base + 'chapter.html')

    def test_relative_base_form_actions(self):
        for href, expected_base in self.relative_bases:
            with self.subTest(href=href):
                br = self.browser(
                    '<base href="%s"><form action="submit" method="post">'
                    '<input name="q" value="test"></form>' % href)
                br.select_form(nr=0)
                self.assertEqual(br.form.action, expected_base + 'submit')
                self.assertEqual(br.click().get_full_url(),
                                 expected_base + 'submit')

    def test_first_base_wins(self):
        br = self.browser(
            '<base href="/a/"><base href="b/"><base href="https://x.test/">'
            '<a href="c.html">c</a><form action="s"></form>')
        self.assertEqual(self.link_urls(br), ['https://example.test/a/c.html'])
        self.assertEqual(self.form_actions(br), ['https://example.test/a/s'])

    def test_empty_base_href_wins(self):
        br = self.browser(
            '<base href=""><base href="/a/"><a href="c.html">c</a>',
            url='https://example.test/docs/index.html?q=1#frag')
        self.assertEqual(self.link_urls(br),
                         ['https://example.test/docs/c.html'])

    def test_uppercase_base(self):
        br = self.browser('<BASE HREF="/a/"><A HREF="c.html">c</A>')
        self.assertEqual(self.link_urls(br), ['https://example.test/a/c.html'])

    def test_document_url_with_query_and_fragment(self):
        br = self.browser(
            '<base href="?z"><a href="#x">x</a><form action="s"></form>',
            url='https://example.test/docs/index.html?q=1#frag')
        self.assertEqual(self.link_urls(br),
                         ['https://example.test/docs/index.html?z#x'])
        self.assertEqual(self.form_actions(br), ['https://example.test/docs/s'])

    def test_base_in_foreign_content_or_template_is_ignored(self):
        for wrapper in ('svg', 'math', 'template'):
            with self.subTest(wrapper=wrapper):
                br = self.browser(
                    '<%s><base href="/ignored/"></%s><base href="/a/">'
                    '<a href="c.html">c</a><form action="s"></form>'
                    % (wrapper, wrapper))
                self.assertEqual(self.link_urls(br),
                                 ['https://example.test/a/c.html'])
                self.assertEqual(self.form_actions(br),
                                 ['https://example.test/a/s'])

    def test_relative_base_with_opaque_document_url(self):
        br = self.browser(
            '<base href="/a/"><a href="https://x.test/c">c</a>',
            url='about:blank')
        self.assertEqual(br.links()[0].base_url, 'about:blank')
        br = self.browser(
            '<base href="https://x.test/a/"><a href="c">c</a>',
            url='about:blank')
        self.assertEqual(self.link_urls(br), ['https://x.test/a/c'])

    def test_deeply_nested_document(self):
        depth = 5000
        br = self.browser(
            '<div>' * depth + '<base href="/a/"><a href="c.html">c</a>'
            + '</div>' * depth)
        self.assertEqual(self.link_urls(br), ['https://example.test/a/c.html'])

    def test_formaction_resolved_against_base(self):
        br = self.browser(
            '<base href="/a/"><form action="s">'
            '<input type="submit" name="b" value="" formaction="x">'
            '<input type="submit" name="d" value=""></form>')
        br.select_form(nr=0)
        self.assertEqual(br.click(name='b').get_full_url(),
                         'https://example.test/a/x?b=')
        self.assertEqual(br.click(name='d').get_full_url(),
                         'https://example.test/a/s?d=')
        self.assertEqual(br.form.action, 'https://example.test/a/s')

    def test_base_without_href_is_skipped(self):
        br = self.browser(
            '<base target="_top"><base href="/a/">'
            '<a href="c.html">c</a><form action="s"></form>')
        self.assertEqual(self.link_urls(br), ['https://example.test/a/c.html'])
        self.assertEqual(self.form_actions(br), ['https://example.test/a/s'])

    def test_base_applies_to_preceding_content(self):
        br = self.browser(
            '<a href="c0.html">c0</a><form action="s0"></form>'
            '<base href="/a/"><a href="c1.html">c1</a>'
            '<form action="s1"></form>')
        self.assertEqual(self.link_urls(br), [
            'https://example.test/a/c0.html', 'https://example.test/a/c1.html'])
        self.assertEqual(self.form_actions(br), [
            'https://example.test/a/s0', 'https://example.test/a/s1'])

    def test_form_without_action_submits_to_document_url(self):
        for href in ('#top', 'https://cdn.example.test/assets/'):
            br = self.browser(
                '<base href="%s"><form></form><form action=""></form>' % href)
            self.assertEqual(self.form_actions(br),
                             [self.document_url, self.document_url])

    def test_no_base(self):
        br = self.browser('<a href="c.html">c</a><form action="s"></form>')
        self.assertEqual(self.link_urls(br),
                         ['https://example.test/docs/c.html'])
        self.assertEqual(self.form_actions(br),
                         ['https://example.test/docs/s'])

    def test_no_document_url(self):
        root = content_parser(
            b'<base href="https://x.test/a/"><a href="c.html">c</a>'
            b'<form action="s"></form><form></form>')
        links = list(mechanize._html.iterlinks(root, None))
        self.assertEqual([link.absolute_url for link in links],
                         ['https://x.test/a/c.html'])
        forms, _ = mechanize._form.parse_forms(root, None)
        self.assertEqual([form.action for form in forms],
                         ['https://x.test/a/s', 'https://x.test/a/'])

    # As in the URL standard: https://url.spec.whatwg.org/#url-parsing
    urls_with_separators = [
        # a backslash is a slash
        ('images\\a.html', 'https://example.test/docs/images/a.html'),
        ('..\\a.html', 'https://example.test/a.html'),
        ('\\a.html', 'https://example.test/a.html'),
        ('\\\\x.test\\a.html', 'https://x.test/a.html'),
        ('https:\\\\x.test\\a.html', 'https://x.test/a.html'),
        # extra slashes before the host name are ignored
        ('///x.test/a.html', 'https://x.test/a.html'),
        ('\\\\\\x.test\\a.html', 'https://x.test/a.html'),
        ('https:////x.test/a.html', 'https://x.test/a.html'),
        # but not in the query
        ('a\\b?c=\\d', 'https://example.test/docs/a/b?c=%5Cd'),
        ('a%5Cb', 'https://example.test/docs/a%5Cb'),
        # tabs and line breaks are ignored
        ('list?a=1&\r\n\tb=2', 'https://example.test/docs/list?a=1&b=2'),
        ('sub/\na.html', 'https://example.test/docs/sub/a.html'),
        ('htt\nps://x.test/a.html', 'https://x.test/a.html'),
    ]

    def test_backslashes_and_line_breaks_in_links(self):
        for url, expected in self.urls_with_separators:
            with self.subTest(url=url):
                br = self.browser('<a href="%s">x</a>' % url)
                self.assertEqual(br.click_link(nr=0).get_full_url(), expected)

    def test_backslashes_and_line_breaks_in_form_actions(self):
        for url, expected in self.urls_with_separators:
            with self.subTest(url=url):
                br = self.browser(
                    '<form action="%s" method="post"><input type="submit">'
                    '<input type="submit" name="b" formaction="%s"></form>'
                    % (url, url))
                br.select_form(nr=0)
                self.assertEqual(br.click(nr=0).get_full_url(), expected)
                self.assertEqual(br.click(name='b').get_full_url(), expected)

    def test_spaces_around_form_actions(self):
        for url, expected in [
                ('s', 'https://example.test/docs/s'),
                ('https://x.test/s', 'https://x.test/s'),
                ('/a b', 'https://example.test/a%20b'),
        ]:
            for space in (' %s', '%s ', '\n  %s\n  ', '&#1; %s &#31;'):
                with self.subTest(url=url, space=space):
                    br = self.browser(
                        '<form action="%s"><input type="submit" name="a" value="">'
                        '<input type="submit" name="b" value="" formaction="%s"></form>'
                        % (space % url, space % url))
                    br.select_form(nr=0)
                    self.assertEqual(
                        br.click(name='a').get_full_url(), expected + '?a=')
                    self.assertEqual(
                        br.click(name='b').get_full_url(), expected + '?b=')
        # an action of only spaces is not an empty one
        br = self.browser('<base href="/a/"><form action=" "></form>')
        self.assertEqual(self.form_actions(br), ['https://example.test/a/'])

    def test_empty_formaction_submits_to_document_url(self):
        for base in ('', '<base href="/a/">'):
            with self.subTest(base=base):
                br = self.browser(
                    base + '<form action="s"><input type="submit" name="b" '
                    'formaction=""><button name="c" formaction>c</button>'
                    '<button name="d">d</button></form>')
                br.select_form(nr=0)
                self.assertEqual(br.click(name='b').get_full_url(),
                                 self.document_url + '?b=Submit')
                self.assertEqual(br.click(name='c').get_full_url(),
                                 self.document_url + '?c=')
                self.assertEqual(
                    br.click(name='d').get_full_url(), br.form.action + '?d=')
                # controls that are not in a form
                br = self.browser(
                    base + '<input type="submit" name="b" formaction="">')
                self.assertEqual(
                    br.global_form().click(name='b').get_full_url(),
                    self.document_url + '?b=Submit')

    def test_backslashes_and_line_breaks_in_base(self):
        br = self.browser('<base href="\\a\n\\"><a href="c.html">c</a>')
        self.assertEqual(self.link_urls(br), ['https://example.test/a/c.html'])

    def test_backslashes_in_fragments_and_other_schemes_are_kept(self):
        br = self.browser(
            '<a href="#a\\b">x</a>'
            '<a href="javascript:f(\'a\\b\')">x</a>'
            '<a href="mailto:a\\b@example.test">x</a>')
        self.assertEqual(self.link_urls(br), [
            self.document_url + '#a%5Cb',
            "javascript:f('a%5Cb')", 'mailto:a%5Cb@example.test'])

    def test_extra_slashes_are_kept_in_file_urls(self):
        br = self.browser('<base href="file:///d/"><a href="\\\\\\e\\f">x</a>')
        self.assertEqual(self.link_urls(br), ['file:///e/f'])

    def test_backslashes_are_kept_with_a_base_of_another_scheme(self):
        br = self.browser('<base href="foo://x.test/d/"><a href="a\\b">x</a>')
        self.assertEqual(self.link_urls(br), ['foo://x.test/d/a%5Cb'])


class EncodingFinderTests(TestCase):

    def make_response(self, encodings):
        return mechanize._response.test_response(
            headers=[("Content-type", "text/html; charset=\"%s\"" % encoding)
                     for encoding in encodings])

    def test_known_encoding(self):
        encoding_finder = mechanize._html.EncodingFinder("default")
        response = self.make_response(["utf-8"])
        self.assertEqual(encoding_finder.encoding(response), "utf-8")

    def test_case_insensitive_parameter_name(self):
        encoding_finder = mechanize._html.EncodingFinder("default")
        response = mechanize._response.test_response(
            headers=[("Content-type", "Text/HTML; Charset=KOI8-R")])
        self.assertEqual(encoding_finder.encoding(response), "KOI8-R")

    def test_no_encoding(self):
        encoding_finder = mechanize._html.EncodingFinder("default")
        for ct in ("", " ", "text/html; charset", "text/html; charset="):
            response = mechanize._response.test_response(
                headers=[("Content-type", ct)])
            self.assertEqual(encoding_finder.encoding(response), "default")

    def test_unknown_encoding(self):
        encoding_finder = mechanize._html.EncodingFinder("default")
        response = self.make_response(["bogus"])
        self.assertEqual(encoding_finder.encoding(response), "default")

    def test_precedence(self):
        encoding_finder = mechanize._html.EncodingFinder("default")
        response = self.make_response(["latin-1", "utf-8"])
        self.assertEqual(encoding_finder.encoding(response), "latin-1")

    def test_fallback(self):
        encoding_finder = mechanize._html.EncodingFinder("default")
        response = self.make_response(["bogus", "utf-8"])
        self.assertEqual(encoding_finder.encoding(response), "utf-8")


class PageEncodingTests(TestCase):

    def browser(self, title, encoding, how):
        head = b''
        headers = [('Content-type', 'text/html')]
        if how == 'header':
            headers = [('Content-type', 'text/html; charset=' + encoding)]
        elif how == 'meta':
            head = b'<meta charset="%s">' % encoding.encode('ascii')
        br = mechanize.Browser()
        br.set_response(test_html_response(
            b'<html><head>' + head + b'<title>' + title + b'</title></head>'
            b'<body><a href="next">Next</a><form><input name="q"></form>'
            b'</body></html>', headers=headers, url='http://example.com/'))
        return br

    def test_larger_encodings(self):
        # browsers read the encodings on the left as those on the right
        for encoding, codec, title in (
                ('iso-8859-1', 'cp1252', u'\u201cyes\u201d \u2013 5 \u20ac'),
                ('us-ascii', 'cp1252', u'caf\xe9 \u201cok\u201d'),
                ('iso-8859-9', 'cp1254', u'\u201c\u0130stanbul\u201d'),
                ('tis-620', 'cp874', u'\u201c\u0e44\u0e17\u0e22\u201d'),
                ('gb2312', 'gbk', u'\u6731\u9555\u57fa'),
                ('shift_jis', 'cp932', u'\u9ad9\u5cf6\u5c4b \u2460'),
                ('euc-kr', 'cp949', u'\ud3b2\uc2dc'),
                ('big5', 'big5hkscs', u'\u5571')):
            for how in 'header', 'meta':
                with self.subTest(encoding=encoding, how=how):
                    br = self.browser(title.encode(codec), encoding, how)
                    self.assertEqual(br.title(), title)

    def test_python_names_in_header(self):
        # names that Python knows and browsers don't
        for name, codec, title in (
                ('CP874', 'cp874', u'\u0e44\u0e17'),
                ('CP932', 'cp932', u'\u65e5\u672c'),
                ('windows_1251', 'cp1251', u'\u0434\u0430'),
                ('EUC_JP', 'euc_jp', u'\u65e5\u672c'),
                ('ujis', 'euc_jp', u'\u65e5\u672c'),
                ('euckr', 'euc_kr', u'\ud55c\uad6d'),
                ('uhc', 'cp949', u'\ud55c\uad6d'),
                ('latin_1', 'cp1252', u'caf\xe9'),
                ('mac_roman', 'mac-roman', u'caf\xe9')):
            with self.subTest(name=name):
                br = self.browser(title.encode(codec), name, 'header')
                self.assertEqual(br.title(), title)

    def test_damaged_characters(self):
        # as in browsers, the rest of the page can still be read
        for encoding, damaged in (
                ('utf-8', b'\xff'),
                ('windows-1253', b'\xaa'),
                ('shift_jis', b'\xff'),
                ('euc-jp', b'\xff'),
                ('gb2312', b'\xff'),
                ('big5', b'\xff'),
                ('euc-kr', b'\xff'),
                # not known to browsers
                ('cp857', b'\xd5')):
            for how in 'header', 'meta':
                with self.subTest(encoding=encoding, how=how):
                    br = self.browser(b'Start ' + damaged + b' end',
                                      encoding, how)
                    self.assertTrue(br.title().startswith(u'Start '))
                    self.assertTrue(br.title().endswith(u' end'))
                    self.assertEqual([x.text for x in br.links()], ['Next'])
                    self.assertEqual(len(br.forms()), 1)

    def test_byte_order_mark_and_declaration(self):
        root = content_parser(
            b'\xef\xbb\xbf<meta charset="shift_jis"><title>\xc3\xa9</title>')
        self.assertEqual(get_title(root), u'\xe9')

    def test_byte_order_mark_and_transport_encoding(self):
        for codec in 'utf-8', 'utf-16-le', 'utf-16-be':
            data = u'\ufeff<title>\xe9</title>'.encode(codec)
            for encoding in 'utf-8', 'utf-16', 'iso-8859-1':
                with self.subTest(codec=codec, encoding=encoding):
                    root = content_parser(data, transport_encoding=encoding)
                    self.assertEqual(get_title(root), u'\xe9')

    def test_unusable_encoding_in_header(self):
        # as in browsers, the encoding that the page declares is used instead
        for encoding in ('foo', 'base64', 'hex', 'rot13', 'zip', 'idna',
                         'undefined'):
            with self.subTest(encoding=encoding):
                root = content_parser(
                    b'<meta charset="koi8-r"><title>\xc1</title>',
                    transport_encoding=encoding)
                self.assertEqual(get_title(root), u'\u0430')

    def test_damaged_character_in_undeclared_encoding(self):
        # html5-parser guesses the encoding from the first 50 KB
        text = u'\u65e5\u672c\u8a9e\u306e\u30da\u30fc\u30b8\u3067\u3059\u3002'
        br = self.browser(
            b'Title</title><p>' + (text * 5000).encode('euc-jp') +
            b'\xff</p><title>', '', None)
        self.assertEqual(br.title(), 'Title')
        self.assertEqual([x.text for x in br.links()], ['Next'])


class TitleTests(TestCase):

    def test_title_parsing(self):
        html = ("""\
<html><head>
<title> Title\n Test</title>
</head><body><p>Blah.<p></body></html>
""")
        self.assertEqual(get_title(content_parser(html)), 'Title Test')


class MiscTests(TestCase):

    def test_util_func(self):
        headers1 = str(test_html_response('').info())
        headers2 = str(test_html_response('').info())
        self.assertEqual(headers1, headers2)

    def test_link_parsing(self):

        def get_first_link_text(html):
            factory = Factory()
            response = test_html_response(html, url="http://example.com/")
            factory.set_response(response)
            return list(factory.links())[0].text

        html = ("""\
        <html><head><title>Title</title></head><body>
        <p><a href="http://example.com/">The  quick\tbrown fox jumps
        over the <i><b>lazy</b></i> dog </a>
        </body></html>
        """)
        self.assertEqual(
            get_first_link_text(html), u'The quick brown fox jumps over the lazy dog')

        html = ("""\
        <html><head><title>Title</title></head><body>
        <p><a href="http://example.com/"></a>
        </body></html>
        """)
        self.assertEqual(get_first_link_text(html), '')

        html = ("""\
        <html><head><title>Title</title></head><body>
        <p><iframe src="http://example.com/"></iframe>
        </body></html>
        """)
        self.assertEqual(get_first_link_text(html), '')

    def test_title_parsing(self):
        def get_title(html):
            factory = Factory()
            response = test_html_response(html)
            factory.set_response(response)
            return factory.title

        html = (b"""\
        <html><head>
        <title>T&gt;itle</title>
        </head><body><p>Blah.<p></body></html>
        """)
        self.assertEqual(get_title(html), u'T>itle')

        html = ("""\
        <html><head>
        <title>  Ti<script type="text/strange">alert("this is valid HTML -- yuck!")</script>
        tle &amp;&#38;
        </title>
        </head><body><p>Blah.<p></body></html>
        """)
        self.assertEqual(
            str(get_title(html)), 'Ti<script type="text/strange">alert("this is valid HTML -- yuck!")</script> tle &&')

        html = ("""\
        <html><head>
        <title>""")
        self.assertEqual(get_title(html), u'')


if __name__ == "__main__":
    import unittest
    unittest.main()
