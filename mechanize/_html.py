from __future__ import absolute_import

import codecs
import copy
import re

import webencodings

from ._form import _iter_elements, parse_forms, resolve_base_url
from ._headersutil import is_html as _is_html
from ._headersutil import split_header_words
from ._rfc3986 import clean_url, urljoin
from .polyglot import is_string

DEFAULT_ENCODING = "utf-8"

# from the names of Python's codecs to those of browsers
_browser_names = {
    webencodings.lookup(name).codec_info.name: name
    for name in webencodings.LABELS.values()}


def parser_missed_declaration(raw):
    """Return True if the page was read without regard to any <meta> element
    that declares its encoding"""
    # html5lib reads the page again if it finds one later, html5-parser only
    # looks at the start of the page
    try:
        from html5_parser import check_for_meta_charset
    except Exception:
        return False
    return check_for_meta_charset(raw) is None


def find_declared_encoding(root, raw):
    """Return the encoding that a page declares or None.

    :param root: The parsed page or None if it is not HTML
    :param raw: The source of the page
    """
    for meta in () if root is None else root.iter('meta'):
        encoding = meta.get('charset')
        if (encoding is None and
                meta.get('http-equiv', '').strip().lower() == 'content-type'):
            m = re.search(
                r'''charset\s*=\s*(?:["']\s*)?([^\s;"']+)''',
                meta.get('content', ''), flags=re.IGNORECASE)
            encoding = m and m.group(1)
        encoding = encoding and find_text_encoding(encoding.strip())
        if encoding:
            return encoding
    # the parsers drop the XML declaration
    prefix = raw[:50*1024]
    if isinstance(prefix, bytes):
        prefix = prefix.decode('latin-1')
    m = re.search(
        r'''<\?[^<>]+?encoding\s*=\s*['"]([^'"<>]*)['"]''',
        prefix, flags=re.IGNORECASE)
    if m is not None:
        return find_text_encoding(m.group(1))


def elem_text(elem):
    if elem.text:
        yield elem.text
    for child in elem:
        # the contents of a template are not part of the text
        if not (is_string(child.tag) and child.tag.lower() == 'template'):
            for text in elem_text(child):
                yield text
        if child.tail:
            yield child.tail


def iterlinks(root, base_url):
    link_tags = {"a": "href", "area": "href", "iframe": "src"}
    base_url = resolve_base_url(root, base_url)
    # links in shadow roots can be followed, those in other templates cannot
    for tag in _iter_elements(root, ('template',), set()):
        q = tag.tag.lower()
        attr = link_tags.get(q)
        if attr is not None:
            val = tag.get(attr)
            if val:
                url = clean_url(val, base_url=base_url)
                yield Link(base_url, url,
                           compress_whitespace(u''.join(elem_text(tag))), q,
                           tag.items())


def compress_whitespace(text):
    return re.sub(r'\s+', ' ', text or '').strip()


def lookup_codec(name):
    """Like codecs.lookup(), without the codecs that Python gets from iconv.

    Python 3.16 has them for any name that the C library knows, which differs
    between systems, and for names such as unicode they are not what browsers
    mean.
    """
    codec = codecs.lookup(name)
    module = getattr(codec.incrementaldecoder, '__module__', None)
    if module == 'encodings._iconv_codecs':
        raise LookupError('unknown encoding: ' + name)
    return codec


def is_text_encoding(name):
    """Return True if name is a codec that can be used to encode text."""
    try:
        # the undefined codec is a text encoding that always fails
        codec = lookup_codec(name)
        u''.encode(name)
        return getattr(codec, '_is_text_encoding', True)
    except (LookupError, ValueError):
        return False


def find_text_encoding(name):
    """Return a name of the encoding that Python knows, or None."""
    if is_text_encoding(name):
        return name
    # browsers know more names than Python, for example x-sjis
    encoding = webencodings.lookup(name)
    if encoding is not None:
        for name in (encoding.name, encoding.codec_info.name):
            if is_text_encoding(name):
                return name


def find_browser_name(encoding):
    """Return the name that browsers have for encoding, or encoding itself if
    there is none."""
    if webencodings.lookup(encoding) is None:
        # Python knows more spellings than browsers, for example ujis
        try:
            codec = lookup_codec(encoding).name
        except (LookupError, ValueError):
            return encoding
        for name in (_browser_names.get(codec), codec,
                     codec.replace('_', '-')):
            if name and webencodings.lookup(name):
                return name
    return encoding


def find_bom_encoding(raw):
    for bom, encoding in (
        (codecs.BOM_UTF8, 'utf-8'),
        (codecs.BOM_UTF16_LE, 'utf-16-le'),
        (codecs.BOM_UTF16_BE, 'utf-16-be'),
    ):
        if raw.startswith(bom):
            return encoding


def get_encoding_from_response(response, verify=True):
    # HTTPEquivProcessor may be in use, so both HTTP and HTTP-EQUIV
    # headers may be in the response.  HTTP-EQUIV headers come last,
    # so try in order from first to last.
    if response:
        for ct in response.info().getheaders("content-type"):
            # the slice copes with a blank header, which has no words
            for pairs in split_header_words([ct])[:1]:
                for k, v in pairs:
                    # v is None for a charset without a value
                    if k.lower() == "charset" and v is not None:
                        if not verify:
                            return v
                        encoding = find_text_encoding(v)
                        if encoding is not None:
                            return encoding


class EncodingFinder:
    def __init__(self, default_encoding):
        self._default_encoding = default_encoding

    def encoding(self, response):
        return get_encoding_from_response(response) or self._default_encoding


class ResponseTypeFinder:
    def __init__(self, allow_xhtml):
        self._allow_xhtml = allow_xhtml

    def is_html(self, response, encoding):
        ct_hdrs = response.info().getheaders("content-type")
        url = response.geturl()
        # XXX encoding
        return _is_html(ct_hdrs, url, self._allow_xhtml)


class Link:
    '''
    A link in a HTML document

    :ivar absolute_url: The absolutized link URL
    :ivar url: The link URL
    :ivar base_url: The base URL against which this link is resolved
    :ivar text: The link text
    :ivar tag: The link tag name
    :ivar attrs: The tag attributes

    '''
    def __init__(self, base_url, url, text, tag, attrs):
        assert None not in [url, tag, attrs]
        self.base_url = base_url
        self.absolute_url = urljoin(base_url, url)
        self.url, self.text, self.tag, self.attrs = url, text, tag, attrs
        self.text = self.text

    def __eq__(self, other):
        try:
            for name in "url", "text", "tag":
                if getattr(self, name) != getattr(other, name):
                    return False
            if dict(self.attrs) != dict(other.attrs):
                return False
        except AttributeError:
            return False
        return True

    def __ne__(self, other):
        return not self.__eq__(other)

    def __repr__(self):
        return "Link(base_url=%r, url=%r, text=%r, tag=%r, attrs=%r)" % (
            self.base_url, self.url, self.text, self.tag, self.attrs)


def content_parser(data,
                   url=None,
                   response_info=None,
                   transport_encoding=None,
                   default_encoding=DEFAULT_ENCODING,
                   is_html=True):
    '''
    Parse data (a bytes object) into an etree representation such as
    :py:mod:`xml.etree.ElementTree` or `lxml.etree`

    :param bytes data: The data to parse
    :param url: The URL of the document being parsed or None
    :param response_info: Information about the document
        (contains all HTTP headers as :class:`HTTPMessage`)
    :param transport_encoding: The character encoding for the document being
        parsed as specified in the HTTP headers or None.
    :param default_encoding: The character encoding to use if no encoding
        could be detected and no transport_encoding is specified
    :param is_html: If the document is to be parsed as HTML.
    '''
    if not is_html:
        return
    try:
        from html5_parser import (
            check_for_meta_charset, detect_encoding, parse)
    except Exception:
        from html5lib import parse
        kw = {'namespaceHTMLElements': False}
        if isinstance(data, bytes):
            if transport_encoding:
                # html5lib only knows the names that browsers know
                kw['transport_encoding'] = find_browser_name(
                    transport_encoding)
            # html5lib otherwise assumes windows-1252, but keep that for data
            # that is not valid in the default encoding
            if can_decode(data, default_encoding):
                kw['default_encoding'] = default_encoding
        return parse(data, **kw)
    else:
        if isinstance(data, bytes):
            # as in browsers, an encoding that cannot be used is ignored
            if transport_encoding and not can_decode_page(transport_encoding):
                transport_encoding = None
            # as in browsers, a byte order mark wins over the given encoding
            transport_encoding = (
                find_bom_encoding(data) or transport_encoding or
                check_for_meta_charset(data) or detect_encoding(data) or
                default_encoding)
            # html5-parser reads these without decoding them first
            if transport_encoding and transport_encoding.lower() not in (
                    'utf-8', 'utf8', 'ascii'):
                data = decode_page(data, transport_encoding)
        return parse(data, transport_encoding=transport_encoding)


def decode_page(data, encoding):
    """Decode a page like browsers do.

    They read many encodings as a larger one, for example iso-8859-1 as
    windows-1252 and gb2312 as gbk, and replace damaged characters.
    html5-parser raises an error in both cases.
    """
    known = webencodings.lookup(encoding)
    if known is None or known.name == 'replacement':
        # browsers don't read pages in these encodings at all
        codec = lookup_codec(encoding)
    else:
        codec = known.codec_info
    return codec.decode(data, 'replace')[0]


def can_decode_page(encoding):
    """Return True if decode_page() can use encoding."""
    # codecs such as hex and base64 do not decode to text
    if not (webencodings.lookup(encoding) or is_text_encoding(encoding)):
        return False
    try:
        # idna is a text encoding that cannot replace damaged characters
        decode_page(b'', encoding)
    except (LookupError, ValueError):
        return False
    return True


def can_decode(data, encoding):
    try:
        data.decode(encoding)
    except UnicodeDecodeError:
        return False
    return True


def get_title(root):
    for title in _iter_elements(root, ('template',)):
        if title.tag != 'title':
            continue
        text = compress_whitespace(title.text)
        if text:
            return text


lazy = object()


class Factory:
    """Factory for forms, links, etc.

    This interface may expand in future.

    Public methods:

    set_request_class(request_class)
    set_response(response)
    forms()
    links()

    Public attributes:

    Note that accessing these attributes may raise ParseError.

    encoding: string specifying the encoding of response if it contains a text
     document (this value is left unspecified for documents that do not have
     an encoding, e.g. an image file)
    is_html: true if response contains an HTML document (XHTML may be
     regarded as HTML too)
    title: page title, or None if no title or not HTML
    global_form: form object containing all controls that are not descendants
     of any FORM element, or None if the forms_factory does not support
     supplying a global form

    """

    def __init__(
            self,
            default_encoding=DEFAULT_ENCODING,
            allow_xhtml=False, ):
        """

        Pass keyword arguments only.

        """
        self._encoding_finder = EncodingFinder(default_encoding)
        self.form_encoding = default_encoding
        self._response_type_finder = ResponseTypeFinder(
            allow_xhtml=allow_xhtml)
        self._content_parser = content_parser
        self._current_forms = self._current_links = self._current_title = lazy
        self._current_global_form = self._root = lazy
        self._raw_data = b''
        self.is_html, self.encoding = False, DEFAULT_ENCODING

        self.set_response(None)

    def set_content_parser(self, val):
        self._content_parser = val

    def set_request_class(self, request_class):
        """Set request class (mechanize.Request by default).

        HTMLForm instances returned by .forms() will return instances of this
        class when .click()ed.

        """
        self._request_class = request_class

    def set_response(self, response):
        """Set response.

        The response must either be None or implement the same interface as
        objects returned by mechanize.urlopen().

        """
        self._response = copy.copy(response)
        self._current_forms = self._current_links = self._current_title = lazy
        self._current_global_form = self._root = lazy
        self.encoding = self._encoding_finder.encoding(self._response)
        self.is_html = self._response_type_finder.is_html(
            self._response, self.encoding) if self._response else False

    @property
    def root(self):
        if self._root is lazy:
            response = self._response
            raw = self._response.read() if self._response else b''
            default_encoding = self._encoding_finder._default_encoding
            # as in browsers, a byte order mark overrides the HTTP headers
            transport_encoding = (
                find_bom_encoding(raw) or
                get_encoding_from_response(response))
            self._root = self._content_parser(
                raw,
                url=response.geturl() if response else None,
                response_info=response.info() if response else None,
                default_encoding=default_encoding,
                is_html=self.is_html,
                transport_encoding=transport_encoding)
            # forms use the same encoding as the page itself is read with
            declared_in = self._root
            if (self._content_parser is content_parser and
                    parser_missed_declaration(raw)):
                declared_in = None  # only look for an XML declaration
            self.form_encoding = (
                transport_encoding or
                find_declared_encoding(declared_in, raw) or default_encoding)
        return self._root

    @property
    def title(self):
        if self._current_title is lazy:
            self._current_title = get_title(
                self.root) if self.root is not None else None
        return self._current_title or u''

    @property
    def global_form(self):
        if self._current_global_form is lazy:
            self.forms()
        return self._current_global_form

    def forms(self):
        """ Return tuple of HTMLForm-like objects. """
        # this implementation sets .global_form as a side-effect
        if self._current_forms is lazy:
            self._current_forms, self._current_global_form = self._get_forms()
        return self._current_forms

    def links(self):
        """Return tuple of mechanize.Link-like objects.  """
        if self._current_links is lazy:
            self._current_links = self._get_links()
        return self._current_links

    def _get_links(self):
        if self.root is None:
            return ()
        return tuple(iterlinks(self.root, self._response.geturl()))

    def _get_forms(self):
        if self.root is None:
            return (), None
        return parse_forms(self.root,
                           self._response.geturl(), self._request_class, encoding=self.form_encoding)
