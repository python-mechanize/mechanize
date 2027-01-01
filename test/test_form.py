#!/usr/bin/env python
# -*- coding: utf-8 -*-

# Copyright 2002-2005 John J. Lee <jjl@pobox.com>
# Copyright 2005 Gary Poster
# Copyright 2005 Zope Corporation
# Copyright 1998-2000 Gisle Aas.

import decimal
import os
import unittest
import warnings
import io
from functools import partial

import mechanize
import mechanize._form as _form
import mechanize._form_controls as _form_controls
import mechanize._testcase as _testcase
from mechanize import (AmbiguityError, ControlNotFoundError, ItemCountError,
                       ItemNotFoundError)
from mechanize._html import content_parser, find_declared_encoding
from mechanize._util import get1
from mechanize.polyglot import codepoint_to_chr

# XXX
# HTMLForm.set/get_value_by_label()
# Base control tests on ParseFile, so can use same tests for different form
#  implementations.
# HTMLForm.enctype
# XHTML

em_dash = codepoint_to_chr(0x2014)


def BytesIO(x=b''):
    if not isinstance(x, bytes):
        x = x.encode('utf-8')
    return io.BytesIO(x)


def hide_deprecations():
    warnings.filterwarnings('ignore', category=DeprecationWarning)


def reset_deprecations():
    warnings.filterwarnings('default', category=DeprecationWarning)


def raise_deprecations():
    try:
        registry = _form.__warningregistry__
    except AttributeError:
        pass
    else:
        registry.clear()
    warnings.filterwarnings('error', category=DeprecationWarning)


def compare_multipart(self, req, filename=''):
    boundary = dict(header_items(req))['Content-Type'].partition(
            ' ')[2].partition('=')[2]
    self.assertEqual(req.get_data().decode('ascii'), '''\
--{BOUNDARY}\r
Content-Disposition: form-data; name="data"; filename="{filename}"\r
Content-Type: application/octet-stream\r
\r
blah
baz
\r
--{BOUNDARY}\r
Content-Disposition: form-data; name="user"\r
\r
john\r
--{BOUNDARY}--\r
'''.format(filename=filename, BOUNDARY=boundary))


class DummyForm:
    def __init__(self):
        self._forms = []
        self._labels = []
        self._id_to_labels = {}
        self.backwards_compat = False
        self.controls = []

    def find_control(self, name, type):
        raise mechanize.ControlNotFoundError


def parse_file_ex(file,
                  base_uri,
                  select_default=False,
                  request_class=mechanize.Request,
                  encoding=None,
                  backwards_compat=False,
                  add_global=True):
    raw = file.read()
    root = content_parser(raw, transport_encoding=encoding)
    form_encoding = find_declared_encoding(root, raw) or encoding
    forms, global_form = _form.parse_forms(
        root,
        base_uri,
        select_default=select_default,
        request_class=request_class, encoding=form_encoding)
    if not add_global:
        return list(forms)
    return [global_form] + list(forms)


parse_file = partial(parse_file_ex, add_global=False)


def first_form(text, base_uri="http://example.com/"):
    return parse_file_ex(BytesIO(text), base_uri)[0]


class UnescapeTests(unittest.TestCase):  # {{{
    def test_unescape_parsing(self):
        file = BytesIO("""<form action="&amp;amp;&mdash;&#x2014;&#8212;">
<textarea name="name&amp;amp;&mdash;&#x2014;&#8212;">val&amp;amp;&mdash;\
&#x2014;&#8212;</textarea>
</form>
""")
        forms = parse_file(
            file,
            "http://localhost/",
            backwards_compat=False,
            encoding="utf-8")
        form = forms[0]
        test_string = "&amp;" + (em_dash * 3)
        self.assertEqual(form.action, "http://localhost/" + test_string)
        control = form.find_control(type="textarea", nr=0)
        self.assertEqual(control.value, "val" + test_string)
        self.assertEqual(control.name, "name" + test_string)

    def test_unescape_parsing_select(self):
        f = BytesIO("""\
<form>
<select name="a">
    <option>1&amp;amp;&mdash;&#x2014;&#8212;</option>
    <option value="2&amp;amp;&mdash;&#x2014;&#8212;">2&amp;amp;&mdash;&#x2014;\
&#8212;</option>
</select>
</form>
""")
        forms = parse_file_ex(f, "http://localhost/", encoding="utf-8")
        form = forms[1]
        test_string = "&amp;" + (em_dash * 3)
        control = form.find_control(nr=0)
        for ii in range(len(control.items)):
            item = control.items[ii]
            self.assertEqual(item.name, str(ii + 1) + test_string)
            # XXX label

    def test_unescape_parsing_data(self):
        file = BytesIO("""\
<form>
    <label for="foo">Blah &#x201d; &rdquo; blah</label>
    <input type="text" id="foo" name="foo">
</form>
""")
        # don't crash if we can't encode -- rather, leave entity ref intact
        forms = parse_file(
            file,
            "http://localhost/",
            backwards_compat=False,
            encoding="latin-1")
        label = forms[0].find_control(nr=0).get_labels()[0]
        self.assertEqual(
            label.text, b'Blah \xe2\x80\x9d \xe2\x80\x9d blah'.decode('utf-8'))


class LWPFormTests(unittest.TestCase):
    """The original tests from libwww-perl 5.64."""

    def testEmptyParse(self):
        forms = parse_file(
            BytesIO(""), "http://localhost", backwards_compat=False)
        self.assertTrue(len(forms) == 0)

    def _forms(self):
        file = BytesIO("""<form action="abc">

        <input name="firstname" value="Gisle">

        </form>

        """)
        return parse_file(file, "http://localhost/", backwards_compat=False)

    def testParse(self):
        forms = self._forms()
        self.assertTrue(len(forms) == 1)
        self.assertTrue(forms[0]["firstname"] == "Gisle")

    def testFillForm(self):
        forms = self._forms()
        form = forms[0]
        form["firstname"] = "Gisle Aas"
        req = form.click()

        def request_method(req):
            if req.has_data():
                return "POST"
            else:
                return "GET"

        self.assertTrue(request_method(req) == "GET")
        self.assertTrue(
            req.get_full_url() == "http://localhost/abc?firstname=Gisle+Aas")


class EncodingTests(unittest.TestCase):

    def _forms(self):
        file = BytesIO(
            b'<meta charset="iso-8859-1"><form method="POST">'
            b'<input name="name" value=""><input name="unicode" value=""></form>')
        return parse_file(file, "http://localhost/", backwards_compat=False)

    def testFillFormEncoding(self):
        forms = self._forms()
        form = forms[0]
        form["name"] = u"Räuber Hotzenplotz".encode('iso-8859-1')
        form["unicode"] = u"Räuber Hotzenplotz"
        req = form.click()
        self.assertEqual(req.get_data(), 'name={0}&unicode={0}'.format('R%E4uber+Hotzenplotz'))


def get_header(req, name):
    try:
        return req.get_header(name)
    except AttributeError:
        return req.headers[name]


def header_items(req):
    try:
        return req.header_items()
    except AttributeError:
        return list(req.headers.items())


class MockResponse:
    def __init__(self, f, url):
        self._file = f
        self._url = url

    def geturl(self):
        return self._url

    def __getattr__(self, name):
        return getattr(self._file, name)


# }}}


class ParseTests(unittest.TestCase):  # {{{
    def test_datalist_options_in_select(self):
        root = content_parser(b'<select><datalist></datalist></select>')
        if root.find('.//datalist') is None:
            self.skipTest('this html5lib drops <datalist> inside <select>')
        br = mechanize.Browser()
        br.set_html('''<form>
            <select name="a">
                <datalist><option>x</option></datalist><option>y</option>
            </select>
            <select name="b" multiple>
                <datalist><div><option selected>x</option></div></datalist>
                <option selected>y</option>
            </select>
            <select name="c"><datalist><option>x</option></datalist></select>
            <datalist><select name="d"><option>x</option></select></datalist>
        </form>''')
        br.select_form(nr=0)
        self.assertEqual(br.click_pairs(),
                         [('a', 'y'), ('b', 'y'), ('d', 'x')])
        self.assertEqual(
            [item.name for item in br.find_control('a').items], ['y'])

    def test_template_contents(self):
        br = mechanize.Browser()
        br.set_html('''
            <template><form id="sample"><input name="example"></form></template>
            <form id="order">
                <template><div><input name="qty" value="0"></div></template>
                <input name="qty" value="2">
            </form>''')
        self.assertEqual(len(list(br.forms())), 1)
        br.select_form(nr=0)
        self.assertEqual(br.click_pairs(), [('qty', '2')])

    def test_template_with_omitted_end_tags(self):
        root = content_parser(b'<template><li></template><input>')
        if root.find('.//template//input') is not None:
            self.skipTest('this html5lib cannot parse templates')
        br = mechanize.Browser()
        for contents in ('<li>row', '<p>row', '<dd>row', '<ul><li>row'):
            br.set_html('<form><template>%s</template><input name="a"></form>'
                        % contents)
            br.select_form(nr=0)
            self.assertEqual(br.click_pairs(), [('a', '')], contents)

    def test_declarative_shadow_root(self):
        br = mechanize.Browser()
        br.set_html('''
            <form id="f" action="/outer"><input name="outer" value="1">
              <div><template shadowrootmode="open">
                <input name="stray" value="2">
                <input name="other" value="3" form="f">
              </template></div>
            </form>
            <my-element><template shadowrootmode="CLOSED">
              <form id="f" action="/shadow">
                <label for="q">Query</label><input id="q" name="q" value="4">
              </form>
              <a href="/shadow-link">shadow</a>
            </template></my-element>
            <label for="q">Not this one</label>
            <ul><li><template shadowrootmode="open">
              <form action="/not-a-host"></form>
            </template></li></ul>
            <div><template shadowrootmode="open"></template>
              <template shadowrootmode="open">
                <form action="/second-root"></form></template></div>''')
        outer, shadow = br.forms()
        self.assertEqual(outer.click_pairs(), [('outer', '1')])
        self.assertEqual(shadow.click_pairs(), [('q', '4')])
        self.assertEqual(
            [x.text for x in shadow.find_control('q').get_labels()],
            ['Query'])
        self.assertEqual(
            [c.name for c in br.global_form().controls], ['stray', 'other'])
        self.assertEqual([x.url for x in br.links()], ['/shadow-link'])

    def test_unknown_control(self):
        f = BytesIO("""<form action="abc">
<input type="bogus">
<input>
</form>
""")
        base_uri = "http://localhost/"
        forms = parse_file(f, base_uri, backwards_compat=False)
        form = forms[0]
        for ctl in form.controls:
            self.assertTrue(isinstance(ctl, _form_controls.TextControl))

    def test_form_attribute(self):
        f = BytesIO(
            '''<form id="f"><input name="a"><input name="c" form="o"></form>
            <input name="b" form="f"></input>
            <form id="o"><input name="d"></form>''')
        forms = parse_file(f, 'http://example.com')
        self.assertEqual(len(forms), 2)
        f = forms[0]
        self.assertEqual(len(f.controls), 2)
        self.assertEqual([c.name for c in f.controls], 'a b'.split())
        f = forms[1]
        self.assertEqual(len(f.controls), 2)
        self.assertEqual([c.name for c in f.controls], 'c d'.split())

    def test_form_attribute_with_duplicate_ids(self):
        html = """
            <input name="external" form="order">
            <form id="order"></form>
            <form id="order"><input name="local"></form>
            <div id="other"></div>
            <form id="other"><input name="unowned" form="other"></form>
        """
        forms, global_form = _form.parse_forms(content_parser(html.encode('ascii')), 'http://example.com')
        self.assertEqual([[c.name for c in form.controls] for form in forms],
                         [['external'], ['local'], []])
        self.assertEqual([c.name for c in global_form.controls], ['unowned'])

    def test_form_attribute_without_form(self):
        # As in browsers, the enclosing form is not used when there is a form
        # attribute that does not name a form
        for value in ('missing', '', 'not-a-form'):
            html = """
                <p id="not-a-form"></p>
                <form>
                    <input name="a" form="%s">
                    <textarea name="b" form="%s"></textarea>
                    <select name="c" form="%s"><option>1</option></select>
                    <button name="d" form="%s"></button>
                </form>
            """ % ((value,) * 4)
            root = content_parser(html.encode('ascii'))
            forms, global_form = _form.parse_forms(root, 'http://example.com')
            self.assertEqual([c.name for c in forms[0].controls], [])
            self.assertEqual([c.name for c in global_form.controls],
                             ['a', 'b', 'c', 'd'])

    def test_select_form_attribute(self):
        forms = parse_file(BytesIO("""
            <form id="first">
                <select name="color" form="second">
                    <option>red</option>
                    <option selected>blue</option>
                </select>
            </form>
            <form id="second"></form>
            <select name="size" form="second"><option>large</option></select>
        """), 'http://example.com')
        self.assertEqual(forms[0].click_pairs(), [])
        self.assertEqual(forms[1].click_pairs(),
                         [('color', 'blue'), ('size', 'large')])

    def test_ParseFileEx(self):
        # empty "outer form" (where the "outer form" is the form consisting of
        # all controls outside of any form)
        f = BytesIO("""<form action="abc">
<input type="text"></input>
</form>
""")
        base_uri = "http://localhost/"
        forms = parse_file_ex(f, base_uri)
        outer = forms[0]
        self.assertEqual(len(forms), 2)
        self.assertEqual(outer.controls, [])
        self.assertEqual(outer.name, None)
        self.assertEqual(outer.action, base_uri)
        self.assertEqual(outer.method, "GET")
        self.assertEqual(outer.enctype, "application/x-www-form-urlencoded")
        self.assertEqual(outer.attrs, {})

        # non-empty outer form
        f = BytesIO("""
<input type="text" name="a"></input>
<form action="abc">
  <input type="text" name="b"></input>
</form>
<input type="text" name="c"></input>
<form action="abc">
  <input type="text" name="d"></input>
</form>
<input type="text" name="e"></input>
""")
        base_uri = "http://localhost/"
        forms = parse_file_ex(f, base_uri)
        outer = forms[0]
        self.assertEqual(len(forms), 3)
        self.assertEqual([c.name for c in outer.controls], ["a", "c", "e"])
        self.assertEqual(outer.name, None)
        self.assertEqual(outer.action, base_uri)
        self.assertEqual(outer.method, "GET")
        self.assertEqual(outer.enctype, "application/x-www-form-urlencoded")
        self.assertEqual(outer.attrs, {})

    def test_base_uri(self):
        # BASE element takes priority over document URI
        file = BytesIO("""<base HREF="http://example.com">
<form action="abc">
<input type="submit"></input>
</form>
""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        form = forms[0]
        self.assertEqual(form.action, "http://example.com/abc")

        file = BytesIO("""<form action="abc">
<input type="submit"></input>
</form>
""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        form = forms[0]
        self.assertTrue(form.action == "http://localhost/abc")

    def testTextarea(self):
        file = BytesIO("""<form action="abc&amp;amp;&mdash;d">

<input name="firstname" value="Gisle">
<textarea>blah, blah,
Rhubarb.

</textarea>

<textarea></textarea>

<textarea name="&quot;ta&quot;" id="foo&amp;amp;bar">Hello testers &amp;amp; \
users!</textarea>

</form>

""")
        forms = parse_file(
            file,
            "http://localhost/",
            backwards_compat=False,
            encoding="utf-8")
        self.assertTrue(len(forms) == 1)
        form = forms[0]
        self.assertTrue(form.name is None)
        self.assertEqual(form.action,
                         "http://localhost/abc&amp;" + em_dash + "d")
        control = form.find_control(type="textarea", nr=0)
        self.assertTrue(control.name is None)
        self.assertTrue(control.value == "blah, blah,\r\nRhubarb.\r\n\r\n")

        empty_control = form.find_control(type="textarea", nr=1)
        self.assertTrue(str(empty_control) == "<TextareaControl(<None>=)>")
        self.assertTrue(empty_control.value == "")

        entity_ctl = form.find_control(type="textarea", nr=2)
        self.assertEqual(entity_ctl.name, '"ta"')
        self.assertEqual(entity_ctl.attrs["id"], "foo&amp;bar")
        self.assertEqual(entity_ctl.value, "Hello testers &amp; users!")

    def testSelect(self):
        file = BytesIO("""<form action="abc">

<select name="foo">
 <option>Hello testers &amp; &blah; users!</option>
 <option></option><option></option>
</select>

</form>

""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        self.assertTrue(len(forms) == 1)
        form = forms[0]

        entity_ctl = form.find_control(type="select")
        self.assertTrue(entity_ctl.name == "foo")
        self.assertEqual(entity_ctl.value[0], "Hello testers & &blah; users!")

        hide_deprecations()
        opt = entity_ctl.get_item_attrs("Hello testers & &blah; users!")
        reset_deprecations()
        self.assertEqual(opt["value"], "Hello testers & &blah; users!")
        self.assertEqual(opt["label"], "Hello testers & &blah; users!")
        self.assertEqual(opt["contents"], "Hello testers & &blah; users!")

    def testButton(self):
        file = BytesIO("""<form action="abc" name="myform">

<input type="text" value="cow" name="moo">

<button name="b">blah, blah,
Rhubarb.</button>

<button type="reset" name="b2"></button>
<button type="button" name="b3"></button>

</form>

""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        form = forms[0]
        self.assertTrue(form.name == "myform")
        control = form.find_control(name="b")
        self.assertEqual(control.type, "submitbutton")
        self.assertTrue(control.value == "")
        self.assertTrue(form.find_control("b2").type == "resetbutton")
        self.assertTrue(form.find_control("b3").type == "buttonbutton")
        pairs = form.click_pairs()
        self.assertTrue(pairs == [("moo", "cow"), ("b", "")])

    def testEmptySelect(self):
        file = BytesIO("""<form action="abc">
<select name="foo"></select>

<select name="bar" multiple></select>

</form>
""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        form = forms[0]
        control0 = form.find_control(type="select", nr=0)
        control1 = form.find_control(type="select", nr=1)
        self.assertTrue(str(control0) == "<SelectControl(foo=[])>")
        self.assertTrue(str(control1) == "<SelectControl(bar=[])>")
        form.set_value([], "foo")
        self.assertRaises(ItemNotFoundError, form.set_value, ["oops"], "foo")
        self.assertTrue(form.click_pairs() == [])

# XXX figure out what to do in these sorts of cases
#     def badSelect(self):
#         # what objects should these generate, if any?
#         # what should happen on submission of these?
#         # what about similar checkboxes and radios?
# """<form action="abc" name="myform">

# <select multiple>
#  <option>1</option>
#  <option>2</option>
#  <option>3</option>
# </select>

# <select multiple>
#  <option>1</option>
#  <option>2</option>
#  <option>3</option>
# </select>

# </form>
# """

# """<form action="abc" name="myform">

# <select multiple>
#  <option>1</option>
#  <option>2</option>
#  <option>3</option>
#  <option>1</option>
#  <option>2</option>
#  <option>3</option>
# </select>

# </form>
# """
# <select name="foo">
#  <option>1</option>
#  <option>2</option>
#  <option>3</option>
# </select>

# <select name="foo" multiple>
#  <option>4</option>
#  <option>5</option>
#  <option>6</option>
# </select>
# """

# """<form action="abc" name="myform">

# <select>
#  <option>1</option>
#  <option>2</option>
#  <option>3</option>
# </select>

# <select>
#  <option>1</option>
#  <option>2</option>
#  <option>3</option>
# </select>

# </form>
# """

#     def testBadCheckbox(self):
#         # see comments above
#         # split checkbox -- is it one control, or two?

# """
# <html>

# <input type=checkbox name=foo value=bar>
# <input type=checkbox name=foo value=bar>

# <select>
#  <option>1</option>
#  <option>2</option>
# </select>

# <input type=checkbox name=foo value=baz>
# <input type=checkbox name=foo value=bar>

# </html>
# """

    def testUnnamedControl(self):
        file = BytesIO("""
<form action="./weird.html">

<input type="checkbox" value="foo"></input>

</form>
""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        form = forms[0]
        self.assertTrue(form.controls[0].name is None)

    def testNamelessListItems(self):
        # XXX SELECT
        # these controls have no item names
        file = BytesIO("""<form action="./weird.html">

<input type="checkbox" name="foo"></input>

<input type="radio" name="bar"></input>

<!--
<select name="baz">
  <option></option>
</select>

<select name="baz" multiple>
  <option></option>
</select>
-->

<input type="submit" name="submit">
</form>
""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        form = forms[0]
        hide_deprecations()
        self.assertTrue(form.possible_items("foo") == ["on"])
        self.assertTrue(form.possible_items("bar") == ["on"])
        reset_deprecations()
        # self.assert_(form.possible_items("baz") == [])
        self.assertTrue(form["foo"] == [])
        self.assertTrue(form["bar"] == [])
        # self.assert_(form["baz"] == [])
        form["foo"] = ["on"]
        form["bar"] = ["on"]
        pairs = form.click_pairs()
        self.assertEqual(
            pairs, [("foo", "on"), ("bar", "on"), ("submit", "Submit")])

    def testSingleSelectFixup(self):
        # HTML 4.01 section 17.6.1: single selection SELECT controls shouldn't
        # have > 1 item selected, but if they do, not more than one should end
        # up selected.
        # In fact, testing really obscure stuff here, which follows Firefox
        # 1.0.7 -- IE doesn't even support disabled OPTIONs.
        file = BytesIO("""<form action="./bad.html">

<select name="spam">
  <option selected>1</option>
  <option selected>2</option>
</select>

<select name="cow">
  <option selected>1</option>
  <option disabled selected>2</option>
</select>

<select name="moo">
  <option selected disabled>1</option>
  <option>2</option>
</select>

<select name="nnn">
  <option disabled>1</option>
  <option>2</option>
  <option>3</option>
</select>

</form>
""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        form = forms[0]
        # deselect all but last item if more than one were selected...
        spam = form.find_control("spam")
        self.assertEqual([ii.name for ii in spam.items if ii.selected], ["2"])
        # ...even if it's disabled
        cow = form.find_control("cow")
        self.assertEqual([ii.name for ii in cow.items if ii.selected], ["2"])
        # exactly one selected item is OK even if it's disabled
        moo = form.find_control("moo")
        self.assertEqual([ii.name for ii in moo.items if ii.selected], ["1"])
        # if nothing was selected choose the first non-disabled item
        moo = form.find_control("nnn")
        self.assertEqual([ii.name for ii in moo.items if ii.selected], ["2"])

    def testSingleSelectFixupDisabled(self):
        # Only the last selected item stays selected, also if an earlier one or
        # the whole control is disabled.
        file = BytesIO("""<form action="./bad.html">

<select name="country">
  <option value="" disabled selected>Please choose</option>
  <option>Chile</option>
  <option selected>India</option>
</select>

<select name="off" disabled>
  <option selected>1</option>
  <option selected>2</option>
</select>

<fieldset disabled>
<select name="fieldset">
  <option selected>1</option>
  <option selected>2</option>
</select>
</fieldset>

</form>
""")
        form = parse_file(file, "http://localhost/", backwards_compat=False)[0]
        for name, selected in [
                ("country", "India"), ("off", "2"), ("fieldset", "2")]:
            control = form.find_control(name)
            self.assertEqual(
                [ii.name for ii in control.items if ii.selected], [selected])
        self.assertEqual(form.click_pairs(), [("country", "India")])

    def testSingleSelectFixupReadonly(self):
        # A readonly control gets the same initial selection as any other
        file = BytesIO(b"""<form action="./bad.html">

<select name="none" readonly>
  <option>1</option>
  <option>2</option>
</select>

<select name="two" readonly>
  <option selected>1</option>
  <option selected>2</option>
</select>

</form>
""")
        form = parse_file(file, "http://localhost/", backwards_compat=False)[0]
        self.assertEqual(form.click_pairs(), [("none", "1"), ("two", "2")])

    def testOptionValueFromText(self):
        # https://html.spec.whatwg.org/multipage/form-elements.html#dom-option-text
        file = BytesIO(b"""<form action="abc">

<select name="city">
  <option value="no
 change">x</option>
  <option>
    New
    York
  </option>
  <option>San <!-- comment -->  Jose</option>
  <option>&nbsp;Bronx</option>
  <option>a<button>b</button><label>c</label><style>d</style>e<script>f</script></option>
</select>

</form>
""")
        form = parse_file(file, "http://localhost/", backwards_compat=False)[0]
        control = form.find_control("city")
        self.assertEqual(
            [ii.name for ii in control.items],
            [u"no\n change", u"New York", u"San Jose", u"\xa0Bronx", u"abcde"])
        self.assertEqual(
            [[label.text for label in ii.get_labels()] for ii in control.items],
            [["x"], ["New York"], ["San Jose"], ["Bronx"], ["abcde"]])
        form["city"] = ["New York"]
        self.assertEqual(form.click_pairs(), [("city", "New York")])

    def testSelectDefault(self):
        file = BytesIO("""<form action="abc" name="myform">

<select name="a" multiple>
 <option>1</option>
 <option>2</option>
 <option>3</option>
</select>

<select name="b">
 <option>1</option>
 <option>2</option>
 <option>3</option>
</select>

</form>

""")
        forms = parse_file(file, "http://localhost/", backwards_compat=False)
        form = forms[0]
        control = form.find_control("a")
        self.assertTrue(control.value == [])
        single_control = form.find_control("b")
        self.assertTrue(single_control.value == ["1"])

        file.seek(0)
        forms = parse_file(
            file,
            "http://localhost/",
            select_default=1,
            backwards_compat=False)
        form = forms[0]
        # select_default only affects *multiple* selection select controls
        control = form.find_control(type="select", nr=0)
        self.assertTrue(control.value == ["1"])
        single_control = form.find_control(type="select", nr=1)
        self.assertTrue(single_control.value == ["1"])

    def test_close_base_tag(self):
        # Benji York: a single newline immediately after a start tag is
        # stripped by browsers, but not one immediately before an end tag.
        # TEXTAREA content is converted to the DOS newline convention.
        forms = parse_file(
            BytesIO("<form><textarea>\n\nblah\n</textarea></form>"),
            "http://example.com/",
            backwards_compat=False, )
        ctl = forms[0].find_control(type="textarea")
        self.assertEqual(ctl.value, "\r\nblah\r\n")

    def test_embedded_newlines(self):
        # newlines that happen to be at the start of strings passed to the
        # parser's .handle_data() method must not be trimmed unless they also
        # follow immediately after a start tag
        forms = parse_file(
            BytesIO(
                "<form><textarea>\n\nspam&amp;\neggs\n</textarea></form>"),
            "http://example.com/",
            backwards_compat=False, )
        ctl = forms[0].find_control(type="textarea")
        self.assertEqual(ctl.value, "\r\nspam&\r\neggs\r\n")

    def test_double_select(self):
        # More than one SELECT control of the same name in a form never
        # represent a single control (unlike RADIO and CHECKBOX elements), so
        # don't merge them.
        forms = parse_file(
            BytesIO("""\
<form>
    <select name="a">
        <option>b</option>
        <option>c</option>
    </select>
    <select name="a">
        <option>d</option>
        <option>e</option>
    </select>
</form>
"""),
            "http://example.com/",
            backwards_compat=False, )
        form = forms[0]
        self.assertEqual(len(form.controls), 2)
        ctl = form.find_control(name="a", nr=0)
        self.assertEqual([item.name for item in ctl.items], ["b", "c"])
        ctl = form.find_control(name="a", nr=1)
        self.assertEqual([item.name for item in ctl.items], ["d", "e"])

    def test_global_select(self):
        # regression test: closing select and textarea tags should not be
        # ignored, causing a ParseError due to incorrect tag nesting

        parse_file_ex(
            BytesIO("""\
<select name="a">
    <option>b</option>
    <option>c</option>
</select>
<select name="a">
    <option>d</option>
    <option>e</option>
</select>
"""),
            "http://example.com/", )

        parse_file(
            BytesIO("""\
<textarea></textarea>
<textarea></textarea>
"""),
            "http://example.com/",
            backwards_compat=False, )

    def test_empty_document(self):
        forms = parse_file_ex(BytesIO(""), "http://example.com/")
        self.assertEqual(len(forms), 1)  # just the "global form"

    def test_missing_closing_body_tag(self):
        # Even if there is no closing form or body tag, the last form on the
        # page should be returned.
        forms = parse_file_ex(
            BytesIO('<form name="spam">'),
            "http://example.com/", )
        self.assertEqual(len(forms), 2)
        self.assertEqual(forms[1].name, "spam")


# }}}


class DisabledTests(unittest.TestCase):  # {{{
    def testOptgroup(self):
        file = BytesIO("""<form action="abc" name="myform">

<select name="foo" multiple>
 <option>1</option>
 <optgroup>
 <option>2</option>
 </optgroup>
 <option>3</option>
 <optgroup>
 <option>4</option>
 <option>5</option>
 <option>6</option>
 </optgroup>
 <optgroup disabled>
 <option selected>7</option>
 <option>8</option>
 </optgroup>
 <option>9</option>
 <optgroup disabled>
 <option>10</option>
 </optgroup>
</select>

<select name="bar">
 <option>1</option>
 <optgroup>
 <option>2</option>
 </optgroup>
 <option>3</option>
 <optgroup>
 <option>4</option>
 <option>5</option>
 <option>6</option>
 </optgroup>
 <optgroup disabled>
 <option selected>7</option>
 <option>8</option>
 </optgroup>
 <option>9</option>
 <optgroup disabled>
 <option>10</option>
 </optgroup>
</select>

</form>""")

        def get_control(name, file=file):
            file.seek(0)
            forms = parse_file(
                file, "http://localhost/", backwards_compat=False)
            form = forms[0]
            return form.find_control(name)

        # can't call item_disabled with no args
        control = get_control("foo")
        self.assertRaises(TypeError, control.get_item_disabled)

        hide_deprecations()
        control.set_item_disabled(True, "2")
        reset_deprecations()
        self.assertEqual(
            str(control),
            "<SelectControl(foo=[1, (2), 3, 4, 5, 6, (*7), (8), 9, (10)])>")

        # list controls only allow assignment to .value if no attempt is
        # made to set any disabled item...

        # ...multi selection
        control = get_control("foo")
        extra = []
        # disabled items are not part of the submitted value, so "7" not
        # included (they are not "successful":
        # http://www.w3.org/TR/REC-html40/interact/forms.html#successful-controls
        # ).  This behavior was confirmed in Firefox 1.0.4 at least.
        self.assertEqual(control.value, [] + extra)
        control.value = ["1"]
        self.assertEqual(control.value, ["1"])
        control = get_control("foo")
        self.assertRaises(AttributeError, setattr, control, 'value', ['8'])
        self.assertEqual(control.value, [] + extra)
        # even though 7 is set already, attempt to set it fails
        self.assertRaises(AttributeError, setattr, control, 'value', ['7'])
        control.value = ["1", "3"]
        self.assertEqual(control.value, ["1", "3"])
        control = get_control("foo")
        self.assertRaises(AttributeError, setattr, control, 'value',
                          ['1', '7'])
        self.assertEqual(control.value, [] + extra)
        # enable all items
        control.set_all_items_disabled(False)
        control.value = ['1', '7']
        self.assertEqual(control.value, ["1", "7"])

        control = get_control("foo")
        hide_deprecations()
        for name in 7, 8, 10:
            self.assertTrue(control.get_item_disabled(str(name)))
            # a disabled option is never "successful" (see above) so never
            # in value
            self.assertTrue(str(name) not in control.value)
            # a disabled option always is always upset if you try to set it
            self.assertRaises(AttributeError, control.set, True, str(name))
            self.assertTrue(str(name) not in control.value)
            self.assertRaises(AttributeError, control.set, False, str(name))
            self.assertTrue(str(name) not in control.value)
            self.assertRaises(AttributeError, control.toggle, str(name))
            self.assertTrue(str(name) not in control.value)

        control = get_control("foo")
        for name in 1, 2, 3, 4, 5, 6, 9:
            self.assertTrue(not control.get_item_disabled(str(name)))
            control.set(False, str(name))
            self.assertTrue(str(name) not in control.value)
            control.toggle(str(name))
            self.assertTrue(str(name) in control.value)
            control.set(True, str(name))
            self.assertTrue(str(name) in control.value)
            control.toggle(str(name))
            self.assertTrue(str(name) not in control.value)

        control = get_control("foo")
        self.assertTrue(control.get_item_disabled("7"))
        control.set_item_disabled(True, "7")
        self.assertTrue(control.get_item_disabled("7"))
        self.assertRaises(AttributeError, control.set, True, "7")
        control.set_item_disabled(False, "7")
        self.assertTrue(not control.get_item_disabled("7"))
        control.set(True, "7")
        control.set(False, "7")
        control.toggle("7")
        control.toggle("7")
        reset_deprecations()

        # ...single-selection
        control = get_control("bar")
        # 7 is selected but disabled
        value = []
        self.assertEqual(control.value, value)
        self.assertEqual([ii.name for ii in control.items if ii.selected],
                         ["7"])
        control.value = ["2"]

        control = get_control("bar")

        def assign_8(control=control):
            control.value = ["8"]

        self.assertRaises(AttributeError, assign_8)
        self.assertEqual(control.value, value)

        def assign_7(control=control):
            control.value = ["7"]

        self.assertRaises(AttributeError, assign_7)
        # enable all items
        control.set_all_items_disabled(False)
        assign_7()
        self.assertEqual(control.value, ['7'])

        control = get_control("bar")
        hide_deprecations()
        for name in 7, 8, 10:
            self.assertTrue(control.get_item_disabled(str(name)))
            # a disabled option is never "successful" (see above) so never
            # in value
            self.assertTrue(str(name) not in control.value)
            # a disabled option always is always upset if you try to set it
            self.assertRaises(AttributeError, control.set, True, str(name))
            self.assertTrue(str(name) not in control.value)
            self.assertRaises(AttributeError, control.set, False, str(name))
            self.assertTrue(str(name) not in control.value)
            self.assertRaises(AttributeError, control.toggle, str(name))
            self.assertTrue(str(name) not in control.value)

        control = get_control("bar")
        for name in 1, 2, 3, 4, 5, 6, 9:
            self.assertTrue(not control.get_item_disabled(str(name)))
            control.set(False, str(name))
            self.assertTrue(str(name) not in control.value)
            control.toggle(str(name))
            self.assertTrue(str(name) == control.value[0])
            control.set(True, str(name))
            self.assertTrue(str(name) == control.value[0])
            control.toggle(str(name))
            self.assertTrue(str(name) not in control.value)

        control = get_control("bar")
        self.assertTrue(control.get_item_disabled("7"))
        control.set_item_disabled(True, "7")
        self.assertTrue(control.get_item_disabled("7"))
        self.assertRaises(AttributeError, control.set, True, "7")
        self.assertEqual(control.value, value)
        control.set_item_disabled(False, "7")
        self.assertEqual(control.value, ["7"])
        self.assertTrue(not control.get_item_disabled("7"))
        control.set(True, "7")
        control.set(False, "7")
        control.toggle("7")
        control.toggle("7")

        # set_all_items_disabled
        for name in "foo", "bar":
            control = get_control(name)
            control.set_all_items_disabled(False)
            control.set(True, "7")
            control.set(True, "1")
            control.set_all_items_disabled(True)
            self.assertRaises(AttributeError, control.set, True, "7")
            self.assertRaises(AttributeError, control.set, True, "1")
        reset_deprecations()

# XXX single select

    def testDisabledSelect(self):
        for compat in [False, True]:
            self._testDisabledSelect(compat)

    def _testDisabledSelect(self, compat):
        file = BytesIO("""<form action="abc" name="myform">

<select name="foo" multiple>
 <option label="a">1</option>
 <option>2</option>
 <option>3</option>
</select>

<select name="bar" multiple>
 <option>1</option>
 <option disabled>2</option>
 <option>3</option>
</select>

<select name="baz" disabled multiple>
 <option>1</option>
 <option>2</option>
 <option>3</option>
</select>

<select name="spam" disabled multiple>
 <option>1</option>
 <option disabled>2</option>
 <option>3</option>
</select>

<!--This is disabled, but fixup still needs to select an option,
 rather than  raising AttributeError-->
<select name="blah" disabled>
 <option>1</option>
 <option>2</option>
 <option>3</option>
</select>

</form>
""")
        hide_deprecations()
        forms = parse_file(file, "http://localhost/", backwards_compat=compat)
        reset_deprecations()
        form = forms[0]
        for name, control_disabled, item_disabled in [
            ("foo", False, False), ("bar", False, True), ("baz", True, False),
            ("spam", True, True)
        ]:
            control = form.find_control(name)
            self.assertEqual(bool(control.disabled), control_disabled)
            hide_deprecations()
            item = control.get_item_attrs("2")
            reset_deprecations()
            self.assertEqual(bool('disabled' in item), item_disabled)

            def bad_assign(value, control=control):
                control.value = value

            hide_deprecations()
            if control_disabled:
                for name in "1", "2", "3":
                    self.assertRaises(AttributeError, control.set, True, name)
                    self.assertRaises(AttributeError, bad_assign, [name])
            elif item_disabled:
                self.assertRaises(AttributeError, control.set, True, "2")
                self.assertRaises(AttributeError, bad_assign, ["2"])
                for name in "1", "3":
                    control.set(True, name)
            else:
                control.value = ["1", "2", "3"]
            reset_deprecations()

        control = form.find_control("foo")
        # missing disabled arg
        hide_deprecations()
        self.assertRaises(TypeError, control.set_item_disabled, "1")
        # by_label
        self.assertTrue(not control.get_item_disabled("a", by_label=True))
        control.set_item_disabled(True, "a", by_label=True)
        self.assertTrue(control.get_item_disabled("a", by_label=True))
        reset_deprecations()

    def testDisabledRadio(self):
        for compat in False, True:
            self._testDisabledRadio(compat)

    def _testDisabledRadio(self, compat):
        file = BytesIO("""<form>
<input type="checkbox" name="foo" value="1" disabled></input>
<input type="checkbox" name="foo" value="2" disabled></input>
<input type="checkbox" name="foo" value="3" disabled></input>
</form>""")
        hide_deprecations()
        forms = parse_file(file, "http://localhost/", backwards_compat=compat)
        form = forms[0]
        control = form.find_control('foo')

        # since all items are disabled, .fixup() should not select
        # anything
        self.assertEqual(
            [item.name for item in control.items if item.selected],
            [], )
        reset_deprecations()

    def testDisabledCheckbox(self):
        for compat in False, True:
            self._testDisabledCheckbox(compat)

    def _testDisabledCheckbox(self, compat):
        file = BytesIO("""<form action="abc" name="myform">

<label><input type="checkbox" name="foo" value="1"></input> a</label>
<input type="checkbox" name="foo" value="2"></input>
<input type="checkbox" name="foo" value="3"></input>

<input type="checkbox" name="bar" value="1"></input>
<input type="checkbox" name="bar" value="2" disabled></input>
<input type="checkbox" name="bar" value="3"></input>

<input type="checkbox" name="baz" value="1" disabled></input>
<input type="checkbox" name="baz" value="2" disabled></input>
<input type="checkbox" name="baz" value="3" disabled></input>

</form>""")
        hide_deprecations()
        forms = parse_file(file, "http://localhost/", backwards_compat=compat)
        reset_deprecations()
        form = forms[0]
        for name, control_disabled, item_disabled in [("foo", False, False),
                                                      ("bar", False, True),
                                                      ("baz", False, True)]:
            control = form.find_control(name)
            self.assertTrue(bool(control.disabled) == control_disabled)
            hide_deprecations()
            item = control.get_item_attrs("2")
            self.assertTrue(bool('disabled' in item) == item_disabled)
            self.assertTrue(control.get_item_disabled("2") == item_disabled)

            def bad_assign(value, control=control):
                control.value = value

            if item_disabled:
                self.assertRaises(AttributeError, control.set, True, "2")
                self.assertRaises(AttributeError, bad_assign, ["2"])
                if not control.get_item_disabled("1"):
                    control.set(True, "1")
            else:
                control.value = ["1", "2", "3"]
            reset_deprecations()

        control = form.find_control("foo")
        hide_deprecations()
        control.set_item_disabled(False, "1")
        # missing disabled arg
        self.assertRaises(TypeError, control.set_item_disabled, "1")
        # by_label
        self.assertFalse(control.get_item_disabled('a', by_label=True))
        self.assertTrue(not control.get_item_disabled("1"))
        control.set_item_disabled(True, 'a', by_label=True)
        self.assertTrue(control.get_item_disabled("1"))
        reset_deprecations()

    def assert_pairs(self, html, expected):
        br = mechanize.Browser()
        br.set_html('<form>%s</form>' % html)
        br.select_form(nr=0)
        self.assertEqual(br.click_pairs(), expected)
        return br

    def test_disabled_fieldset(self):
        controls = '''
            <input name="text" value="1">
            <input type="checkbox" name="check" value="2" checked>
            <input type="radio" name="radio" value="3" checked>
            <textarea name="area">4</textarea>
            <select name="single"><option>5</option></select>
            <select name="multi" multiple><option selected>6</option></select>
            <div><button name="button" value="7">Go</button></div>'''
        self.assert_pairs('<fieldset>%s</fieldset>' % controls, [
            ('text', '1'), ('check', '2'), ('radio', '3'), ('area', '4'),
            ('single', '5'), ('multi', '6'), ('button', '7')])
        br = self.assert_pairs(
            '<fieldset disabled>%s</fieldset><input name="out" value="8">' %
            controls, [('out', '8')])
        for name in ('text', 'area', 'single', 'multi', 'button'):
            self.assertTrue(br.form.find_control(name).disabled)

    def test_disabled_select_default(self):
        options = '<option>1</option><option>2</option></select>'
        for html in ('<select name="s" disabled>' + options,
                     '<fieldset disabled><select name="s">' + options +
                     '</fieldset>'):
            br = self.assert_pairs(html, [])
            control = br.form.find_control('s')
            self.assertTrue(control.disabled)
            self.assertFalse(control.get_items()[0].disabled)
            self.assertRaises(ValueError, br.form.__setitem__, 's', ['2'])
            control.disabled = False
            self.assertEqual(br.click_pairs(), [('s', '1')])

    def test_list_box_default(self):
        # a select that shows more than one option has none selected by default
        html = '<select name="s" %s><option>1</option><option>2</option>%s'
        for size in ('size="2"', 'size="10"', 'size=" 4"', 'size="3px"'):
            br = self.assert_pairs(html % (size, '</select>'), [])
            br.form['s'] = ['2']
            self.assertEqual(br.click_pairs(), [('s', '2')])
            self.assert_pairs(
                html % (size, '<option selected>3</option></select>'),
                [('s', '3')])
        for size in ('', 'size="1"', 'size="01"', 'size="0"', 'size="-2"',
                     'size="x"', 'size=""', 'size'):
            self.assert_pairs(html % (size, '</select>'), [('s', '1')])
        # select_default selects the first enabled option of a list box
        form = parse_file(BytesIO(
            b'<form><select name="s" size="3"><option disabled>1'
            b'<option>2<option>3</select></form>'),
            'http://example.com/', select_default=True)[0]
        self.assertEqual(form.click_pairs(), [('s', '2')])

    def test_default_click_skips_disabled(self):
        disabled = '''<fieldset disabled>
            <button name="a" value="1" formaction="/a">A</button></fieldset>
            <input type="submit" name="b" value="2" formaction="/b" disabled>
            '''
        br = self.assert_pairs(
            disabled + '<input type="submit" name="c" value="3">',
            [('c', '3')])
        self.assertEqual(br.form.click().get_full_url(),
                         'http://example.com/?c=3')
        # An explicitly requested control is still used
        self.assertEqual(br.form.click(name='a').get_full_url(),
                         'http://example.com/a')
        br = self.assert_pairs(disabled, [])
        self.assertEqual(br.form.click().get_full_url(),
                         'http://example.com/')

    def test_disabled_fieldset_legend(self):
        # Only the first legend that is a direct child is exempt, even if it
        # is not the first child
        self.assert_pairs('''<fieldset disabled>
            <div><legend><input name="a" value="1"></legend></div>
            <legend><b><input name="b" value="2"></b>
                <input name="c" value="3" disabled>
                <select name="d"><option>4</option></select></legend>
            <legend><input name="e" value="5"></legend>
            </fieldset>''', [('b', '2'), ('d', '4')])

    def test_nested_disabled_fieldsets(self):
        # The legend of an inner fieldset does not escape a disabled ancestor
        for attr in '', 'disabled':
            self.assert_pairs('''<fieldset disabled><fieldset %s>
                <legend><input name="a" value="1"></legend>
                <input name="b" value="2"></fieldset></fieldset>
                <input name="c" value="3">''' % attr, [('c', '3')])
        # A disabled fieldset inside the exempt legend of another
        self.assert_pairs('''<fieldset disabled><legend>
            <input name="a" value="1">
            <fieldset disabled><legend><input name="b" value="2"></legend>
            <input name="c" value="3"></fieldset></legend>
            <input name="d" value="4"></fieldset>''',
                          [('a', '1'), ('b', '2')])


# }}}


class ControlTests(unittest.TestCase):  # {{{
    def testTextControl(self):
        attrs = {
            "type": "this is ignored",
            "name": "ath_Uname",
            "value": "",
            "maxlength": "20",
            "id": "foo"
        }
        c = _form_controls.TextControl("texT", "ath_Uname", attrs)
        c.fixup()
        self.assertTrue(c.type == "text")
        self.assertTrue(c.name == "ath_Uname")
        self.assertTrue(c.id == "foo")
        self.assertTrue(c.value == "")
        self.assertTrue(str(c) == "<TextControl(ath_Uname=)>")
        self.assertTrue(c.pairs() == [("ath_Uname", "")])

        def bad_assign(c=c):
            c.type = "sometype"

        self.assertRaises(AttributeError, bad_assign)
        self.assertTrue(c.type == "text")

        def bad_assign(c=c):
            c.name = "somename"

        self.assertRaises(AttributeError, bad_assign)
        self.assertTrue(c.name == "ath_Uname")
        c.value = "2"
        self.assertTrue(c.value == "2")

        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(c.value is None)

        self.assertTrue(c.pairs() == [])
        c.value = "2"  # reset value...
        self.assertTrue(str(c) == "<TextControl(ath_Uname=2)>")

        def bad_assign(c=c):
            c.value = ["foo"]

        self.assertRaises(TypeError, bad_assign)
        self.assertTrue(c.value == "2")
        self.assertTrue(not c.readonly)
        c.readonly = True

        def bad_assign(c=c):
            c.value = "foo"

        self.assertRaises(AttributeError, bad_assign)
        self.assertTrue(c.value == "2")
        c.disabled = True
        self.assertTrue(
            str(c) == "<TextControl(ath_Uname=2) (disabled, readonly)>")
        c.readonly = False
        self.assertTrue(str(c) == "<TextControl(ath_Uname=2) (disabled)>")
        self.assertRaises(AttributeError, bad_assign)
        self.assertTrue(c.value == "2")
        self.assertTrue(c.pairs() == [])
        c.disabled = False
        self.assertTrue(str(c) == "<TextControl(ath_Uname=2)>")

        self.assertTrue('maxlength' in c.attrs)
        for key in "name", "type", "value":
            self.assertIn(key, c.attrs)

        # initialisation of readonly and disabled attributes
        attrs["readonly"] = True
        c = _form_controls.TextControl("text", "ath_Uname", attrs)

        def bad_assign(c=c):
            c.value = "foo"

        self.assertRaises(AttributeError, bad_assign)
        del attrs["readonly"]
        attrs["disabled"] = True
        c = _form_controls.TextControl("text", "ath_Uname", attrs)

        def bad_assign(c=c):
            c.value = "foo"

        self.assertRaises(AttributeError, bad_assign)
        del attrs["disabled"]
        c = _form_controls.TextControl("hidden", "ath_Uname", attrs)
        self.assertTrue(c.readonly)

        def bad_assign(c=c):
            c.value = "foo"

        self.assertRaises(AttributeError, bad_assign)

    def testFileControl(self):
        c = _form_controls.FileControl("file", "test_file", {})
        fp = BytesIO()
        c.add_file(fp)
        fp2 = BytesIO()
        c.add_file(fp2, None, "fp2 file test")
        self.assertTrue(
            str(c) == '<FileControl(test_file=<Unnamed file>, fp2 file test)>')
        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(str(c) == '<FileControl(test_file=<No files added>)>')

    def testIgnoreControl(self):
        attrs = {"type": "this is ignored"}
        c = _form_controls.IgnoreControl("reset", None, attrs)
        self.assertTrue(c.type == "reset")
        self.assertTrue(c.value is None)
        self.assertTrue(str(c) == "<IgnoreControl(<None>=<None>)>")

        def set_value(value, c=c):
            c.value = value

        self.assertRaises(AttributeError, set_value, "foo")
        self.assertTrue(c.value is None)

        # this is correct, but silly; basically nothing should happen
        c.clear()
        self.assertTrue(c.value is None)

    def testSubmitControl(self):
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "value": "value_value",
            "img": "foo.gif"
        }
        c = _form_controls.SubmitControl("submit", "name_value", attrs)
        self.assertTrue(c.type == "submit")
        self.assertTrue(c.name == "name_value")
        self.assertTrue(c.value == "value_value")
        self.assertTrue(
            str(c) == "<SubmitControl(name_value=value_value) (readonly)>")

        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(c.value is None)
        c.value = "value_value"
        c.readonly = True

        def set_value(value, c=c):
            c.value = value

        self.assertRaises(TypeError, set_value, ["foo"])
        c.disabled = True
        self.assertRaises(AttributeError, set_value, "value_value")
        self.assertTrue(
            str(c) == "<SubmitControl(name_value=value_value) "
            "(disabled, readonly)>")
        c.disabled = False
        c.readonly = False
        set_value("value_value")
        self.assertTrue(str(c) == "<SubmitControl(name_value=value_value)>")
        c.readonly = True

        # click on button
        form = _form_controls.HTMLForm("http://foo.bar.com/")
        c.add_to_form(form)
        self.assertTrue(c.pairs() == [])
        pairs = c._click(form, (1, 1), "pairs")
        request = c._click(form, (1, 1), "request")
        data = c._click(form, (1, 1), "request_data")
        self.assertTrue(c.pairs() == [])
        self.assertTrue(pairs == [("name_value", "value_value")])
        self.assertEqual(
            request.get_full_url(),
            "http://foo.bar.com/?name_value=value_value")
        self.assertTrue(
            data == ("http://foo.bar.com/?name_value=value_value", None, []))
        c.disabled = True
        pairs = c._click(form, (1, 1), "pairs")
        request = c._click(form, (1, 1), "request")
        data = c._click(form, (1, 1), "request_data")
        self.assertTrue(pairs == [])
        # XXX not sure if should have '?' on end of this URL, or if it really
        # matters...
        self.assertTrue(request.get_full_url() == "http://foo.bar.com/")
        self.assertTrue(data == ("http://foo.bar.com/", None, []))
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            'disabled': 'disabled',
        }
        c = _form_controls.SubmitControl("submit", "name_value", attrs)
        self.assertEqual(c.value, '')

        # form override attributes
        form = _form_controls.HTMLForm("http://foo.bar.com/")
        attrs = {
            "name": "override",
            'formaction': 'http://override.net',
            'formmethod': 'POST',
            'formenctype': 'multipart/form-data',
            'value': 'v'
        }
        c = _form_controls.SubmitControl("submit", "override", attrs)
        c.add_to_form(form)
        req = form.click(name='override')
        self.assertEqual(req.get_full_url(), 'http://override.net')
        self.assertEqual(req.get_method(), 'POST')
        url, data, headers = form.click_request_data(name='override')
        self.assertIn('multipart/form-data', dict(headers)['Content-type'])

    def testImageControl(self):
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "img": "foo.gif"
        }
        c = _form_controls.ImageControl("image", "name_value", attrs, index=0)
        self.assertTrue(c.type == "image")
        self.assertTrue(c.name == "name_value")
        self.assertTrue(c.value == "")
        self.assertTrue(str(c) == "<ImageControl(name_value=)>")

        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(c.value is None)
        c.value = ""

        # click, at coordinate (0, 55), on image
        form = _form_controls.HTMLForm("http://foo.bar.com/")
        c.add_to_form(form)
        self.assertTrue(c.pairs() == [])
        request = c._click(form, (0, 55), "request")
        self.assertTrue(c.pairs() == [])
        self.assertEqual(
            request.get_full_url(),
            "http://foo.bar.com/?name_value.x=0&name_value.y=55")
        self.assertTrue(
            c._click(form, (0, 55), return_type="request_data") == (
                "http://foo.bar.com/?name_value.x=0&name_value.y=55", None,
                []))
        c.value = "blah"
        request = c._click(form, (0, 55), "request")
        self.assertEqual(request.get_full_url(), "http://foo.bar.com/?"
                         "name_value.x=0&name_value.y=55&name_value=blah")

        c.disabled = True
        self.assertEqual(c.value, "blah")
        self.assertTrue(str(c) == "<ImageControl(name_value=blah) (disabled)>")

        def set_value(value, c=c):
            c.value = value

        self.assertRaises(AttributeError, set_value, "blah")
        self.assertTrue(c._click(form, (1, 1), return_type="pairs") == [])
        c.readonly = True
        self.assertTrue(
            str(c) == "<ImageControl(name_value=blah) "
            "(disabled, readonly)>")
        self.assertRaises(AttributeError, set_value, "blah")
        self.assertTrue(c._click(form, (1, 1), return_type="pairs") == [])
        c.disabled = c.readonly = False
        self.assertTrue(
            c._click(form, (1, 1),
                     return_type="pairs") == [("name_value.x", "1"),
                                              ("name_value.y", "1"),
                                              ('name_value', 'blah')])

    def testCheckboxControl(self):
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "value": "value_value",
            "alt": "some string"
        }
        form = DummyForm()
        c = _form_controls.CheckboxControl("checkbox", "name_value", attrs)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(c.type == "checkbox")
        self.assertTrue(c.name == "name_value")
        self.assertTrue(c.value == [])
        hide_deprecations()
        self.assertTrue(c.possible_items() == ["value_value"])
        reset_deprecations()

        def set_type(c=c):
            c.type = "sometype"

        self.assertRaises(AttributeError, set_type)
        self.assertTrue(c.type == "checkbox")

        def set_name(c=c):
            c.name = "somename"

        self.assertRaises(AttributeError, set_name)
        self.assertTrue(c.name == "name_value")

        # construct larger list from length-1 lists
        c = _form_controls.CheckboxControl("checkbox", "name_value", attrs)
        attrs2 = attrs.copy()
        attrs2["value"] = "value_value2"
        c2 = _form_controls.CheckboxControl("checkbox", "name_value", attrs2)
        c2.add_to_form(form)
        c.merge_control(c2)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(
            str(c) == "<CheckboxControl("
            "name_value=[value_value, value_value2])>")
        hide_deprecations()
        self.assertTrue(c.possible_items() == ["value_value", "value_value2"])

        attrs = c.get_item_attrs("value_value")
        for key in "alt", "name", "value", "type":
            self.assertIn(key, attrs)
        self.assertRaises(ItemNotFoundError, c.get_item_attrs, "oops")
        reset_deprecations()

        def set_value(value, c=c):
            c.value = value

        c.value = ["value_value", "value_value2"]
        self.assertTrue(c.value == ["value_value", "value_value2"])
        c.value = ["value_value"]
        self.assertEqual(c.value, ["value_value"])
        self.assertRaises(ItemNotFoundError, set_value, ["oops"])
        self.assertRaises(TypeError, set_value, "value_value")
        c.value = ["value_value2"]
        self.assertTrue(c.value == ["value_value2"])
        hide_deprecations()
        c.toggle("value_value")
        self.assertTrue(c.value == ["value_value", "value_value2"])
        c.toggle("value_value2")
        reset_deprecations()
        self.assertTrue(c.value == ["value_value"])
        hide_deprecations()
        self.assertRaises(ItemNotFoundError, c.toggle, "oops")
        reset_deprecations()

        self.assertTrue(c.value == ["value_value"])
        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(c.value == [])

        # set
        hide_deprecations()
        c.set(True, "value_value")
        self.assertTrue(c.value == ["value_value"])
        c.set(True, "value_value2")
        self.assertTrue(c.value == ["value_value", "value_value2"])
        c.set(True, "value_value2")
        self.assertTrue(c.value == ["value_value", "value_value2"])
        c.set(False, "value_value2")
        self.assertTrue(c.value == ["value_value"])
        c.set(False, "value_value2")
        self.assertTrue(c.value == ["value_value"])
        self.assertRaises(ItemNotFoundError, c.set, True, "oops")
        self.assertRaises(TypeError, c.set, True, ["value_value"])
        self.assertRaises(ItemNotFoundError, c.set, False, "oops")
        self.assertRaises(TypeError, c.set, False, ["value_value"])
        reset_deprecations()

        self.assertTrue(
            str(c) == "<CheckboxControl("
            "name_value=[*value_value, value_value2])>")
        c.disabled = True
        self.assertRaises(AttributeError, set_value, ["value_value"])
        self.assertTrue(
            str(c) == "<CheckboxControl("
            "name_value=[*value_value, value_value2]) "
            "(disabled)>")
        self.assertTrue(c.value == ["value_value"])
        self.assertTrue(c.pairs() == [])
        c.readonly = True
        self.assertRaises(AttributeError, set_value, ["value_value"])
        self.assertTrue(
            str(c) == "<CheckboxControl("
            "name_value=[*value_value, value_value2]) "
            "(disabled, readonly)>")
        self.assertTrue(c.value == ["value_value"])
        self.assertTrue(c.pairs() == [])
        c.disabled = False
        self.assertTrue(
            str(c) == "<CheckboxControl("
            "name_value=[*value_value, value_value2]) "
            "(readonly)>")
        self.assertRaises(AttributeError, set_value, ["value_value"])
        self.assertTrue(c.value == ["value_value"])
        self.assertTrue(c.pairs() == [("name_value", "value_value")])
        c.readonly = False
        c.value = []
        self.assertTrue(c.value == [])

    def testSelectControlMultiple(self):
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "value": "value_value",
            "alt": "some string",
            "label": "contents_value",
            "contents": "contents_value",
            "__select": {
                "type": "this is ignored",
                "name": "select_name",
                "multiple": "",
                "alt": "alt_text"
            }
        }
        form = DummyForm()
        # with Netscape / IE default selection...
        c = _form_controls.SelectControl("select", "select_name", attrs)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(c.type == "select")
        self.assertTrue(c.name == "select_name")
        self.assertTrue(c.value == [])
        hide_deprecations()
        self.assertTrue(c.possible_items() == ["value_value"])
        reset_deprecations()
        self.assertIn('name', c.attrs)
        self.assertIn('type', c.attrs)
        self.assertTrue(c.attrs["alt"] == "alt_text")
        # ... and with RFC 1866 default selection
        c = _form_controls.SelectControl(
            "select", "select_name", attrs, select_default=True)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(c.value == ["value_value"])

        # construct larger list from length-1 lists
        c = _form_controls.SelectControl("select", "select_name", attrs)
        attrs2 = attrs.copy()
        attrs2["value"] = "value_value2"
        c2 = _form_controls.SelectControl("select", "select_name", attrs2)
        c2.add_to_form(form)
        c.merge_control(c2)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(
            str(c) == "<SelectControl("
            "select_name=[value_value, value_value2])>")
        hide_deprecations()
        self.assertTrue(c.possible_items() == ["value_value", "value_value2"])

        # get_item_attrs
        attrs3 = c.get_item_attrs("value_value")
        reset_deprecations()
        self.assertIn('alt', attrs3)
        self.assertNotIn('multiple', attrs3)
        # HTML attributes dictionary should have been copied by ListControl
        # constructor.
        attrs["new_attr"] = "new"
        attrs2["new_attr2"] = "new2"
        for key in ("new_attr", "new_attr2"):
            self.assertNotIn(key, attrs3)
        hide_deprecations()
        self.assertRaises(ItemNotFoundError, c.get_item_attrs, "oops")
        reset_deprecations()

        c.value = ["value_value", "value_value2"]
        self.assertTrue(c.value == ["value_value", "value_value2"])
        c.value = ["value_value"]
        self.assertEqual(c.value, ["value_value"])

        def set_value(value, c=c):
            c.value = value

        self.assertRaises(ItemNotFoundError, set_value, ["oops"])
        self.assertRaises(TypeError, set_value, "value_value")
        self.assertRaises(TypeError, set_value, None)
        c.value = ["value_value2"]
        self.assertTrue(c.value == ["value_value2"])
        hide_deprecations()
        c.toggle("value_value")
        self.assertTrue(c.value == ["value_value", "value_value2"])
        c.toggle("value_value2")
        self.assertTrue(c.value == ["value_value"])
        self.assertRaises(ItemNotFoundError, c.toggle, "oops")
        self.assertTrue(c.value == ["value_value"])
        reset_deprecations()

        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(c.value == [])

        # test ordering of items
        c.value = ["value_value2", "value_value"]
        self.assertTrue(c.value == ["value_value", "value_value2"])
        # set
        hide_deprecations()
        c.set(True, "value_value")
        self.assertTrue(c.value == ["value_value", "value_value2"])
        c.set(True, "value_value2")
        self.assertTrue(c.value == ["value_value", "value_value2"])
        c.set(False, "value_value")
        self.assertTrue(c.value == ["value_value2"])
        c.set(False, "value_value")
        self.assertTrue(c.value == ["value_value2"])
        self.assertRaises(ItemNotFoundError, c.set, True, "oops")
        self.assertRaises(TypeError, c.set, True, ["value_value"])
        self.assertRaises(ItemNotFoundError, c.set, False, "oops")
        self.assertRaises(TypeError, c.set, False, ["value_value"])
        reset_deprecations()
        c.value = []
        self.assertTrue(c.value == [])

    def testSelectControlMultiple_label(self):
        #         <SELECT name=year>
        #          <OPTION value=0 label="2002">current year</OPTION>
        #          <OPTION value=1>2001</OPTION>
        #          <OPTION>2000</OPTION>
        #         </SELECT>
        attrs = {
            "type": "ignored",
            "name": "year",
            "value": "0",
            "label": "2002",
            "contents": "current year",
            "__select": {
                "type": "this is ignored",
                "name": "select_name",
                "multiple": ""
            }
        }
        attrs2 = {
            "type": "ignored",
            "name": "year",
            "value": "1",
            "label": "2001",  # label defaults to contents
            "contents": "2001",
            "__select": {
                "type": "this is ignored",
                "name": "select_name",
                "multiple": ""
            }
        }
        attrs3 = {
            "type": "ignored",
            "name": "year",
            "value": "2000",  # value defaults to contents
            "label": "2000",  # label defaults to contents
            "contents": "2000",
            "__select": {
                "type": "this is ignored",
                "name": "select_name",
                "multiple": ""
            }
        }
        c = _form_controls.SelectControl("select", "select_name", attrs)
        c2 = _form_controls.SelectControl("select", "select_name", attrs2)
        c3 = _form_controls.SelectControl("select", "select_name", attrs3)
        form = DummyForm()
        c.merge_control(c2)
        c.merge_control(c3)
        c.add_to_form(form)
        c.fixup()

        hide_deprecations()
        self.assertTrue(c.possible_items() == ["0", "1", "2000"])
        self.assertTrue(
            c.possible_items(by_label=True) == ["2002", "2001", "2000"])

        self.assertTrue(c.value == [])
        c.toggle("2002", by_label=True)
        self.assertTrue(c.value == ["0"])
        c.toggle("0")
        self.assertTrue(c.value == [])
        c.toggle("0")
        self.assertTrue(c.value == ["0"])
        self.assertTrue(c.get_value_by_label() == ["2002"])
        c.toggle("2002", by_label=True)
        self.assertRaises(ItemNotFoundError, c.toggle, "blah", by_label=True)
        self.assertTrue(c.value == [])
        c.toggle("2000")
        reset_deprecations()
        self.assertTrue(c.value == ["2000"])
        self.assertTrue(c.get_value_by_label() == ["2000"])

        def set_value(value, c=c):
            c.value = value

        self.assertRaises(ItemNotFoundError, set_value, ["2002"])
        self.assertRaises(TypeError, set_value, "1")
        self.assertRaises(TypeError, set_value, None)
        self.assertTrue(c.value == ["2000"])
        c.value = ["0"]
        self.assertEqual(c.value, ["0"])
        c.value = []
        self.assertRaises(TypeError, c.set_value_by_label, "2002")
        c.set_value_by_label(["2002"])
        self.assertTrue(c.value == ["0"])
        self.assertTrue(c.get_value_by_label() == ["2002"])
        c.set_value_by_label(["2000"])
        self.assertTrue(c.value == ["2000"])
        self.assertTrue(c.get_value_by_label() == ["2000"])
        c.set_value_by_label(["2000", "2002"])
        self.assertTrue(c.value == ["0", "2000"])
        self.assertTrue(c.get_value_by_label() == ["2002", "2000"])

        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(c.value == [])

        c.set_value_by_label(["2000", "2002"])
        hide_deprecations()
        c.set(False, "2002", by_label=True)
        self.assertTrue(c.get_value_by_label() == c.value == ["2000"])
        c.set(False, "2002", by_label=True)
        self.assertTrue(c.get_value_by_label() == c.value == ["2000"])
        c.set(True, "2002", by_label=True)
        self.assertTrue(c.get_value_by_label() == ["2002", "2000"])
        self.assertTrue(c.value == ["0", "2000"])
        c.set(False, "2000", by_label=True)
        self.assertTrue(c.get_value_by_label() == ["2002"])
        self.assertTrue(c.value == ["0"])
        c.set(True, "2001", by_label=True)
        self.assertTrue(c.get_value_by_label() == ["2002", "2001"])
        self.assertTrue(c.value == ["0", "1"])
        self.assertRaises(
            ItemNotFoundError, c.set, True, "blah", by_label=True)
        self.assertRaises(
            ItemNotFoundError, c.set, False, "blah", by_label=True)
        reset_deprecations()

    def testSelectControlSingle_label(self):
        #         <SELECT name=year>
        #          <OPTION value=0 label="2002">current year</OPTION>
        #          <OPTION value=1>2001</OPTION>
        #          <OPTION>2000</OPTION>
        #         </SELECT>
        attrs = {
            "type": "ignored",
            "name": "year",
            "value": "0",
            "label": "2002",
            "contents": "current year",
            "__select": {
                "type": "this is ignored",
                "name": "select_name"
            }
        }
        attrs2 = {
            "type": "ignored",
            "name": "year",
            "value": "1",
            "label": "2001",  # label defaults to contents
            "contents": "2001",
            "__select": {
                "type": "this is ignored",
                "name": "select_name"
            }
        }
        attrs3 = {
            "type": "ignored",
            "name": "year",
            "value": "2000",  # value defaults to contents
            "label": "2000",  # label defaults to contents
            "contents": "2000",
            "__select": {
                "type": "this is ignored",
                "name": "select_name"
            }
        }
        c = _form_controls.SelectControl("select", "select_name", attrs)
        c2 = _form_controls.SelectControl("select", "select_name", attrs2)
        c3 = _form_controls.SelectControl("select", "select_name", attrs3)
        form = DummyForm()
        c.merge_control(c2)
        c.merge_control(c3)
        c.add_to_form(form)
        c.fixup()

        hide_deprecations()
        self.assertTrue(c.possible_items() == ["0", "1", "2000"])
        self.assertTrue(
            c.possible_items(by_label=True) == ["2002", "2001", "2000"])
        reset_deprecations()

        def set_value(value, c=c):
            c.value = value

        self.assertRaises(ItemNotFoundError, set_value, ["2002"])
        self.assertRaises(TypeError, set_value, "1")
        self.assertRaises(TypeError, set_value, None)
        self.assertTrue(c.value == ["0"])
        c.value = []
        self.assertTrue(c.value == [])
        c.value = ["0"]
        self.assertTrue(c.value == ["0"])

        c.value = []
        self.assertRaises(TypeError, c.set_value_by_label, "2002")
        self.assertRaises(ItemCountError, c.set_value_by_label,
                          ["2000", "2001"])
        self.assertRaises(ItemNotFoundError, c.set_value_by_label, ["foo"])
        c.set_value_by_label(["2002"])
        self.assertTrue(c.value == ["0"])
        self.assertTrue(c.get_value_by_label() == ["2002"])
        c.set_value_by_label(["2000"])
        self.assertTrue(c.value == ["2000"])
        self.assertTrue(c.get_value_by_label() == ["2000"])

        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(c.value == [])

    def testSelectControlSingle(self):
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "value": "value_value",
            "label": "contents_value",
            "contents": "contents_value",
            "__select": {
                "type": "this is ignored",
                "name": "select_name",
                "alt": "alt_text"
            }
        }
        # Netscape and IE behaviour...
        c = _form_controls.SelectControl("select", "select_name", attrs)
        form = DummyForm()
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(c.type == "select")
        self.assertTrue(c.name == "select_name")
        self.assertTrue(c.value == ["value_value"])
        hide_deprecations()
        self.assertTrue(c.possible_items() == ["value_value"])
        reset_deprecations()
        self.assertIn('name', c.attrs)
        self.assertIn('type', c.attrs)
        self.assertTrue(c.attrs["alt"] == "alt_text")
        # ...and RFC 1866 behaviour are identical (unlike multiple SELECT).
        c = _form_controls.SelectControl(
            "select", "select_name", attrs, select_default=1)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(c.value == ["value_value"])

        # construct larger list from length-1 lists
        c = _form_controls.SelectControl("select", "select_name", attrs)
        attrs2 = attrs.copy()
        attrs2["value"] = "value_value2"
        c2 = _form_controls.SelectControl("select", "select_name", attrs2)
        c.merge_control(c2)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(
            str(c) == "<SelectControl("
            "select_name=[*value_value, value_value2])>")
        c.value = []
        self.assertTrue(c.value == [])
        self.assertTrue(
            str(c) == "<SelectControl("
            "select_name=[value_value, value_value2])>")
        c.value = ["value_value"]
        self.assertTrue(c.value == ["value_value"])
        self.assertTrue(
            str(c) == "<SelectControl("
            "select_name=[*value_value, value_value2])>")
        hide_deprecations()
        self.assertTrue(c.possible_items() == ["value_value", "value_value2"])
        reset_deprecations()

        def set_value(value, c=c):
            c.value = value

        self.assertRaises(ItemCountError, set_value,
                          ["value_value", "value_value2"])
        self.assertRaises(TypeError, set_value, "value_value")
        self.assertRaises(TypeError, set_value, None)
        c.value = ["value_value2"]
        self.assertTrue(c.value == ["value_value2"])
        c.value = ["value_value"]
        self.assertTrue(c.value == ["value_value"])
        self.assertRaises(ItemNotFoundError, set_value, ["oops"])
        self.assertTrue(c.value == ["value_value"])
        hide_deprecations()
        c.toggle("value_value")
        self.assertRaises(ItemNotFoundError, c.toggle, "oops")
        self.assertRaises(TypeError, c.toggle, ["oops"])
        reset_deprecations()
        self.assertTrue(c.value == [])
        c.value = ["value_value"]
        self.assertTrue(c.value == ["value_value"])
        # nothing selected is allowed
        c.value = []
        self.assertTrue(c.value == [])

        hide_deprecations()
        c.set(True, "value_value")
        self.assertTrue(c.value == ["value_value"])
        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertTrue(c.value == [])

        # set
        c.set(True, "value_value")
        self.assertTrue(c.value == ["value_value"])
        c.set(True, "value_value")
        self.assertTrue(c.value == ["value_value"])
        c.set(True, "value_value2")
        self.assertTrue(c.value == ["value_value2"])
        c.set(False, "value_value")
        self.assertTrue("value_value2")
        c.set(False, "value_value2")
        self.assertTrue(c.value == [])
        c.set(False, "value_value2")
        self.assertTrue(c.value == [])
        self.assertRaises(ItemNotFoundError, c.set, True, "oops")
        self.assertRaises(TypeError, c.set, True, ["value_value"])
        self.assertRaises(ItemNotFoundError, c.set, False, "oops")
        self.assertRaises(TypeError, c.set, False, ["value_value"])
        reset_deprecations()

    def testRadioControl(self):
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "value": "value_value",
            "id": "blah"
        }
        # Netscape and IE behaviour...
        c = _form_controls.RadioControl("radio", "name_value", attrs)
        form = DummyForm()
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(c.type == "radio")
        self.assertTrue(c.name == "name_value")
        self.assertTrue(c.id == "blah")
        self.assertTrue(c.value == [])
        hide_deprecations()
        self.assertTrue(c.possible_items() == ["value_value"])
        reset_deprecations()
        # ...and RFC 1866 behaviour
        c = _form_controls.RadioControl(
            "radio", "name_value", attrs, select_default=True)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(c.value == ["value_value"])

        # construct larger list from length-1 lists
        c = _form_controls.RadioControl(
            "radio", "name_value", attrs, select_default=True)
        attrs2 = attrs.copy()
        attrs2["value"] = "value_value2"
        c2 = _form_controls.RadioControl(
            "radio", "name_value", attrs2, select_default=True)
        c.merge_control(c2)
        c.add_to_form(form)
        c.fixup()
        self.assertTrue(
            str(c) == "<RadioControl("
            "name_value=[*value_value, value_value2])>")
        hide_deprecations()
        self.assertTrue(c.possible_items() == ["value_value", "value_value2"])
        reset_deprecations()

        def set_value(value, c=c):
            c.value = value

        self.assertRaises(ItemCountError, set_value,
                          ["value_value", "value_value2"])
        self.assertRaises(TypeError, set_value, "value_value")
        self.assertEqual(c.value, ["value_value"])
        c.value = ["value_value2"]
        self.assertEqual(c.value, ["value_value2"])
        c.value = ["value_value"]
        self.assertEqual(c.value, ["value_value"])
        self.assertRaises(ItemNotFoundError, set_value, ["oops"])
        self.assertEqual(c.value, ["value_value"])
        hide_deprecations()
        c.toggle("value_value")
        self.assertEqual(c.value, [])
        c.toggle("value_value")
        self.assertEqual(c.value, ["value_value"])
        self.assertRaises(TypeError, c.toggle, ["value_value"])
        self.assertEqual(c.value, ["value_value"])
        # nothing selected is allowed
        c.value = []
        self.assertEqual(c.value, [])

        c.set(True, "value_value")
        reset_deprecations()
        self.assertEqual(c.value, ["value_value"])
        c.readonly = True
        self.assertRaises(AttributeError, c.clear)
        c.readonly = False
        c.clear()
        self.assertEqual(c.value, [])

        # set
        hide_deprecations()
        c.set(True, "value_value")
        self.assertEqual(c.value, ["value_value"])
        c.set(True, "value_value")
        self.assertEqual(c.value, ["value_value"])
        c.set(True, "value_value2")
        self.assertEqual(c.value, ["value_value2"])
        c.set(False, "value_value")
        self.assertTrue("value_value2")
        c.set(False, "value_value2")
        self.assertEqual(c.value, [])
        c.set(False, "value_value2")
        self.assertEqual(c.value, [])
        self.assertRaises(ItemNotFoundError, c.set, True, "oops")
        self.assertRaises(TypeError, c.set, True, ["value_value"])
        self.assertRaises(ItemNotFoundError, c.set, False, "oops")
        self.assertRaises(TypeError, c.set, False, ["value_value"])
        reset_deprecations()

        # tests for multiple identical values

        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "value": "value_value",
            "id": "name_value_1"
        }
        c1 = _form_controls.RadioControl("radio", "name_value", attrs)
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "value": "value_value",
            "id": "name_value_2",
            "checked": "checked"
        }
        c2 = _form_controls.RadioControl("radio", "name_value", attrs)
        attrs = {
            "type": "this is ignored",
            "name": "name_value",
            "value": "another_value",
            "id": "name_value_3",
            "__label": "Third Option"
        }
        c3 = _form_controls.RadioControl("radio", "name_value", attrs)
        form = DummyForm()
        c1.merge_control(c2)
        c1.merge_control(c3)
        c1.add_to_form(form)
        c1.fixup()
        self.assertEqual(c1.value, ['value_value'])
        hide_deprecations()
        self.assertEqual(c1.possible_items(),
                         ['value_value', 'value_value', 'another_value'])
        reset_deprecations()
        self.assertEqual(c1.value, ['value_value'])
        self.assertFalse(c1.items[0].selected)
        self.assertTrue(c1.items[1].selected)
        self.assertFalse(c1.items[2].selected)
        c1.value = ['value_value']  # should be no change
        self.assertTrue(c1.items[1].selected)
        self.assertEqual(c1.value, ['value_value'])
        c1.value = ['another_value']
        self.assertTrue(c1.items[2].selected)
        self.assertEqual(c1.value, ['another_value'])
        c1.value = ['value_value']
        self.assertTrue(c1.items[0].selected)
        self.assertEqual(c1.value, ['value_value'])

        # id labels
        form._id_to_labels['name_value_1'] = [
            _form_controls.Label('First Option', 'name_value_1')
        ]
        form._id_to_labels['name_value_2'] = [
            _form_controls.Label('Second Option', 'name_value_2')
        ]
        form._id_to_labels['name_value_3'] = [
            _form_controls.Label('Last Option', 'name_value_3')
        ]  # notice __label above
        self.assertEqual([lbl.text for lbl in c1.items[0].get_labels()],
                         ['First Option'])
        self.assertEqual([lbl.text for lbl in c1.items[1].get_labels()],
                         ['Second Option'])
        self.assertEqual([lbl.text for lbl in c1.items[2].get_labels()],
                         ['Third Option', 'Last Option'])
        self.assertEqual(c1.get_value_by_label(), ['First Option'])
        c1.set_value_by_label(['Second Option'])
        self.assertEqual(c1.get_value_by_label(), ['Second Option'])
        self.assertEqual(c1.value, ['value_value'])
        c1.set_value_by_label(['Third Option'])
        self.assertEqual(c1.get_value_by_label(), ['Third Option'])
        self.assertEqual(c1.value, ['another_value'])
        c1.items[1].selected = True
        self.assertEqual(c1.get_value_by_label(), ['Second Option'])
        self.assertEqual(c1.value, ['value_value'])
        c1.set_value_by_label(['Last Option'])  # by second label
        self.assertEqual(c1.get_value_by_label(), ['Third Option'])
        self.assertEqual(c1.value, ['another_value'])
        c1.set_value_by_label(['irst'])  # by substring
        self.assertEqual(c1.get_value_by_label(), ['First Option'])


# }}}


class FormTests(unittest.TestCase):  # {{{

    base_uri = "http://auth.athensams.net/"

    def _get_test_file(self, filename):
        this_dir = os.path.dirname(os.path.abspath(__file__))
        path = os.path.join(this_dir, "test_form_data", filename)
        return open(path)

    def test_find_control(self):
        f = BytesIO("""\
<form>
    <label for="form.title"> Book Title </label></td>
    <input type="text" id="form.title" name="form.title"
        value="The Grapes of Wrath" />

    <label for="form.quality">Book Quality</label></td>
    <select id="form.quality" name="form.country">
        <option>Good</option>
        <option>Bad</option>
    </select>

    <label><input type="checkbox" id="form.genre.western" name="form.genre"
        value="western" /> Western</label>
    <label><input type="checkbox" id="form.genre.horror" name="form.genre"
        value="horror" /> Horror</label>

    <label for="form.password">Password</label>
    <input type="password" id="pswd1" name="password" value="123" />
    <input type="password" id="pswd2" name="password" value="123" />
</form>
""")
        form = parse_file(f, "http://example.com/", backwards_compat=False)[0]
        fc = form.find_control

        self.assertEqual(fc("form.title").id, "form.title")
        self.assertEqual(fc("form.title", nr=0).id, "form.title")
        self.assertRaises(AmbiguityError, fc, "password")
        self.assertEqual(fc("password", id="pswd2").id, "pswd2")
        self.assertEqual(fc("password", nr=0).id, "pswd1")
        self.assertRaises(ControlNotFoundError, fc, "form.title", nr=1)
        self.assertRaises(ControlNotFoundError, fc, nr=50)
        self.assertRaises(ValueError, fc, nr=-1)
        self.assertRaises(ControlNotFoundError, fc, label="Bananas")

        # label
        self.assertEqual(fc(label="Title").id, "form.title")
        self.assertEqual(fc(label="Book Title").id, "form.title")
        self.assertRaises(ControlNotFoundError, fc, label=" Book Title ")
        self.assertRaises(ControlNotFoundError, fc, label="Bananas")
        self.assertRaises(ControlNotFoundError, fc, label="title")

        self.assertEqual(fc(label="Book", nr=0).id, "form.title")
        self.assertEqual(fc(label="Book", nr=1).id, "form.quality")
        self.assertRaises(AmbiguityError, fc, label="Book")

    def test_find_nameless_control(self):
        data = """\
<form>
  <input type="checkbox"/>
  <input type="checkbox" id="a" onclick="blah()"/>
</form>
"""
        f = BytesIO(data)
        form = parse_file(f, "http://example.com/", backwards_compat=False)[0]
        self.assertRaises(
            AmbiguityError,
            form.find_control,
            type="checkbox",
            name=mechanize.Missing)
        ctl = form.find_control(type="checkbox", name=mechanize.Missing, nr=1)
        self.assertEqual(ctl.id, "a")

    def test_deselect_disabled(self):
        def get_new_form(f, compat):
            f.seek(0)
            form = parse_file(
                f, "http://example.com/", backwards_compat=False)[0]
            form.backwards_compat = compat
            return form

        f = BytesIO("""\
<form>
    <input type="checkbox" name="p" value="a" disabled checked></input>
    <input type="checkbox" name="p" value="b"></input>
    <input type="checkbox" name="p" value="c"></input>
</form>
""")
        for compat in [False]:  # True, False:

            def new_form(compat=compat, f=f, get_new_form=get_new_form):
                form = get_new_form(f, compat)
                ctl = form.find_control("p")
                a = ctl.get("a")
                return ctl, a

            ctl, a = new_form()
            ctl.value = ["b"]

            # :-((
            if compat:
                # rationale: allowed to deselect, but not select, disabled
                # items
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, a, "selected", True)
                self.assertRaises(AttributeError, setattr, ctl, "value", ["a"])
                a.selected = False
                ctl, a = new_form()
                ctl.value = ["b"]
                self.assertEqual(a.selected, False)
                self.assertEqual(ctl.value, ["b"])
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, ctl, "value",
                                  ["a", "b"])
            else:

                # rationale: Setting an individual item's selected state to its
                # present value is a no-op, as is setting the whole control
                # value where an item name doesn't appear in the new value, but
                # that item is disabled anyway (but an item name that does
                # appear in the new value is treated an explicit request that
                # that item name get sent to the server).  However, if the
                # item's state does change, both selecting and deselecting are
                # disallowed for disabled items.

                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, a, "selected", True)
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, ctl, "value", ["a"])
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, a, "selected",
                                  False)
                ctl.value = ["b"]
                self.assertEqual(a.selected, True)
                self.assertEqual(ctl.value, ["b"])
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, ctl, "value",
                                  ["a", "b"])

        f = BytesIO("""\
<form>
    <input type="radio" name="p" value="a" disabled checked></input>
    <input type="radio" name="p" value="b"></input>
    <input type="radio" name="p" value="c"></input>
</form>
""")

        for compat in [False]:  # True, False:

            def new_form(compat=compat, f=f, get_new_form=get_new_form):
                form = get_new_form(f, compat)
                ctl = form.find_control("p")
                a = ctl.get("a")
                return ctl, a

            ctl, a = new_form()
            ctl.value = ["b"]

            if compat:
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, a, "selected", True)
                self.assertRaises(AttributeError, setattr, ctl, "value", ["a"])
                a.selected = False
                ctl, a = new_form()
                ctl.value = ["b"]
                self.assertEqual(a.selected, False)
                self.assertEqual(ctl.value, ["b"])
                ctl, a = new_form()
                self.assertRaises(ItemCountError, setattr, ctl, "value",
                                  ["a", "b"])
            else:
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, a, "selected", True)
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, ctl, "value", ["a"])
                ctl, a = new_form()
                self.assertRaises(AttributeError, setattr, a, "selected",
                                  False)
                ctl.value = ["b"]
                self.assertEqual(a.selected, False)
                self.assertEqual(ctl.value, ["b"])
                ctl, a = new_form()
                self.assertRaises(ItemCountError, setattr, ctl, "value",
                                  ["a", "b"])

    def test_click(self):
        file = BytesIO("""<form action="abc" name="myform">

<input type="submit" name="foo"></input>
<input type="submit" name="bar"></input>
</form>
""")
        form = parse_file(file, "http://blah/", backwards_compat=False)[0]
        self.assertRaises(ControlNotFoundError, form.click, nr=2)
        self.assertTrue(form.click().get_full_url() == "http://blah/abc?foo=Submit")
        self.assertTrue(
            form.click(name="bar").get_full_url() ==
            "http://blah/abc?bar=Submit")

        for method in ["GET", "POST"]:
            file = BytesIO(
                """<form method="%s" action="abc?bang=whizz#doh" name="myform">

<input type="submit" name="foo"></input>
</form>
""" % method)
            # " (this line is here for emacs)
            form = parse_file(file, "http://blah/", backwards_compat=False)[0]
            if method == "GET":
                url = "http://blah/abc?foo=Submit"
            else:
                url = "http://blah/abc?bang=whizz"
            self.assertTrue(form.click().get_full_url() == url)

    def testAuth(self):
        with self._get_test_file("Auth.html") as fh:
            forms = parse_file(fh, self.base_uri, backwards_compat=False)
        self.assertTrue(len(forms) == 1)
        form = forms[0]
        self.assertEqual(
            form.action, "http://auth.athensams.net/"
            "?ath_returl=%22http%3A%2F%2Ftame.mimas.ac.uk%2Fisicgi"
            "%2FWOS-login.cgi%22&ath_dspid=MIMAS.WOS")

        self.assertRaises(
            ControlNotFoundError,
            lambda form=form: form.toggle("d'oh", "oops"))
        self.assertRaises(ControlNotFoundError, lambda form=form: form["oops"])

        def bad_assign(form=form):
            form["oops"] = ["d'oh"]

        self.assertRaises(ControlNotFoundError, bad_assign)

        self.assertRaises(ValueError, form.find_control)

        keys = ["ath_uname", "ath_passwd"]
        values = ["", ""]
        types = ["text", "password"]
        for i in range(len(keys)):
            key = keys[i]
            c = form.find_control(key)
            self.assertTrue(c.value == values[i])
            self.assertTrue(c.type == types[i])
        c = form.find_control(type="image")
        self.assertTrue(c.name is None)
        self.assertTrue(c.value == "")
        self.assertTrue(c.type == "image")

        form["ath_uname"] = "jbloggs"
        form["ath_passwd"] = "foobar"

        self.assertEqual(form.click_pairs(), [
            ("ath_uname", "jbloggs"),
            ("ath_passwd", "foobar"),
            ("x", "1"),
            ("y", "1")])

    def testSearchType(self):
        with self._get_test_file("SearchType.html") as fh:
            forms = parse_file(fh, self.base_uri, backwards_compat=False)
        self.assertTrue(len(forms) == 1)
        form = forms[0]

        keys = [
            "SID", "SESSION_DIR", "Full Search", "Easy Search", "New Session",
            "Log off", "Form", "JavaScript"
        ]
        values = [
            "PMrU0IJYy4MAAELSXic_E2011300_PMrU0IJYy4MAAELSXic-0", "", "", "",
            "", "", "Welcome", "No"
        ]
        types = [
            "hidden", "hidden", "image", "image", "image", "image", "hidden",
            "hidden"
        ]
        for i in range(len(keys)):
            key = keys[i]
            self.assertTrue(form.find_control(key).value == values[i])
            self.assertTrue(form.find_control(key).type == types[i])

        pairs = form.click_pairs("Full Search")
        self.assertTrue(pairs == [
            ("SID", "PMrU0IJYy4MAAELSXic_E2011300_PMrU0IJYy4MAAELSXic-0"),
            ("SESSION_DIR", ""), ("Full Search.x", "1"),
            ("Full Search.y", "1"), ("Form", "Welcome"), ("JavaScript", "No")
        ])

    def testFullSearch(self):
        pass  # XXX

    def testGeneralSearch(self):
        with self._get_test_file("GeneralSearch.html") as fh:
            forms = parse_file(fh, self.base_uri, backwards_compat=False)
        self.assertTrue(len(forms) == 1)
        form = forms[0]

        keys = [
            "SID", "SESSION_DIR", "Home", "Date & Database Limits",
            "Cited Ref Search", "Log off", "Search", "topic", "titleonly",
            "author", "journal", "address", "Search", "Save query", "Clear",
            "languagetype", "doctype", "Sort", "Form", "Func"
        ]
        values = [
            "PMrU0IJYy4MAAELSXic_E2011300_PMrU0IJYy4MAAELSXic-0", "", "", "",
            "", "", "", "", [], "", "", "", "", "", "", ["All languages"],
            ["All document types"], ["Latest date"], "General", "Search"
        ]
        types = [
            "hidden", "hidden", "image", "image", "image", "image", "image",
            "text", "checkbox", "text", "text", "text", "image", "image",
            "image", "select", "select", "select", "hidden", "hidden"
        ]
        fc = form.find_control
        for i in range(len(keys)):
            name = keys[i]
            type = types[i]
            self.assertEqual(fc(name, nr=0).value, form.get_value(name, nr=0))
            self.assertEqual(fc(name, nr=0).value, values[i])
            self.assertEqual(fc(name, nr=0).type, type)
            self.assertEqual(fc(name, type, nr=0).name, name)
        self.assertTrue(fc(type="hidden", nr=0).name == "SID")
        self.assertTrue(fc(type="image", nr=0).name == "Home")
        self.assertTrue(fc(nr=6).name == "Search")
        self.assertRaises(ControlNotFoundError, fc, nr=50)
        self.assertRaises(ValueError, fc, nr=-1)
        self.assertTrue(fc("Search", "image", nr=0).name == "Search")
        self.assertRaises(ControlNotFoundError, fc, "Search", "hidden")
        s0 = fc("Search", "image", nr=0)
        s0b = fc("Search", "image", nr=0)
        s1 = fc("Search", "image", nr=1)
        self.assertTrue(s0.name == s1.name == "Search")
        self.assertTrue(s0 is s0b)
        self.assertTrue(s0 is not s1)
        self.assertRaises(ControlNotFoundError, fc, "Search", "image", nr=2)
        self.assertTrue(fc(type="text", nr=2).name == "journal")
        self.assertTrue(fc("Search", nr=0) is not fc("Search", nr=1))

        form["topic"] = "foo"
        self.assertTrue(form["topic"] == "foo")
        form["author"] = "bar"
        form["journal"] = ""
        form["address"] = "baz"
        form["languagetype"] = ["English", "Catalan"]
        self.assertTrue(form["languagetype"] == ["English", "Catalan"])
        form["titleonly"] = ["on"]
        self.assertTrue(form["titleonly"] == ["on"])
        pairs = form.click_pairs("Search")
        self.assertTrue(pairs == [
            ("SID", "PMrU0IJYy4MAAELSXic_E2011300_PMrU0IJYy4MAAELSXic-0"),
            ("SESSION_DIR", ""), ("Search.x", "1"), ("Search.y", "1"),
            ("topic", "foo"), ("titleonly", "on"), ("author", "bar"),
            ("journal", ""), ("address", "baz"), ("languagetype", "English"),
            ("languagetype", "Catalan"), ("doctype", "All document types"),
            ("Sort", "Latest date"), ("Form", "General"), ("Func", "Search")
        ])

        hide_deprecations()
        pvs = form.possible_items("languagetype")
        self.assertTrue(pvs[0] == "All languages")
        self.assertTrue(len(pvs) == 47)

        self.assertRaises(
            ItemNotFoundError,
            lambda form=form: form.toggle("d'oh", "languagetype"))
        form.toggle("English", "languagetype")
        self.assertTrue(form["languagetype"] == ["Catalan"])
        self.assertRaises(TypeError, form.toggle, ["Catalan"], "languagetype")
        self.assertRaises(TypeError, form.toggle, "Catalan", ["languagetype"])

        # XXX type, nr, by_label args

        self.assertRaises(ControlNotFoundError, form.set, True, "blah", "SID")

        # multiple select
        form["languagetype"] = []
        self.assertTrue(form["languagetype"] == [])
        form.set(True, "Catalan", "languagetype")
        self.assertTrue(form["languagetype"] == ["Catalan"])
        form.set(True, "English", "languagetype")
        self.assertTrue(form["languagetype"] == ["English", "Catalan"])
        form.set(False, "English", "languagetype")
        self.assertTrue(form["languagetype"] == ["Catalan"])
        form.set(False, "Catalan", "languagetype")
        self.assertTrue(form["languagetype"] == [])
        self.assertRaises(ItemNotFoundError, form.set, True, "doh",
                          "languagetype")
        self.assertRaises(ItemNotFoundError, form.set, False, "doh",
                          "languagetype")
        self.assertRaises(ControlNotFoundError, form.set, True, "blah", "oops")
        self.assertRaises(TypeError, form.set, True, ["Catalan"],
                          "languagetype")
        self.assertRaises(TypeError, form.set, False, ["Catalan"],
                          "languagetype")
        self.assertRaises(TypeError, form.set, True, "Catalan",
                          ["languagetype"])
        self.assertRaises(TypeError, form.set, False, "Catalan",
                          ["languagetype"])

        def setitem(name, value, form=form):
            form[name] = value

        form["languagetype"] = ["Catalan"]
        self.assertTrue(form["languagetype"] == ["Catalan"])
        self.assertRaises(ItemNotFoundError, setitem, "languagetype", ["doh"])
        self.assertRaises(ControlNotFoundError, setitem, "oops", ["blah"])
        self.assertRaises(TypeError, setitem, ["languagetype"], "Catalan")

        # single select
        form["Sort"] = []
        self.assertTrue(form["Sort"] == [])
        form.set(True, "Relevance", "Sort")
        self.assertTrue(form["Sort"] == ["Relevance"])
        form.set(True, "Times Cited", "Sort")
        self.assertTrue(form["Sort"] == ["Times Cited"])
        form.set(False, "Times Cited", "Sort")
        self.assertTrue(form["Sort"] == [])
        self.assertRaises(ItemNotFoundError, form.set, True, "doh", "Sort")
        self.assertRaises(ItemNotFoundError, form.set, False, "doh", "Sort")
        self.assertRaises(ControlNotFoundError, form.set, True, "blah", "oops")
        self.assertRaises(TypeError, form.set, True, ["Relevance"], "Sort")
        self.assertRaises(TypeError, form.set, False, ["Relevance"], "Sort")
        self.assertRaises(TypeError, form.set, True, "Relevance", ["Sort"])
        self.assertRaises(TypeError, form.set, False, "Relevance", ["Sort"])
        reset_deprecations()

        form["Sort"] = ["Relevance"]
        self.assertTrue(form["Sort"] == ["Relevance"])
        self.assertRaises(ItemNotFoundError, setitem, "Sort", ["doh"])
        self.assertRaises(ControlNotFoundError, setitem, "oops", ["blah"])
        self.assertRaises(TypeError, setitem, ["Sort"], ["Relevance"])

    def testSetValueByLabelIgnoringAmbiguity(self):
        # regression test: follow ClientForm 0.1 behaviour
        # also test that backwards_compat argument to ParseFile works
        f = BytesIO("""\
<form>
    <select multiple name="form.grocery">
        <option value="bread" id="1">Loaf of Bread</option>
        <option value="bread" id="2">Loaf of Bread</option>
        <option value="challah">Loaf of Challah</option>
    </select>
    <input type="submit" value="Submit" />
</form>
""")
        for kwds, backwards_compat in [
            ({
                "backwards_compat": False
            }, False),
        ]:
            hide_deprecations()
            form = parse_file(f, "http://localhost/", **kwds)[0]
            reset_deprecations()
            f.seek(0)
            c = form.find_control("form.grocery")
            # for item in c.items:
            #    print [label.text for label in item.get_labels()]
            c.set_value_by_label(
                ["Loaf of Bread", "Loaf of Bread", "Loaf of Challah"])
            if backwards_compat:
                # select first item of ambiguous set
                self.assertEqual(c.get_value_by_label(),
                                 ["Loaf of Bread", "Loaf of Challah"])
                self.assertEqual(
                    [item.id for item in c.items if item.selected],
                    ["1", None])
                # disabled items still part of 'value by label'
                c.get(label="Loaf of Challah").disabled = True
                self.assertEqual(c.get_value_by_label(),
                                 ["Loaf of Bread", "Loaf of Challah"])
            else:
                self.assertEqual(
                    c.get_value_by_label(),
                    ["Loaf of Bread", "Loaf of Bread", "Loaf of Challah"])
                self.assertEqual(
                    [item.id for item in c.items if item.selected],
                    ["1", "2", None])
                # disabled items NOT part of 'value by label'
                c.get(label="Challah").disabled = True
                self.assertEqual(c.get_value_by_label(),
                                 ["Loaf of Bread", "Loaf of Bread"])

    def testClearValue(self):
        # regression test: follow ClientForm 0.1 behaviour
        # assigning [] to value is implemented as a special case
        f = BytesIO("""\
<form>
    <select multiple name="s">
        <option disabled selected>a</option>
        <option selected>b</option>
    </select>
</form>
""")
        for kwds, backwards_compat in [
            ({
                "backwards_compat": False
            }, False),
        ]:
            hide_deprecations()
            form = parse_file(f, "http://localhost/", **kwds)[0]
            reset_deprecations()
            f.seek(0)
            cc = form.find_control("s")
            if backwards_compat:
                self.assertEqual(cc.value, ["a", "b"])
                cc.value = []
                self.assertEqual([ii.name for ii in cc.items if ii.selected],
                                 [])
            else:
                self.assertEqual(cc.value, ["b"])
                cc.value = []
                # first is disabled, so no need to deselect
                self.assertEqual([ii.name for ii in cc.items if ii.selected],
                                 ["a"])

    def testSearchByLabel(self):
        f = BytesIO("""\
<form>
<table>
  <tr>
    <td><label for="form.title">Book Title</label></td>
    <td><input type="text" id="form.title" name="form.title"
               value="The Grapes of Wrath" /></tr>
  </tr>
  <tr>
    <td>Quality</td>
    <td>
      <div>
        <label><input type="radio" id="form.quality.good" name="form.quality"
                      value="good" /> Good</label>
      </div><div>
        <label><input type="radio" id="form.quality.indifferent"
                      name="form.quality" value="indifferent" />
          Indifferent</label>
      </div><div>
        <label><input type="radio" id="form.quality.bad" name="form.quality"
                      value="bad" /> Bad</label>
      </div>
    </td>
  </tr>
  <tr>
    <td><label for="form.country" blah="foo">Country of Origin</label></td>
    <td>
      <select id="form.country" name="form.country">
        <option value="albania">Albania</option>
        <optgroup label="European Union">
          <option label="GB" value="EU: Great Britain">Great Britain</option>
        </optgroup>
        <option value="USA">United States of America</option>
        <option value="zimbabwe">Zimbabwe</option>
      </select>
    </td>
  </tr>
  <tr>
    <td>Genre</label></td>
    <td>
      <div>
        <label><input type="checkbox" id="form.genre.western" name="form.genre"
                      value="western" /> Western</label>
      </div><div>
        <label><input type="checkbox" id="form.genre.sciencefiction"
                      name="form.genre" value="scifi" />
          Science Fiction</label>
      </div><div>
        <label><input type="checkbox" id="form.genre.horror" name="form.genre"
                      value="horror" /> Horror</label>
      </div>
    </td>
  </tr>
  <tr>
    <td><label for="form.password">Password</label></td>
    <td><input type="text" id="form.password" name="form.password"
               value="123" /></tr>
  </tr>
  <tr>
    <td>In this grocery list of requested food items, mark the items you intend
        to purchase:
    </td>
    <td>
      <label><input type="checkbox" name="form.grocery" value="bread" id="1"/>
        Loaf of Bread</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="bread" id="2"/>
        Loaf of Bread</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="bread" id="3"/>
        Loaf of Bread</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="challah"/>
        Loaf of Challah</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="eggs"/>
        Dozen Eggs</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="milk"/>
        Half-Gallon of Milk</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="milk"/>
        Half-Gallon of Milk</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="diapers"/>
        36 30lb. Diapers</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="diapers"/>
        36 30lb. Diapers</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="diapers"/>
        36 30lb. Diapers</label>&nbsp;|
      <label><input type="checkbox" name="form.grocery" value="diapers"/>
        36 30lb. Diapers</label>
    </td>
</table>
<input type="submit" value="Submit" />
</form>
""")
        form = parse_file(f, "http://localhost/", backwards_compat=False)[0]

        # basic tests
        self.assertEqual(
            form.find_control(label="Title").value, "The Grapes of Wrath")
        self.assertEqual(form.find_control(label="Submit").value, "Submit")
        self.assertEqual(
            form.find_control(label="Country").get(label="Britain").name,
            "EU: Great Britain")
        self.assertEqual(
            form.find_control(label="Origin").get(label="GB").name,
            "EU: Great Britain")
        self.assertEqual(form.find_control(label="Password").value, "123")
        self.assertEqual(
            form.find_control(label="Title").value, "The Grapes of Wrath")

        # Test item ambiguity, get, get_items, and set_value_by_label.
        c = form.find_control("form.grocery")
        self.assertRaises(mechanize.AmbiguityError, c.get, label="Loaf")
        self.assertRaises(mechanize.AmbiguityError, c.set_value_by_label,
                          ["Loaf"])
        # If items have the same name (value), set_value_by_label will
        # be happy (since it is just setting the value anyway).
        c.set_value_by_label(["Loaf of Bread"])
        self.assertEqual(c.get_value_by_label(), ["Loaf of Bread"])
        c.set_value_by_label(
            ["Loaf of Bread", "Loaf of Bread", "Loaf of Challah"])
        self.assertEqual(c.get_value_by_label(),
                         ["Loaf of Bread", "Loaf of Bread", "Loaf of Challah"])
        # "get" will still raise an exception, though.
        self.assertRaises(
            mechanize.AmbiguityError, c.get, label="Loaf of Bread")
        # If you want an item, you need to specify which one you want (or use
        # get_items to explicitly get all of them).
        self.assertEqual(c.get(label="Loaf of Bread", nr=0).selected, True)
        self.assertEqual(c.get(label="Loaf of Bread", nr=1).selected, True)
        self.assertEqual(c.get(label="Loaf of Bread", nr=2).selected, False)
        self.assertEqual(c.get(label="Loaf of Challah").selected, True)
        self.assertEqual(
            [i.selected for i in c.get_items(label="Loaf of Bread")],
            [True, True, False])
        self.assertEqual(
            [i.selected for i in c.get_items(label="Loaf of Challah")], [True])
        self.assertEqual(
            [i.name for i in c.get_items(label="Loaf")],
            ["bread", "bread", "bread", "challah"])
        self.assertEqual(
            [i.get_labels()[0].text for i in c.get_items("bread")],
            ["Loaf of Bread", "Loaf of Bread", "Loaf of Bread"])

        # test deprecation
        try:
            for c, f in ((form.find_control("form.genre"), "western"),
                         (form.find_control("form.country"), "zimbabwe"),
                         (form.find_control("form.quality"), "good")):
                # warnings are nasty. :-(
                raise_deprecations()  # clear onceregistry
                try:
                    c.possible_items()
                except DeprecationWarning:
                    pass
                else:
                    self.fail("deprecation failed")
                try:
                    c.toggle_single()
                except DeprecationWarning:
                    pass
                else:
                    self.fail("deprecation failed")
                try:
                    c.set_single(True)
                except DeprecationWarning:
                    pass
                else:
                    self.fail("deprecation failed")
                try:
                    c.toggle(f)
                except DeprecationWarning:
                    pass
                else:
                    self.fail("deprecation failed")
                try:
                    c.get_item_disabled(f)
                except DeprecationWarning:
                    pass
                else:
                    self.fail("deprecation failed")
                try:
                    c.set_item_disabled(True, f)
                except DeprecationWarning:
                    pass
                else:
                    self.fail("deprecation failed")
                try:
                    c.get_item_attrs(True, f)
                except DeprecationWarning:
                    pass
                else:
                    self.fail("deprecation failed")
        finally:
            reset_deprecations()

    def testResults(self):
        with self._get_test_file("Results.html") as fh:
            forms = parse_file(fh, self.base_uri, backwards_compat=False)
        self.assertTrue(len(forms) == 1)
        form = forms[0]

        hide_deprecations()
        pvs = form.possible_items("marked_list_candidates")
        reset_deprecations()
        self.assertTrue(pvs == [
            "000174872000059/1", "000174858300003/2", "000174827900006/3"
        ])

        def bad_setitem(form=form):
            form["marked_list_candidates"] = ["blah"]

        self.assertRaises(ItemNotFoundError, bad_setitem)
        form["marked_list_candidates"] = [pvs[0]]

        # I've removed most of the INPUT elements from this page, and
        # corrected an HTML error
        keys = [
            "Add marked records to list", "Add records on page to list",
            "Add all records retrieved to list", "marked_list_candidates",
            "Add marked records to list", "Add records on page to list",
            "Add all records retrieved to list"
        ]
        types = [
            "image", "image", "image", "checkbox", "image", "image", "image"
        ]
        values = [
            "",
            "",
            "",
            [pvs[0]],
            "",
            "",
            "",
        ]

        for i in range(len(keys)):
            key = keys[i]
            control = form.find_control(key, nr=0)
            self.assertTrue(control.value == values[i])
            self.assertTrue(control.type == types[i])

        pairs = form.click_pairs("Add all records retrieved to list")
        self.assertEqual(pairs, [
            ("Add all records retrieved to list.x", "1"),
            ("Add all records retrieved to list.y", "1"),
            ("marked_list_candidates", pvs[0])])

    def testMarkedResults(self):
        with self._get_test_file("MarkedResults.html") as fh:
            forms = parse_file(fh, self.base_uri, backwards_compat=False)
        self.assertTrue(len(forms) == 1)
        form = forms[0]

        pairs = form.click_pairs()
        # I've removed most of the INPUT elements from this page, and
        # corrected an HTML error
        self.assertTrue(
            pairs == [("Add marked records to list.x", "1"),
                      ("Add marked records to list.y", "1"),
                      ("marked_list_candidates", "000174872000059/1"),
                      ("marked_list_candidates", "000174858300003/2"),
                      ("marked_list_candidates", "000174827900006/3")])

    def testMarkedRecords(self):
        pass  # XXX


# }}}


def make_form(html):
    global_form, form = parse_file_ex(BytesIO(html), "http://example.com/")
    assert len(global_form.controls) == 0
    return form


def make_form_global(html):
    return get1(parse_file_ex(BytesIO(html), "http://example.com/"))


class MoreFormTests(unittest.TestCase):  # {{{
    def test_interspersed_controls(self):
        # must preserve item ordering even across controls
        f = BytesIO("""\
<form name="formname">
    <input type="checkbox" name="murphy" value="a"></input>
    <input type="checkbox" name="woof" value="d"></input>
    <input type="checkbox" name="murphy" value="b"></input>
    <input type="checkbox" name="murphy" value="c"></input>
    <input type="submit"></input>
</form>
""")
        form = parse_file(f, "http://blah/", backwards_compat=False)[0]
        form["murphy"] = ["a", "b", "c"]
        form["woof"] = ["d"]
        self.assertEqual(form.click_pairs(), [
            ("murphy", "a"),
            ("woof", "d"),
            ("murphy", "b"),
            ("murphy", "c"),
        ])

        form.method = "POST"
        form.enctype = "multipart/form-data"
        lines = [
            line for line in form.click_request_data()[1].split(b"\r\n")
            if line and not line.startswith(b"--")
        ]
        self.assertEqual(lines, [
            b'Content-Disposition: form-data; name="murphy"',
            b'a',
            b'Content-Disposition: form-data; name="woof"',
            b'd',
            b'Content-Disposition: form-data; name="murphy"',
            b'b',
            b'Content-Disposition: form-data; name="murphy"',
            b'c',
        ])

    def make_form(self):
        f = BytesIO("""\
<form blah="nonsense" name="formname">
  <label><input type="checkbox" name="a" value="1" id="1a" blah="spam"></input>
      One</label>
  <label><input type="checkbox" name="a" value="2" blah="eggs"></input>
      Two</label>
  <input type="checkbox" name="a" value="3" id="3a"></input>
      <label for="3a">Three</label>

  <label><input type="radio" name="b" value="1"></input> One</label>
  <label><input type="radio" name="b" value="2" id="2"></input> Two</label>
  <input type="radio" name="b" value="3" id="3"></input>
      <label for="3">Three</label>
  <label for="4"><input type="radio" name="b" value="4" id="4"></input>
      Four</label>

  <select name="c" id="cselect" blah="foo">
    <option id="coption1" blah="bar">1</option>
    <option selected blah="baz">2</option>
    <option id="coption3">3</option>
  </select>

  <select name="d" multiple>
    <option value="v1">l1</option>
    <option value="v2">l2</option>
    <option blah="fee" rhubarb="fi" value="v3">l3</option>
  </select>

  <input type="checkbox" name="e" value="1"></input>
</form>
""")
        return parse_file(f, "http://blah/", backwards_compat=False)[0]

    def test_value(self):
        form = self.make_form()

        form.set_value(["v3"], type="select", kind="multilist")
        self.assertTrue(form.get_value("d") == ["v3"])
        hide_deprecations()
        form.set_value(["l2"], type="select", kind="multilist", by_label=True)
        self.assertTrue(form.get_value("d", by_label=True) == ["l2"])

        self.assertTrue(
            form.get_value("b", "radio", "singlelist", None, 0, False) == [])
        form.set_value(["One"], "b", by_label=True)
        self.assertEqual(
            form.get_value("b", "radio", "singlelist", None, 0, False), ["1"])
        form.set_value(["Three"], "b", by_label=True)
        reset_deprecations()
        self.assertEqual(
            form.get_value("b", "radio", "singlelist", None, 0, False), ["3"])

    def test_id(self):
        form = self.make_form()

        self.assertTrue(form.find_control("c").id == "cselect")
        self.assertTrue(form.find_control("a").id == "1a")
        self.assertTrue(form.find_control("b").id is None)

        self.assertTrue(form.find_control(id="cselect").id == "cselect")
        self.assertRaises(
            ControlNotFoundError, form.find_control, id="coption1")
        self.assertTrue(form.find_control(id="1a").id == "1a")
        self.assertRaises(ControlNotFoundError, form.find_control, id="1")

    def test_single(self):
        form = self.make_form()

        hide_deprecations()
        self.assertRaises(ItemCountError, form.set_single, True, "d")
        form.set_single(True, 'e', by_label=True)
        self.assertEqual(form.get_value("e"), ["1"])
        form.set_single(False, 'e', by_label=True)
        self.assertEqual(form.get_value("e"), [])
        form.toggle_single("e", "checkbox", "list", nr=0)
        self.assertTrue("1" in form.get_value("e"))
        form.set_single(False, "e", "checkbox", "list", nr=0)
        self.assertTrue("1" not in form.get_value("e"))
        form.set_single(True, "e", "checkbox", "list", nr=0)
        self.assertTrue("1" in form.get_value("e"))
        reset_deprecations()

    def test_possible_items(self):
        form = self.make_form()
        hide_deprecations()
        self.assertTrue(form.possible_items("c") == ["1", "2", "3"])
        self.assertTrue(
            form.possible_items("d", by_label=True) == ["l1", "l2", "l3"])

        self.assertTrue(form.possible_items("a") == ["1", "2", "3"])
        self.assertEqual(form.possible_items('e', by_label=True), [None])
        self.assertEqual(
            form.possible_items('a', by_label=True), ['One', 'Two', 'Three'])
        self.assertEqual(
            form.possible_items('b', by_label=True),
            ['One', 'Two', 'Three', 'Four'])
        reset_deprecations()

    def test_set_all_readonly(self):
        form = self.make_form()

        form.set_all_readonly(True)
        for c in form.controls:
            self.assertTrue(c.readonly)
        form.set_all_readonly(False)
        for c in form.controls:
            self.assertTrue(not c.readonly)

    def test_clear_all(self):
        form = self.make_form()
        form.set_all_readonly(True)
        self.assertRaises(AttributeError, form.clear_all)
        form.set_all_readonly(False)
        form.clear_all()
        for c in form.controls:
            self.assertTrue(not c.value)

    def test_clear(self):
        form = self.make_form()
        form.set_all_readonly(True)
        self.assertRaises(AttributeError, form.clear, "b")
        form.set_all_readonly(False)
        form["b"] = ["1"]
        self.assertEqual(form["b"], ["1"])
        form.clear("b")
        self.assertEqual(form["b"], [])

    def test_attrs(self):
        form = self.make_form()

        self.assertTrue(form.attrs["blah"] == "nonsense")
        self.assertTrue(form.attrs["name"] == "formname")

        a = form.find_control("a")
        self.assertRaises(AttributeError, getattr, a, 'attrs')
        hide_deprecations()
        self.assertTrue(a.get_item_attrs("1")["blah"] == "spam")
        self.assertTrue(a.get_item_attrs("2")["blah"] == "eggs")
        self.assertNotIn('blah', a.get_item_attrs("3"))

        c = form.find_control("c")
        self.assertTrue(c.attrs["blah"] == "foo")
        self.assertTrue(c.get_item_attrs("1")["blah"] == "bar")
        self.assertTrue(c.get_item_attrs("2")["blah"] == "baz")
        self.assertNotIn('blah', c.get_item_attrs("3"))
        reset_deprecations()

    def test_select_control_nr_and_label(self):
        for compat in [False, True]:
            self._test_select_control_nr_and_label(compat)

    def _test_select_control_nr_and_label(self, compat):
        f = BytesIO("""\
<form>
    <select multiple name="form.grocery">
        <option value="p" label="a" id="1">a</option>
        <option value="q" label="b" id="2">a</option>
        <option value="p" label="a" id="3">b</option>
    </select>
</form>
""")
        if compat:
            hide_deprecations()
        form = parse_file(f, "http://example.com/", backwards_compat=compat)[0]
        if compat:
            reset_deprecations()
        ctl = form.find_control("form.grocery")
        # ordinary case
        self.assertEqual(ctl.get("p", nr=1).id, "3")
        # nr too high
        self.assertRaises(ItemNotFoundError, ctl.get, "p", nr=50)
        # first having label "a"
        self.assertEqual(ctl.get(label="a", nr=0).id, "1")
        # second having label "a"...
        item = ctl.get(label="a", nr=1)
        # ...as opposed to second with label attribute "a"! -- each item
        # has multiple labels accessible by .get_labels(), but only one
        # label HTML-attribute
        self.assertEqual(item.id, "2")
        self.assertEqual(item.attrs.get("label"), "b")  # !
        # third having label "a" (but only the second whose label is "a")
        self.assertEqual(ctl.get(label="a", nr=1).id, "2")
        # nr too high again
        self.assertRaises(ItemNotFoundError, ctl.get, label="a", nr=3)

        self.assertEqual(ctl.get(id="2").id, "2")
        self.assertRaises(ItemNotFoundError, ctl.get, id="4")
        self.assertRaises(ItemNotFoundError, ctl.get, id="4")

    def test_explicit_label_for_another_control(self):
        form = parse_file(BytesIO('''<form>
<label for="target">City <input name="other" id="other"></label>
<input name="city" id="target">
<label for="missing">Region <input name="region"></label>
</form>'''), 'http://example.com/')[0]
        self.assertEqual(form.find_control('other').get_labels(), [])
        self.assertEqual(form.find_control('region').get_labels(), [])
        self.assertEqual(form.find_control(label='City').name, 'city')

    def test_explicit_label_of_select_labels_its_options(self):
        form = parse_file(BytesIO('''<form>
<label for="c">Color <select name="c" id="c"><option>Red</option></select>
</label>
<label for="x">Size <select name="s" id="s"><option>Big</option></select>
</label>
</form>'''), 'http://example.com/')[0]
        self.assertEqual(
            [lbl.text for lbl in form.find_control('c').get('Red').get_labels()],
            ['Color', 'Red'])
        self.assertEqual(
            [lbl.text for lbl in form.find_control('s').get('Big').get_labels()],
            ['Big'])

    def test_label_wrapping_its_target_is_listed_once(self):
        form = parse_file(BytesIO('''<form>
<label for="t">Text <input name="t" id="t"></label>
<label for="c">Check <input type="checkbox" name="c" id="c"></label>
<label for="s">Select <select name="s" id="s"></select></label>
</form>'''), 'http://example.com/')[0]
        for control, text in (
                (form.find_control('t'), 'Text'),
                (form.find_control('c').items[0], 'Check'),
                (form.find_control('s'), 'Select')):
            self.assertEqual(
                [lbl.text for lbl in control.get_labels()], [text])

    def test_label_for_duplicate_id(self):
        form = parse_file(BytesIO('''<form>
<div id="d"></div><input type="hidden" name="hidden" id="d">
<input name="first" id="d">
<label for="d">Text <input name="second" id="d"></label>
<input type="checkbox" name="check" id="d">
<label for="d">Select <select name="select" id="d"><option>o</option></select>
</label>
</form>'''), 'http://example.com/')[0]
        self.assertEqual(form.find_control(label='Text').name, 'first')
        self.assertEqual(
            [lbl.text for lbl in form.find_control('first').get_labels()],
            ['Text', 'Select'])
        for control in (
                form.find_control('second'),
                form.find_control('check').items[0],
                form.find_control('select')):
            self.assertEqual(control.get_labels(), [])
        self.assertEqual(
            [lbl.text for lbl in
             form.find_control('select').items[0].get_labels()], ['o'])

    def test_label_nested_inline_text(self):
        # explicit label using for=
        form = parse_file(BytesIO('''<form>
<label for="email">Your <strong>email <em>address</em></strong>:
<!-- not label text --></label>outside
<input name="email" id="email">
</form>'''), 'http://example.com/')[0]
        control = form.find_control(label='Your email address:')
        self.assertEqual(control.name, 'email')
        self.assertEqual(
            [lbl.text for lbl in control.get_labels()], ['Your email address:'])
        # implicit label wrapping its control
        form = parse_file(BytesIO('''<form>
<label><span>Your <b>name</b></span>: <input name="name"> please</label>
</form>'''), 'http://example.com/')[0]
        control = form.find_control(label='Your name: please')
        self.assertEqual(control.name, 'name')
        self.assertEqual(
            [lbl.text for lbl in control.get_labels()], ['Your name: please'])

    def test_label_excludes_embedded_control_text(self):
        form = parse_file(BytesIO('''<form>
<label>Country <select name="c"><option>United States</option>
<optgroup label="g"><option>UK</option></optgroup></select> <i>now</i></label>
<label for="t">Notes <textarea id="t" name="t">default</textarea>
<script>var x = 1;</script><style>b {}</style>here</label>
<label>Do <button name="b">Press</button> it</label>
<label for="o">Outer <label for="i">Inner</label> label</label>
<input id="o" name="o"><input id="i" name="i">
</form>'''), 'http://example.com/')[0]
        self.assertEqual(form.find_control(label='Inner').name, 'i')
        self.assertEqual(form.find_control(label='Outer label').name, 'o')
        self.assertEqual(
            [lbl.text for lbl in form.find_control('c').get_labels()],
            ['Country now'])
        self.assertEqual(
            [lbl.text for lbl in form.find_control('t').get_labels()],
            ['Notes here'])
        self.assertEqual(
            [lbl.text for lbl in form.find_control('b').get_labels()],
            ['Do it'])
        self.assertRaises(
            ControlNotFoundError, form.find_control, label='UK')
        self.assertRaises(
            ControlNotFoundError, form.find_control, label='default')

    def test_label_deeply_nested(self):
        depth = 5000
        form = parse_file(BytesIO(
            '<form><label for="q">a' + '<b>' * depth + 'b' + '</b>' * depth +
            'c</label><input id="q" name="q"></form>'),
            'http://example.com/')[0]
        self.assertEqual(form.find_control(label='abc').name, 'q')

    def test_label_whitespace(self):
        f = BytesIO("""\
<form>
<select multiple name="eg">
    <option value="p"> a b  c  </option>
    <option value="q">b</option>
</select>
</form>
""")
        form = parse_file(f, "http://example.com/")[0]
        ctl = form.find_control("eg")
        p = ctl.get("p")
        q = ctl.get("q")
        self.assertEqual(p.get_labels()[0].text, ("a b c"))
        self.assertEqual(q.get_labels()[0].text, "b")

    def test_nameless_list_control(self):
        # ListControls are built up from elements that match by name and type
        # attributes.  Nameless controls cause some tricky cases.  We should
        # get a new control for nameless controls.
        for data in [
                """\
<form>
  <input type="checkbox" name="foo"/>
  <input type="checkbox" name="bar"/>
  <input type="checkbox" id="a" onclick="bar()" checked />
</form>
""",
                """\
<form>
  <input type="checkbox" name="foo"/>
  <input type="checkbox" id="a" onclick="bar()" checked />
</form>
""",
                """\
<form>
  <input type="checkbox"/>
  <input type="checkbox"/>
  <input type="checkbox" id="a" onclick="bar()" checked />
</form>
""",
        ]:
            f = BytesIO(data)
            form = parse_file(
                f, "http://example.com/", backwards_compat=False)[0]
            bar = form.find_control(type="checkbox", id="a")
            # should have value "on", but not be successful
            self.assertEqual([item.name for item in bar.items], ["on"])
            self.assertEqual(bar.value, [])
            self.assertEqual(form.click_pairs(), [])

    def test_unknown_types(self):
        def parse(control):
            html = '<form><input name="q" value="1">%s</form>' % control
            form, = parse_file(
                BytesIO(html.encode('ascii')), "http://example.com/")
            return form

        # an <input> can't be a list or a <textarea>, that makes it a text field
        for type in ["select", "Select", "textarea", "submitbutton", "foo"]:
            form = parse('<input type="%s" name="b" value="2">' % type)
            self.assertEqual(form.click_pairs(), [("q", "1"), ("b", "2")])
            self.assertFalse(form.find_control("b").is_of_kind("clickable"))
            form["b"] = "3"
            self.assertEqual(form.click_pairs(), [("q", "1"), ("b", "3")])

        # and a <button> submits the form, unless it is a reset or push button
        for type in ["foo", "text", "select", " submit ", "SUBMIT", ""]:
            form = parse('<button>x</button>'
                         '<button type="%s" name="b" value="2">y</button>' %
                         type)
            self.assertEqual(form.find_control("b").type, "submitbutton")
            # it is only sent when it is clicked
            self.assertEqual(form.click_pairs(), [("q", "1")])
            self.assertEqual(
                form.click_pairs(name="b"), [("q", "1"), ("b", "2")])
        for type in ["reset", "Button"]:
            form = parse('<button type="%s" name="b" value="2">y</button>' %
                         type)
            self.assertEqual(form.click_pairs(), [("q", "1")])
            self.assertRaises(
                ControlNotFoundError, form.click_pairs, name="b")

    def test_unusual_method_and_enctype(self):
        urlencoded = "application/x-www-form-urlencoded"
        multipart = "multipart/form-data"

        def submit(form_attrs, button_attrs=''):
            html = ('<form %s><input name="q" value="1">'
                    '<button %s>x</button></form>' % (form_attrs, button_attrs))
            form, = parse_file(
                BytesIO(html.encode('ascii')), "http://example.com/")
            url, data, headers = form.click_request_data()
            if data is None:
                self.assertEqual(url, "http://example.com/?q=1")
                self.assertEqual(headers, [])
                return "GET"
            return dict(headers).popitem()[1].partition(";")[0]

        # the enctype doesn't matter for GET, and case doesn't matter at all
        for enctype in [multipart, "text/plain", "foo", urlencoded.upper()]:
            self.assertEqual(submit('enctype="%s"' % enctype), "GET")
        for method, enctype, expected in [
                ("POST", multipart.upper(), multipart),
                ("Post", urlencoded.upper(), urlencoded),
                # unknown values stand for the default
                ("post", "foo", urlencoded),
                ("post", urlencoded + "; charset=utf-8", urlencoded),
                ("foo", multipart, "GET"),
                ("PUT", urlencoded, "GET"),
        ]:
            self.assertEqual(
                submit('method="%s" enctype="%s"' % (method, enctype)),
                expected)
            self.assertEqual(
                submit('', 'formmethod="%s" formenctype="%s"' % (
                    method, enctype)), expected)
        # also when they are in the button, and the form has valid ones
        attrs = 'method="post" enctype="%s"' % multipart
        self.assertEqual(submit(attrs), multipart)
        for value in ["get", "foo", ""]:
            self.assertEqual(submit(attrs, 'formmethod="%s"' % value), "GET")
        for value in ["foo", ""]:
            self.assertEqual(
                submit(attrs, 'formenctype="%s"' % value), urlencoded)

    def test_method_and_enctype_attributes(self):
        urlencoded = "application/x-www-form-urlencoded"

        def parse(form_attrs):
            html = '<form %s><input name="q"></form>' % form_attrs
            return parse_file(
                BytesIO(html.encode('ascii')), "http://example.com/")[0]

        form = parse('method="foo" enctype="bar"')
        self.assertEqual((form.method, form.enctype), ("GET", urlencoded))
        self.assertEqual(form.attrs["method"], "foo")
        self.assertEqual(form.attrs["enctype"], "bar")
        form = parse('enctype="Multipart/Form-Data"')
        self.assertEqual(form.enctype, "multipart/form-data")
        # this is valid, but not supported
        self.assertRaises(
            ValueError, parse('method="dialog"').click_request_data)

    def test_text_plain_enctype(self):
        def parse(controls, encoding="utf-8"):
            html = ('<form action="/s?q=1" method="post" enctype="Text/Plain">'
                    '%s<button>x</button></form>' % controls)
            return parse_file(BytesIO(html.encode("ascii")),
                              "http://example.com/", encoding=encoding)[0]

        # what Chrome sends
        for controls, encoding, expected in [
                ('', "utf-8", b""),
                ('<input name="a" value="1"><input name="b">', "utf-8",
                 b"a=1\r\nb=\r\n"),
                # nothing is escaped
                ('<input name="a=&#10;b" value="x y%+&amp;=">', "utf-8",
                 b"a=\r\nb=x y%+&=\r\n"),
                ('<textarea name="a">x&#10;y</textarea>', "utf-8",
                 b"a=x\r\ny\r\n"),
                ('<input name="a" value="&eacute;">', "utf-8",
                 b"a=\xc3\xa9\r\n"),
                ('<input name="a" value="&euro;&#x4e2d;&eacute;">',
                 "windows-1252", b"a=\x80&#20013;\xe9\r\n"),
        ]:
            with self.subTest(controls=controls, encoding=encoding):
                form = parse(controls, encoding)
                self.assertEqual(
                    form.click_request_data(),
                    ("http://example.com/s?q=1", expected,
                     [("Content-Type", "text/plain")]))
                request = form.click()
                self.assertEqual(request.get_method(), "POST")
                self.assertEqual(request.data, expected)

        # files are sent as their names
        form = parse('<input type="file" name="f"><input name="a" value="1">')
        self.assertEqual(form.click_request_data()[1], b"f=\r\na=1\r\n")
        form.add_file(BytesIO(b"data"), "text/plain", "a b.txt")
        self.assertEqual(
            form.click_request_data()[1], b"f=a b.txt\r\na=1\r\n")

        # a button can ask for it too
        form, = parse_file(BytesIO(
            b'<form method="post"><input name="a" value="1">'
            b'<button name="b" value="2" formenctype="text/plain">x</button>'
            b'</form>'), "http://example.com/")
        self.assertEqual(
            form.click_request_data()[1:],
            (b"a=1\r\nb=2\r\n", [("Content-Type", "text/plain")]))

    def test_default_value_of_submit_input(self):
        def data(control):
            html = '<form method="post">%s</form>' % control
            return parse_file(BytesIO(html.encode("ascii")),
                              "http://example.com/")[0].click_request_data()[1]

        self.assertEqual(data('<input type="submit" name="a">'), "a=Submit")
        self.assertEqual(data('<input type="SUBMIT" name="a">'), "a=Submit")
        for control in ['<input type="submit" name="a" value="">',
                        '<button name="a">x</button>',
                        '<button type="submit" name="a">x</button>']:
            self.assertEqual(data(control), "a=", control)
        self.assertEqual(data('<input type="submit">'), "")

    def test_charset_control(self):
        def pairs(encoding, form_attrs="", control="", name="_charset_"):
            html = ('<form %s><input type="hidden" name="%s" %s></form>' %
                    (form_attrs, name, control))
            data = html.encode(
                encoding if encoding.startswith("utf-16") else "ascii")
            return parse_file(
                BytesIO(data), "http://example.com/",
                encoding=encoding)[0].click_pairs()

        for encoding, expected in [
                ("utf-8", "UTF-8"), ("utf-16-le", "UTF-8"),
                ("latin-1", "windows-1252"), ("ascii", "windows-1252"),
                ("cp1251", "windows-1251"), ("shift_jis", "Shift_JIS"),
                ("euc_kr", "EUC-KR"), ("big5", "Big5"), ("gbk", "GBK"),
                ("gb18030", "gb18030"), ("koi8-r", "KOI8-R"),
                ("iso8859-15", "ISO-8859-15"),
                ("iso-8859-8-i", "ISO-8859-8-I"),
                ("mac-cyrillic", "x-mac-cyrillic"),
        ]:
            self.assertEqual(
                pairs(encoding), [("_charset_", expected)], encoding)
        self.assertEqual(
            pairs("utf-8", 'accept-charset="bogus sjis"', 'value="x"',
                  "_CharSet_"), [("_CharSet_", "Shift_JIS")])
        self.assertEqual(pairs("utf-8", control="disabled"), [])

        form, = parse_file(BytesIO(
            b'<form><input name="_charset_" value="x"></form>'),
            "http://example.com/")
        self.assertEqual(form.click_pairs(), [("_charset_", "x")])

    def test_dirname(self):
        def parse(controls):
            html = '<form>%s</form>' % controls
            return parse_file(BytesIO(html.encode("utf-8")),
                              "http://example.com/", encoding="utf-8")[0]

        def pairs(controls):
            return parse(controls).click_pairs()

        for type in ("text", "hidden", "search", "url", "tel", "email",
                     "password", "unknown"):
            self.assertEqual(
                pairs('<input type="%s" name="a" dirname="d">' % type),
                [("a", ""), ("d", "ltr")], type)
        for control in [
                '<input type="number" name="a" dirname="d">',
                '<input type="range" name="a" dirname="d">',
                '<input name="a" dirname="">']:
            self.assertEqual(len(pairs(control)), 1, control)
        for control in [
                '<input dirname="d">', '<input name="a" dirname="d" disabled>',
                '<input type="reset" name="a" dirname="d">']:
            self.assertEqual(pairs(control), [], control)
        # submit buttons send it only when they are used
        self.assertEqual(
            pairs('<input type="submit" name="a" dirname="d">'),
            [("a", "Submit"), ("d", "ltr")])
        self.assertEqual(
            pairs('<button name="a" dirname="d">x</button>'), [("a", "")])

        def direction(controls):
            return dict(pairs(controls))["d"]

        alef = u"\u05d0"
        field = '<input name="a" dirname="d" %s value="%s">'
        for expected, controls in [
                ("rtl", field % ('dir="RTL"', "")),
                ("ltr", field % ('dir="bogus"', alef)),
                ("rtl", field % ('dir="auto"', "1 " + alef)),
                ("rtl", field % ('dir="auto"', u"\u0627")),
                ("ltr", field % ('dir="auto"', "a" + alef)),
                ("ltr", '<div dir="rtl">%s</div>' % (
                    field % ('dir="auto"', "1"))),
                ("rtl", '<div dir="rtl"><p>%s</p></div>' % (field % ('', ""))),
                ("rtl", '<div dir="rtl">%s</div>' % (
                    field % ('dir="bogus"', ""))),
                ("ltr", '<div dir="rtl">%s</div>' % (
                    field % ('type="tel"', ""))),
                ("rtl", '<div dir="auto">%s%s</div>' % (
                    alef, field % ('', "a"))),
                ("ltr", '<div dir="auto">a%s</div>' % (field % ('', alef))),
                ("rtl", '<div dir="auto"><bdi>a</bdi><span dir="ltr">b</span>'
                 '<script>c</script><!--d-->%s%s</div>' % (
                     alef, field % ('', ""))),
                ("rtl", '<textarea name="a" dirname="d" dir="auto">%s'
                 '</textarea>' % alef),
        ]:
            self.assertEqual(direction(controls), expected, controls)

        # dir="auto" follows the current value
        form = parse(field % ('dir="auto"', ""))
        form["a"] = alef
        self.assertEqual(dict(form.click_pairs())["d"], "rtl")

        self.assertEqual(
            pairs('<input type="hidden" name="_charset_" dirname="d">'),
            [("_charset_", "UTF-8"), ("d", "ltr")])

    def test_color_and_range_values(self):
        def value(type, attrs):
            html = '<form><input type="%s" name="a" %s></form>' % (type, attrs)
            form, = parse_file(BytesIO(html.encode("ascii")),
                               "http://example.com/")
            self.assertEqual(form.click_pairs(), [("a", form["a"])])
            return form["a"]

        for attrs, expected in [
                ('', "#000000"), ('value=""', "#000000"),
                ('value="#FF0a00"', "#ff0a00"), ('value="#abc"', "#aabbcc"),
                ('value=" #11223344 "', "#112233"), ('value="red"', "red"),
        ]:
            self.assertEqual(value("color", attrs), expected, attrs)

        # what browsers send
        for attrs, expected in [
                ('', "50"), ('value="x"', "50"), ('value="+5"', "50"),
                ('value="30"', "30"), ('value="50.0"', "50.0"),
                ('value="200"', "100"), ('value="-5"', "0"),
                ('min="10"', "55"), ('max="5"', "3"),
                ('min="-10" max="-1"', "-5"), ('min="10" max="5"', "10"),
                ('step="30"', "60"), ('step="0"', "50"),
                ('value="33" step="10"', "33"),
                ('value="-35" min="-100" step="10"', "-30"),
                ('value="150" step="7"', "94"),
                ('min="0" max="10" step="3" value="10"', "9"),
                ('min="0" max="1" step="0.1"', "0.5"),
                ('min="0" max="1" step="0.3" value="1"', "0.9"),
                ('step="any" max="7"', "3.5"),
                ('min="0" max="1e-7" step="any"', "5e-8"),
                ('min="1e21" max="3e21" step="any"', "2e+21"),
        ]:
            self.assertEqual(value("RANGE", attrs), expected, attrs)

    def test_range_value_ignores_caller_decimal_context(self):
        cases = [
            ('min="0" max="10" step="3"', True, "6"),
            ('min="12" max="19" step="0.5"', False, "15.5"),
        ]
        for attrs, trap, expected in cases:
            html = '<form><input type="range" name="a" %s></form>' % attrs
            with self.subTest(attrs=attrs), decimal.localcontext() as context:
                context.prec = 2
                context.traps[decimal.Inexact] = trap
                context.clear_flags()
                form, = parse_file(BytesIO(html.encode("ascii")),
                                   "http://example.com/")
                self.assertEqual(form["a"], expected)
                self.assertEqual(form.click_pairs(), [("a", expected)])
                self.assertEqual(context.prec, 2)
                self.assertEqual(context.traps[decimal.Inexact], trap)
                self.assertFalse(any(context.flags.values()))

    def test_range_value_ignores_decimal_default_context(self):
        html = b'<form><input type="range" name="a" min="12" max="19" step=".5">'
        default = decimal.DefaultContext
        prec, trap = default.prec, default.traps[decimal.Inexact]
        default.prec, default.traps[decimal.Inexact] = 2, True
        try:
            form, = parse_file(BytesIO(html), "http://example.com/")
        finally:
            default.prec, default.traps[decimal.Inexact] = prec, trap
        self.assertEqual(form["a"], "15.5")

    def test_file_names_are_sent_without_multipart(self):
        for method in ("GET", "POST"):
            html = ('<form method="%s"><input type="file" name="f">'
                    '<input name="q" value="1"></form>' % method)
            form, = parse_file(
                BytesIO(html.encode('ascii')), "http://example.com/")

            def check(query, pairs):
                url, data, _ = form.click_request_data()
                if method == "GET":
                    self.assertEqual(url, "http://example.com/?" + query)
                else:
                    self.assertEqual(data, query)
                self.assertEqual(form.click_pairs(), pairs + [("q", "1")])

            check("f=&q=1", [("f", "")])
            # in the order they were added, not sorted by name
            form.add_file(BytesIO(b"data"), filename="b c.txt")
            form.add_file(BytesIO(b"data"), filename="a.txt")
            form.add_file(BytesIO(b"data"))
            check("f=b+c.txt&f=a.txt&f=&q=1",
                  [("f", "b c.txt"), ("f", "a.txt"), ("f", "")])

    def test_line_breaks_are_sent_as_crlf(self):
        html = """<form method="%s" enctype="%s">
            <input type="hidden" name="h&#10;" value="a&#10;b&#13;c&#13;&#10;d">
            <input type="checkbox" name="c" value="a&#10;b" checked>
            <select name="s"><option value="a&#10;b" selected>x</select>
            <textarea name="t"></textarea>
            <button name="b" value="a&#10;b">x</button></form>"""
        urlencoded = "application/x-www-form-urlencoded"
        value = "a%0D%0Ab"
        expected = "h%0D%0A=" + value + "%0D%0Ac%0D%0Ad" + "".join(
            "&%s=%s" % (name, value) for name in "cstb")
        for method in ["GET", "POST"]:
            form, = parse_file(
                BytesIO(html % (method, urlencoded)), "http://example.com/")
            form["t"] = "a\nb"
            url, data, headers = form.click_request_data()
            self.assertEqual(
                url.partition("?")[2] if method == "GET" else data, expected)
            # the value itself is not changed
            self.assertEqual(form["t"], "a\nb")
        form, = parse_file(
            BytesIO(html % ("POST", "multipart/form-data")),
            "http://example.com/")
        form["t"] = "a\nb"
        data = form.click_request_data()[1]
        self.assertIn(
            b'name="h%0D%0A"\r\n\r\na\r\nb\r\nc\r\nd\r\n--', data)
        for name in [b"c", b"s", b"t", b"b"]:
            self.assertIn(
                b'name="' + name + b'"\r\n\r\na\r\nb\r\n--', data)

    def test_line_breaks_are_dropped_from_single_line_fields(self):
        html = """<form method="POST">
            <input name="a" value="x&#13;&#10;y&#10;">
            <input type="password" name="b">
            <input type="search" name="c">
            </form>"""
        form, = parse_file(BytesIO(html), "http://example.com/")
        form["b"] = "secret\n"
        form["c"] = "\r1\n2\r\n"
        self.assertEqual(
            form.click_pairs(), [("a", "xy"), ("b", "secret"), ("c", "12")])
        self.assertEqual(form.click_request_data()[1], "a=xy&b=secret&c=12")
        # the value itself is not changed
        self.assertEqual(form["b"], "secret\n")

    def test_line_breaks_in_bytes_values_are_not_changed(self):
        for control in ['<input name="a">', '<textarea name="a"></textarea>']:
            form, = parse_file(
                BytesIO('<form method="POST">%s</form>' % control),
                "http://example.com/")
            form["a"] = b"x\ny\r"
            self.assertEqual(form.click_request_data()[1], "a=x%0Ay%0D")

    def test_controls_with_empty_name_are_not_sent(self):
        for control in [
                '<input name="" value="1">',
                '<input type="hidden" name="" value="1">',
                '<input type="checkbox" name="" checked>',
                '<input type="radio" name="" value="1" checked>',
                '<input type="file" name="">',
                '<input type="submit" name="" value="1">',
                '<button name="" value="1">x</button>',
                '<textarea name="">x</textarea>',
                '<select name=""><option selected>x</select>',
        ]:
            with self.subTest(control=control):
                form, = parse_file(
                    BytesIO('<form>%s<input name="q" value="2"></form>'
                            % control), "http://example.com/")
                self.assertEqual(form.click_pairs(), [("q", "2")])

    def test_click_image_without_name(self):
        for attrs in ['', 'name=""', 'value="v"', 'name="" value="v"']:
            with self.subTest(attrs=attrs):
                form, = parse_file(
                    BytesIO('<form><input type="image" %s><input name="q">'
                            '</form>' % attrs), "http://example.com/")
                self.assertEqual(form.click_pairs(coord=(3, 4)),
                                 [("x", "3"), ("y", "4"), ("q", "")])
                self.assertEqual(form._pairs(), [("q", "")])

    def test_action_with_fragment(self):
        for method in ["GET", "POST"]:
            data = ('<form action="" method="%s">'
                    '<input type="submit" name="s"/></form>' % method)
            f = BytesIO(data)
            form = parse_file(
                f, "http://example.com/", backwards_compat=False)[0]
            self.assertEqual(
                form.click().get_full_url(),
                "http://example.com/" + (method == "GET" and "?s=Submit" or ""), )

    def test_click_empty_form_by_label(self):
        # http://github.com/jjlee/mechanize/issues#issue/16
        form = make_form_global("")
        assert len(form.controls) == 0
        self.assertRaises(
            mechanize.ControlNotFoundError,
            form.click,
            label="no control has this label")


# }}}


class ContentTypeTests(unittest.TestCase):  # {{{
    def test_content_type(self):
        class OldStyleRequest:
            def __init__(self, url, data=None, hdrs=None):
                self.ah = self.auh = False

            def add_header(self, key, val):
                self.ah = True

        class NewStyleRequest(OldStyleRequest):
            def add_unredirected_header(self, key, val):
                self.auh = True

        class FakeForm(_form_controls.HTMLForm):
            def __init__(self, hdr):
                self.hdr = hdr

            def _request_data(self):
                return "http://example.com", "", [(self.hdr, "spam")]

        for request_class, hdr, auh in [
            (OldStyleRequest, "Foo", False),
            (NewStyleRequest, "Foo", False),
            (OldStyleRequest, "Content-type", False),
            (NewStyleRequest, "Content-type", True),
        ]:
            form = FakeForm(hdr)
            req = form._switch_click("request", request_class)
            self.assertEqual(req.auh, auh)
            self.assertEqual(req.ah, not auh)


# }}}


class FunctionTests(unittest.TestCase):  # {{{
    def test_normalize_line_endings(self):
        def check(text, expected, self=self):
            got = _form.normalize_line_endings(text)
            self.assertEqual(got, expected)

        # unix
        check("foo\nbar", "foo\r\nbar")
        check("foo\nbar\n", "foo\r\nbar\r\n")
        # mac
        check("foo\rbar", "foo\r\nbar")
        check("foo\rbar\r", "foo\r\nbar\r\n")
        # dos
        check("foo\r\nbar", "foo\r\nbar")
        check("foo\r\nbar\r\n", "foo\r\nbar\r\n")

        # inconsistent -- we just blithely convert anything that looks like a
        # line ending to the DOS convention, following Firefox's behaviour when
        # normalizing textarea content
        check("foo\r\nbar\nbaz\rblah\r\n", "foo\r\nbar\r\nbaz\r\nblah\r\n")

        # pathological ;-O
        check("\r\n\n\r\r\r\n", "\r\n" * 5)


# }}}


def CaseInsensitiveDict(items):
    return {k.lower(): value for k, value in items}


class UploadTests(_testcase.TestCase):  # {{{

    def setUp(self):
        _testcase.TestCase.setUp(self)
        import mechanize._form_controls as fc

        def mock_choose_boundary():
            self.boundary_count += 1
            return str(self.boundary_count)

        self.choose_boundary = fc.choose_boundary
        fc.choose_boundary = mock_choose_boundary
        self.boundary_count = 0

    def tearDown(self):
        import mechanize._form_controls as fc
        fc.choose_boundary = self.choose_boundary
        _testcase.TestCase.tearDown(self)

    def test_choose_boundary(self):
        bndy = _form_controls.choose_boundary()
        ii = bndy.find('.')
        self.assertTrue(ii < 0)

    def make_form(self):
        html = """\
<form action="/cgi-bin/upload.cgi" method="POST" enctype="multipart/form-data">
<input type="file" name="data">
<input type="text" name="user" value="nobody">
<br>
<input type="submit">
</form>
"""

        return parse_file(
            BytesIO(html),
            "http://localhost/cgi-bin/upload.cgi",
            backwards_compat=False)[0]

    def test_file_request(self):
        # fill in a file upload form...
        form = self.make_form()
        form["user"] = "john"
        data_control = form.find_control("data")
        data = "blah\nbaz\n"
        data_control.add_file(BytesIO(data))
        # print "data_control._upload_data", data_control._upload_data
        req = form.click()
        self.assertTrue(
            get_header(req, "Content-type").startswith(
                "multipart/form-data; boundary="))
        compare_multipart(self, req)

    def test_quotes_and_newlines_in_filename(self):
        form = self.make_form()
        form.find_control("data").add_file(
            BytesIO(b"data"), filename='a"\r\nX: y.txt')
        self.assertIn(b'name="data"; filename="a%22%0D%0AX: y.txt"\r\n',
                      form.click().get_data())

    def test_quotes_and_newlines_in_field_names(self):
        form = self.make_form()
        for control in form.controls:
            if control.name in ("data", "user"):
                control.__dict__["name"] = control.name + '"\r\n\n\r'
        data = form.click().get_data()
        for name in (b"data", b"user"):
            self.assertIn(
                b'name="' + name + b'%22%0D%0A%0D%0A%0D%0A"', data)

    def test_bytes_filename(self):
        form = self.make_form()
        control = form.find_control("data")
        control.add_file(BytesIO(b"data"), filename=u"\u00e9.txt".encode("utf-8"))
        self.assertIn(u"\u00e9.txt", str(control))
        data = form.click().get_data()
        self.assertIn(u'filename="\u00e9.txt"\r\n'.encode("utf-8"), data)
        self.assertIn(b"Content-Type: text/plain\r\n", data)

    def test_content_type_guessing(self):
        class PathLike(object):
            def __fspath__(self):
                return "x.png"

        for name, filename, expected in (
                # tempfile.TemporaryFile() has a file descriptor as its name
                (3, None, b"application/octet-stream"),
                (3, "x.txt", b"text/plain"),
                (None, "x.txt", b"text/plain"),
                ("tmpfile", "x.txt", b"text/plain"),
                ("x.png", "x.txt", b"image/png"),
                (PathLike(), "x.txt", b"image/png")):
            upload = BytesIO(b"data")
            upload.name = name
            form = self.make_form()
            form.find_control("data").add_file(upload, filename=filename)
            self.assertIn(b"Content-Type: " + expected + b"\r\n",
                          form.click().get_data())

    def test_file_request_with_filename(self):
        # fill in a file upload form...
        form = self.make_form()
        form["user"] = "john"
        data_control = form.find_control("data")
        data = "blah\nbaz\n"
        data_control.add_file(BytesIO(data), filename="afilename")
        req = form.click()
        self.assertTrue(
            get_header(req, "Content-type").startswith(
                "multipart/form-data; boundary="))
        compare_multipart(self, req, filename='afilename')

    def test_multipart_file_request(self):
        # fill in a file upload form...
        form = self.make_form()
        form["user"] = "john"
        data_control = form.find_control("data")
        data = "blah\nbaz\n"
        data_control.add_file(BytesIO(data), filename="filenamea")
        more_data = "rhubarb\nrhubarb\n"
        data_control.add_file(BytesIO(more_data))
        yet_more_data = "rheum\nrhaponicum\n"
        data_control.add_file(BytesIO(yet_more_data), filename="filenamec")
        req = form.click()
        self.assertTrue(
            get_header(req, "Content-type").startswith(
                "multipart/form-data; boundary="))
        self.assertMultiLineEqual(req.get_data().decode('ascii'), '''\
--1\r
Content-Disposition: form-data; name="data"; filename="filenamea"\r
Content-Type: application/octet-stream\r
\r
blah
baz
\r
--1\r
Content-Disposition: form-data; name="data"; filename=""\r
Content-Type: application/octet-stream\r
\r
rhubarb
rhubarb
\r
--1\r
Content-Disposition: form-data; name="data"; filename="filenamec"\r
Content-Type: application/octet-stream\r
\r
rheum
rhaponicum
\r
--1\r
Content-Disposition: form-data; name="user"\r
\r
john\r
--1--\r
''')

    def test_upload_data(self):
        form = self.make_form()
        data = form.click().get_data()
        self.assertTrue(data.startswith(b"--"))

    def test_empty_upload(self):
        # no controls except for INPUT/SUBMIT
        forms = parse_file(
            BytesIO("""<html>
<form method="POST" action="./weird.html" enctype="multipart/form-data">
<input type="submit" name="submit"></input>
</form></html>"""),
            ".",
            backwards_compat=False)
        form = forms[0]
        data = form.click().get_data()
        lines = data.split(b"\r\n")
        self.assertTrue(lines[0].startswith(b"--"))
        self.assertEqual(lines[1],
                         b'Content-Disposition: form-data; name="submit"')
        self.assertEqual(lines[2], b"")
        self.assertEqual(lines[3], b"Submit")
        self.assertTrue(lines[4].startswith(b"--"))

    def test_no_files(self):
        # no files uploaded
        self.monkey_patch(_form_controls, "choose_boundary", lambda: "123")
        forms = parse_file_ex(
            BytesIO("""<html>
<form method="POST" action="spam" enctype="multipart/form-data">
<INPUT type="file" name="spam" />
</form></html>"""), ".")
        form = forms[1]
        data = form.click().get_data()
        self.assertEqual(data, b"""\
--123\r
Content-Disposition: form-data; name="spam"; filename=""\r
Content-Type: application/octet-stream\r
\r
\r
--123--\r
""")


# }}}


class MutationTests(unittest.TestCase):  # {{{
    def test_add_textfield(self):
        form = first_form('<input type="text" name="foo" value="bar" />')
        more = first_form('<input type="text" name="spam" value="eggs" />')
        combined = form.controls + more.controls
        for control in more.controls:
            control.add_to_form(form)
        self.assertEqual(form.controls, combined)

    def test_new_control(self):
        form = first_form('<input type="text" name="foo" value="bar" />')
        form.new_control('hidden', 'newcontrol', {})
        form.fixup()
        form._request_data()


# }}}

if __name__ == "__main__":
    unittest.main()
