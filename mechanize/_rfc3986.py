"""RFC 3986 URI parsing and relative reference resolution / absolutization.

(aka splitting and joining)

Copyright 2006 John J. Lee <jjl@pobox.com>

This code is free software; you can redistribute it and/or modify it under
the terms of the BSD or ZPL 2.1 licenses (see the file LICENSE
included with the distribution).

"""

# XXX Wow, this is ugly.  Overly-direct translation of the RFC ATM.

from __future__ import absolute_import
import re
import unicodedata
from encodings.idna import nameprep

from .polyglot import quote
# def chr_range(a, b):
# return "".join(map(chr, range(ord(a), ord(b)+1)))

# UNRESERVED_URI_CHARS = ("ABCDEFGHIJKLMNOPQRSTUVWXYZ"
# "abcdefghijklmnopqrstuvwxyz"
# "0123456789"
# "-_.~")
# RESERVED_URI_CHARS = "!*'();:@&=+$,/?#[]"
# URI_CHARS = RESERVED_URI_CHARS+UNRESERVED_URI_CHARS+'%'
# this re matches any character that's not in URI_CHARS
BAD_URI_CHARS_RE = re.compile(r"[^A-Za-z0-9\-_.~!*'();:@&=+$,/?%#[\]]")


NON_ASCII_RE = re.compile(u"[^\x00-\x7f]")
BEYOND_ISO_8859_1_RE = re.compile(u"[^\x00-\xff]")
TAB_OR_NEWLINE_RE = re.compile(r"[\t\n\r]")
# Browsers remove these from both ends of a URL
C0_CONTROLS_AND_SPACE = "".join(map(chr, range(0x21)))
SCHEME_RE = re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*):")
# Browsers read a backslash as a slash only in URLs with these schemes
SPECIAL_SCHEMES = frozenset(("http", "https", "ws", "wss", "ftp", "file"))
# What comes before the host name in a URL, and the host name
HOST_RE = re.compile(
    r"^(\s*(?:[a-zA-Z][a-zA-Z0-9+.\-]*:)?//(?:[^/?#]*@)?)([^/?#@:]*)")
IDNA_HOST_RE = re.compile(r"[A-Za-z0-9\-._]+\Z")
# The characters that separate the labels of a host name
LABEL_DOTS_RE = re.compile(u"[.\u3002\uff0e\uff61]")
# Characters that Python's IDNA codec, which implements the 2003 standard,
# replaces or removes, but browsers keep: sharp s (and its capital, which they
# read as the small one), final sigma and the zero width (non-)joiner
KEPT_BY_BROWSERS_RE = re.compile(u"([\xdf\u1e9e\u03c2\u200c\u200d])")
ARABIC_RE = re.compile(u"[\u0620-\u06ff\u0750-\u077f\u08a0-\u08ff]")
# The slashes after the two that introduce a host name
EXTRA_SLASHES_RE = re.compile(r"^(\s*(?:[a-zA-Z][a-zA-Z0-9+.\-]*:)?//)/+")


def url_scheme(url, base_url=None):
    scheme = SCHEME_RE.match(url) or SCHEME_RE.match(base_url or "")
    return "http" if scheme is None else scheme.group(1).lower()


def normalize_separators(url, base_url=None):
    """Read spaces, line breaks and slashes in a URL the way browsers do.

    Spaces and control characters around the URL are ignored, as are tabs and
    line breaks anywhere in it. A backslash is a slash, except in the query and
    fragment, and in URLs such as mailto: and javascript:. More than two
    slashes before a host name are read as two, except in file: URLs. A
    relative URL has the scheme of base_url, and is taken to be a web URL if
    base_url is not given. See
    https://url.spec.whatwg.org/#concept-basic-url-parser
    """
    url = TAB_OR_NEWLINE_RE.sub("", url.strip(C0_CONTROLS_AND_SPACE))
    scheme = url_scheme(url, base_url)
    if scheme in SPECIAL_SCHEMES:
        end = re.search(r"[?#]|$", url).start()
        url = url[:end].replace("\\", "/") + url[end:]
        if scheme != "file":
            url = EXTRA_SLASHES_RE.sub(r"\1", url)
    return url


def clean_url(url, encoding='utf-8', base_url=None):
    """Normalize a URL and percent-encode illegal characters.

    A non-ASCII host name is IDNA encoded in URLs such as http: and ftp:.
    """
    # percent-encode illegal URI characters
    # Trying to come up with test cases for this gave me a headache, revisit
    # when do switch to unicode.
    # Somebody else's comments (lost the attribution):
    # - IE will return you the url in the encoding you send it
    # - Mozilla/Firefox will send you latin-1 if there's no non latin-1
    # characters in your link. It will send you utf-8 however if there are...
    is_unicode = not isinstance(url, bytes)
    if not is_unicode:
        url = url.decode(encoding, "replace")
    url = normalize_separators(url.strip(), base_url)
    match = HOST_RE.match(url)
    if (match and url_scheme(url, base_url) in SPECIAL_SCHEMES and
            NON_ASCII_RE.search(match.group(2))):
        host = _idna_host(match.group(2))
        if host is not None:
            url = match.group(1) + host + url[match.end():]
    # for second param to urllib.quote(), we want URI_CHARS, minus the
    # 'always_safe' characters that urllib.quote() never percent-encodes
    ans = quote(url.encode(encoding), "!*'();:@&=+$,/?%#[]~")
    if is_unicode and isinstance(ans, bytes):
        ans = ans.decode(encoding)
    return ans


def _check_joiners(label):
    """Raise UnicodeError if a joiner is where browsers do not allow one."""
    for i, char in enumerate(label):
        if char not in u"\u200c\u200d":
            continue
        # after a virama
        if i and unicodedata.combining(label[i - 1]) == 9:
            continue
        # A non-joiner between Arabic letters, as in Persian. This is looser
        # than browsers, which look at how the two letters join.
        if (char == u"\u200c" and 0 < i < len(label) - 1 and
                ARABIC_RE.match(label[i - 1]) and
                ARABIC_RE.match(label[i + 1])):
            continue
        raise UnicodeError("joiner not allowed here")


def idna_label(label):
    """The ASCII form of one label of a host name, as browsers encode it.

    Raises UnicodeError if there is none.
    """
    if not KEPT_BY_BROWSERS_RE.search(label):
        return label.encode("idna").decode("ascii")
    parts = KEPT_BY_BROWSERS_RE.split(label)
    parts[::2] = map(nameprep, parts[::2])
    label = unicodedata.normalize(
        "NFC", u"".join(parts).replace(u"\u1e9e", u"\xdf"))
    _check_joiners(label)
    ascii_label = "xn--" + label.encode("punycode").decode("ascii")
    if len(ascii_label) > 63:
        raise UnicodeError("label too long")
    return ascii_label


def _idna_host(name):
    try:
        ascii_name = ".".join(map(idna_label, LABEL_DOTS_RE.split(name)))
    except UnicodeError:
        return None
    # IDNA turns some characters into ones such as "/", which would change
    # which host the URL is for
    return ascii_name if IDNA_HOST_RE.match(ascii_name) else None


def idna_host(host):
    """The ASCII form of a host name read from an HTTP header.

    The name is taken to be UTF-8, or ISO-8859-1 if it is not valid UTF-8. It
    is returned unchanged if it has no ASCII form.
    """
    try:
        name = host.encode("iso-8859-1").decode("utf-8")
    except UnicodeDecodeError:
        name = host
    ascii_name = _idna_host(name)
    return host if ascii_name is None else ascii_name


def percent_encode_non_ascii(text):
    return NON_ASCII_RE.sub(lambda m: "%%%02X" % ord(m.group()), text)


def clean_header_url(url):
    """Like clean_url(), for a URL from an HTTP header.

    A non-ASCII host name is IDNA encoded. Elsewhere, the bytes that the
    server sent are percent-encoded, whatever their encoding is. Header values
    are decoded as ISO-8859-1.
    """
    if BEYOND_ISO_8859_1_RE.search(url):
        # it was not read from a response
        return clean_url(url)
    url = normalize_separators(url)
    match = HOST_RE.match(url)
    if match and NON_ASCII_RE.search(match.group(2)):
        url = (percent_encode_non_ascii(match.group(1)) +
               idna_host(match.group(2)) + url[match.end():])
    return clean_url(percent_encode_non_ascii(url))


def is_clean_uri(uri):
    """
    >>> is_clean_uri("ABC!")
    True
    >>> is_clean_uri(u"ABC!")
    True
    >>> is_clean_uri("ABC|")
    False
    >>> is_clean_uri(u"ABC|")
    False
    >>> is_clean_uri("http://example.com/0")
    True
    >>> is_clean_uri(u"http://example.com/0")
    True
    """
    # note module re treats bytestrings as through they were decoded as latin-1
    # so this function accepts both unicode and bytestrings
    return not bool(BAD_URI_CHARS_RE.search(uri))


SPLIT_MATCH = re.compile(
    r"^(([^:/?#]+):)?(//([^/?#]*))?([^?#]*)(\?([^#]*))?(#(.*))?").match


def urlsplit(absolute_uri):
    """Return scheme, authority, path, query, fragment."""
    match = SPLIT_MATCH(absolute_uri)
    if match:
        g = match.groups()
        return g[1], g[3], g[4], g[6], g[8]


def urlunsplit(parts):
    scheme, authority, path, query, fragment = parts
    r = []
    append = r.append
    if scheme is not None:
        append(scheme)
        append(":")
    if authority is not None:
        append("//")
        append(authority)
    append(path)
    if query is not None:
        append("?")
        append(query)
    if fragment is not None:
        append("#")
        append(fragment)
    return "".join(r)


def urljoin(base_uri, uri_reference):
    """Join a base URI with a URI reference and return the resulting URI.

    See RFC 3986.
    """
    return urlunsplit(urljoin_parts(urlsplit(base_uri),
                                    urlsplit(uri_reference)))

# oops, this doesn't do the same thing as the literal translation
# from the RFC below
# import posixpath
# def urljoin_parts(base_parts, reference_parts):
#     scheme, authority, path, query, fragment = base_parts
#     rscheme, rauthority, rpath, rquery, rfragment = reference_parts

# compute target URI path
# if rpath == "":
#         tpath = path
# else:
#         tpath = rpath
# if not tpath.startswith("/"):
#             tpath = merge(authority, path, tpath)
#         tpath = posixpath.normpath(tpath)

# if rscheme is not None:
# return (rscheme, rauthority, tpath, rquery, rfragment)
# elif rauthority is not None:
# return (scheme, rauthority, tpath, rquery, rfragment)
# elif rpath == "":
# if rquery is not None:
#             tquery = rquery
# else:
#             tquery = query
# return (scheme, authority, tpath, tquery, rfragment)
# else:
# return (scheme, authority, tpath, rquery, rfragment)


def urljoin_parts(base_parts, reference_parts):
    scheme, authority, path, query, fragment = base_parts
    rscheme, rauthority, rpath, rquery, rfragment = reference_parts

    if rscheme == scheme:
        rscheme = None

    if rscheme is not None:
        tscheme, tauthority, tpath, tquery = (
            rscheme, rauthority, remove_dot_segments(rpath), rquery)
    else:
        if rauthority is not None:
            tauthority, tpath, tquery = (
                rauthority, remove_dot_segments(rpath), rquery)
        else:
            if rpath == "":
                tpath = path
                if rquery is not None:
                    tquery = rquery
                else:
                    tquery = query
            else:
                if rpath.startswith("/"):
                    tpath = remove_dot_segments(rpath)
                else:
                    tpath = merge(authority, path, rpath)
                    tpath = remove_dot_segments(tpath)
                tquery = rquery
            tauthority = authority
        tscheme = scheme
    tfragment = rfragment
    return (tscheme, tauthority, tpath, tquery, tfragment)

# um, something *vaguely* like this is what I want, but I have to generate
# lots of test cases first, if only to understand what it is that
# remove_dot_segments really does...
# def remove_dot_segments(path):
# if path == '':
# return ''
#     comps = path.split('/')
#     new_comps = []
# for comp in comps:
# if comp in ['.', '']:
# if not new_comps or new_comps[-1]:
# new_comps.append('')
# continue
# if comp != '..':
# new_comps.append(comp)
# elif new_comps:
# new_comps.pop()
# return '/'.join(new_comps)


def remove_dot_segments(path):
    r = []
    while path:
        # A
        if path.startswith("../"):
            path = path[3:]
            continue
        if path.startswith("./"):
            path = path[2:]
            continue
        # B
        if path.startswith("/./"):
            path = path[2:]
            continue
        if path == "/.":
            path = "/"
            continue
        # C
        if path.startswith("/../"):
            path = path[3:]
            if r:
                r.pop()
            continue
        if path == "/..":
            path = "/"
            if r:
                r.pop()
            continue
        # D
        if path == ".":
            path = path[1:]
            continue
        if path == "..":
            path = path[2:]
            continue
        # E
        start = 0
        if path.startswith("/"):
            start = 1
        ii = path.find("/", start)
        if ii < 0:
            ii = None
        r.append(path[:ii])
        if ii is None:
            break
        path = path[ii:]
    return "".join(r)


def merge(base_authority, base_path, ref_path):
    # XXXX Oddly, the sample Perl implementation of this by Roy Fielding
    # doesn't even take base_authority as a parameter, despite the wording in
    # the RFC suggesting otherwise.  Perhaps I'm missing some obvious identity.
    # if base_authority is not None and base_path == "":
    if base_path == "":
        return "/" + ref_path
    ii = base_path.rfind("/")
    if ii >= 0:
        return base_path[:ii + 1] + ref_path
    return ref_path


if __name__ == "__main__":
    import doctest
    doctest.testmod()
