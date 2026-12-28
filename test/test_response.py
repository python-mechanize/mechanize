"""Tests for mechanize._response.seek_wrapper and friends."""

import copy
import gc
import gzip
from io import BytesIO
from json import JSONDecodeError
from unittest import TestCase
from urllib.response import addinfourl

import mechanize
from mechanize._gzip import create_gzip_decompressor
from mechanize._response import closeable_response, make_headers


class TestUnSeekable:
    def __init__(self, text):
        if not isinstance(text, bytes):
            text = text.encode('utf-8')
        self._file = BytesIO(text)
        self.log = []

    def tell(self):
        return self._file.tell()

    def seek(self, offset, whence=0):
        assert False

    def read(self, size=-1):
        self.log.append(("read", size))
        return self._file.read(size)

    def readline(self, size=-1):
        self.log.append(("readline", size))
        return self._file.readline(size)

    def readlines(self, sizehint=-1):
        self.log.append(("readlines", sizehint))
        return self._file.readlines(sizehint)


class TestUnSeekableResponse(TestUnSeekable):
    def __init__(self, text, headers):
        TestUnSeekable.__init__(self, text)
        self.code = 200
        self.msg = "OK"
        self.headers = headers
        self.url = "http://example.com/"

    def geturl(self):
        return self.url

    def info(self):
        return self.headers

    def close(self):
        pass


class SeekableTests(TestCase):

    def testReadlineBoundedPosition(self):
        from mechanize._response import seek_wrapper
        data = b"a\nbb\nccc"
        for size in (1, 2, 3, 100):
            expected = BytesIO(data)
            response = seek_wrapper(TestUnSeekable(data))
            for _ in range(len(data) + 1):
                self.assertEqual(response.readline(size), expected.readline(size))
                self.assertEqual(response.tell(), expected.tell())
            response.seek(0)
            self.assertEqual(response.read(), data)

    def testReadlineNegativeSize(self):
        from mechanize._response import seek_wrapper
        for size in (-1, -2, -100):
            response = seek_wrapper(TestUnSeekable(b"a\nbb\n"))
            self.assertEqual(response.readline(size), b"a\n")
            self.assertEqual(response.tell(), 2)
            self.assertEqual(response.read(), b"bb\n")

    def testReadlineZeroDoesNotRead(self):
        from mechanize._response import seek_wrapper
        stream = TestUnSeekable(b"a\nbb\n")
        response = seek_wrapper(stream)
        self.assertEqual(response.readline(0), b"")
        self.assertEqual(response.tell(), 0)
        self.assertEqual(stream.log, [])

    def testReadlineUsesCachedLines(self):
        from mechanize._response import seek_wrapper
        stream = TestUnSeekable(b"a\nbb\nccc")
        response = seek_wrapper(stream)
        # bounded reads within a line only read that line from the stream
        self.assertEqual(response.readline(1), b"a")
        self.assertEqual(response.readline(1), b"\n")
        self.assertEqual(response.readline(1), b"b")
        self.assertEqual(stream.log, [("readline", -1), ("readline", -1)])
        self.assertEqual(response.readline(), b"b\n")
        # lines already in the cache are not read again from the stream
        del stream.log[:]
        response.seek(0)
        self.assertEqual(response.readline(), b"a\n")
        self.assertEqual(response.readline(), b"bb\n")
        self.assertEqual(stream.log, [])
        # incomplete final line, then EOF
        self.assertEqual(response.readline(), b"ccc")
        self.assertEqual(response.readline(), b"")
        self.assertTrue(response.read_complete)
        del stream.log[:]
        # once the stream is exhausted it is not read again
        response.seek(2)
        self.assertEqual(list(response), [b"bb\n", b"ccc"])
        self.assertEqual(stream.log, [])

    def testReadAfterEOFUsesCache(self):
        from mechanize._response import seek_wrapper
        stream = TestUnSeekable(b"abcdef")
        response = seek_wrapper(stream)
        self.assertEqual(response.read(), b"abcdef")
        self.assertTrue(response.read_complete)
        del stream.log[:]
        self.assertEqual(response.read(), b"")
        self.assertEqual(response.read(10), b"")
        response.seek(2)
        self.assertEqual(response.read(10), b"cdef")
        response.seek(1)
        self.assertEqual(response.read(), b"bcdef")
        self.assertEqual(response.tell(), 6)
        self.assertEqual(stream.log, [])

    def testReadNegativeOrNoneSize(self):
        from mechanize._response import seek_wrapper
        for size in (None, -2, -100):
            response = seek_wrapper(TestUnSeekable(b"abcdef"))
            self.assertEqual(response.read(3), b"abc")
            self.assertEqual(response.read(size), b"def")
            self.assertEqual(response.tell(), 6)
            response.seek(1)
            self.assertEqual(response.read(size), b"bcdef")
            self.assertEqual(response.tell(), 6)

    text = b"""\
The quick brown fox
jumps over the lazy

dog.

"""
    text_lines = list(map(lambda line: line + b"\n", text.split(b"\n")[:-1]))

    def testSeekable(self):
        from mechanize._response import seek_wrapper
        text = self.text
        for ii in range(1, 6):
            fh = TestUnSeekable(text)
            sfh = seek_wrapper(fh)
            test = getattr(self, "_test%d" % ii)
            test(sfh)

        # copies have independent seek positions
        fh = TestUnSeekable(text)
        sfh = seek_wrapper(fh)
        self._testCopy(sfh)

    def _testCopy(self, sfh):
        sfh2 = copy.copy(sfh)
        sfh.read(10)
        text = self.text
        self.assertEqual(sfh2.read(10), text[:10])
        sfh2.seek(5)
        self.assertEqual(sfh.read(10), text[10:20])
        self.assertEqual(sfh2.read(10), text[5:15])
        sfh.seek(0)
        sfh2.seek(0)
        return sfh2

    def _test1(self, sfh):
        text = self.text
        text_lines = self.text_lines
        assert sfh.read(10) == text[:10]  # calls fh.read
        assert sfh.log[-1] == ("read", 10)  # .log delegated to fh
        sfh.seek(0)  # doesn't call fh.seek
        assert sfh.read(10) == text[:10]  # doesn't call fh.read
        assert len(sfh.log) == 1
        sfh.seek(0)
        assert sfh.read(5) == text[:5]  # read only part of cached data
        assert len(sfh.log) == 1
        sfh.seek(0)
        assert sfh.read(25) == text[:25]  # calls fh.read
        assert sfh.log[1] == ("read", 15)
        lines = []
        sfh.seek(-1, 1)
        while 1:
            ln = sfh.readline()
            if not ln:
                break
            lines.append(ln)
        assert lines == [b"s over the lazy\n"] + text_lines[2:]
        assert sfh.log[2:] == [("readline", -1)] * 5
        sfh.seek(0)
        lines = []
        while 1:
            ln = sfh.readline()
            if not ln:
                break
            lines.append(ln)
        assert lines == text_lines

    def _test2(self, sfh):
        text = self.text
        sfh.read(5)
        sfh.seek(0)
        assert sfh.read() == text
        assert not sfh.read()
        sfh.seek(0)
        assert sfh.read() == text
        sfh.seek(0)
        assert sfh.readline(5) == b"The q"
        assert sfh.read() == text[5:]
        sfh.seek(0)
        assert sfh.readline(5) == b"The q"
        assert sfh.readline() == b"uick brown fox\n"

    def _test3(self, sfh):
        text_lines = self.text_lines
        sfh.read(25)
        sfh.seek(-1, 1)
        self.assertEqual(sfh.readlines(),
                         [b"s over the lazy\n"] + text_lines[2:])
        sfh.seek(0)
        assert sfh.readlines() == text_lines

    def _test4(self, sfh):
        text_lines = self.text_lines
        count = 0
        limit = 10
        while count < limit:
            if count == 5:
                self.assertIsNone(next(sfh, None))
                break
            else:
                self.assertEqual(next(sfh), text_lines[count])
            count += 1
        else:
            assert False, "iterator not exhausted"

    def _test5(self, sfh):
        text = self.text
        sfh.read(10)
        sfh.seek(5)
        self.assertTrue(sfh.invariant())
        sfh.seek(0, 2)
        self.assertTrue(sfh.invariant())
        sfh.seek(0)
        self.assertEqual(sfh.read(), text)

    def testRelativeSeekForward(self):
        from mechanize._response import seek_wrapper
        response = seek_wrapper(TestUnSeekable(b"0123456789"))
        response.seek(4, 1)
        self.assertEqual(response.tell(), 4)
        self.assertEqual(response.read(2), b"45")
        response.seek(10, 1)
        self.assertEqual(response.tell(), 16)
        self.assertEqual(response.read(), b"")
        response.seek(-13, 1)
        self.assertEqual(response.tell(), 3)
        self.assertEqual(response.read(2), b"34")

    def testRelativeSeekBeforeStartPreservesPosition(self):
        from mechanize._response import seek_wrapper
        response = seek_wrapper(TestUnSeekable(b"0123456789"))
        self.assertEqual(response.read(3), b"012")
        self.assertRaises(ValueError, response.seek, -4, 1)
        self.assertEqual(response.tell(), 3)
        self.assertEqual(response.read(2), b"34")
        response.seek(-5, 1)
        self.assertEqual(response.tell(), 0)
        self.assertEqual(response.read(2), b"01")

    def testSeekFromEnd(self):
        from mechanize._response import seek_wrapper
        response = seek_wrapper(TestUnSeekable(b"0123456789"))
        response.seek(3, 2)
        self.assertEqual(response.tell(), 7)
        self.assertEqual(response.read(), b"789")
        response.seek(10, 2)
        self.assertEqual(response.tell(), 0)
        self.assertEqual(response.read(2), b"01")

    def testSeekFromEndBeforeStartPreservesPosition(self):
        from mechanize._response import seek_wrapper
        response = seek_wrapper(TestUnSeekable(b"0123456789"))
        self.assertEqual(response.read(3), b"012")
        self.assertRaises(ValueError, response.seek, 11, 2)
        self.assertEqual(response.tell(), 3)
        self.assertEqual(response.read(2), b"34")

    def testSeekAfterWrappedFileClosed(self):
        from mechanize._response import seek_wrapper
        response = seek_wrapper(BytesIO(b"0123456789"))
        self.assertEqual(response.read(), b"0123456789")
        response.wrapped.close()
        response.seek(3, 2)
        self.assertEqual(response.tell(), 7)
        self.assertEqual(response.read(), b"789")
        response.seek(20)
        self.assertEqual(response.tell(), 20)
        self.assertEqual(response.read(), b"")

    def testReadlinesAfterWrappedFileClosed(self):
        from mechanize._response import seek_wrapper
        response = seek_wrapper(BytesIO(b"one\ntwo\nthree"))
        self.assertEqual(response.read(), b"one\ntwo\nthree")
        response.wrapped.close()
        response.seek(4)
        self.assertEqual(response.readlines(1), [b"two\n"])
        self.assertEqual(response.tell(), 8)
        self.assertEqual(response.readlines(), [b"three"])
        self.assertEqual(response.readlines(), [])

    def testSetDataThenSeekFromEnd(self):
        # set_data() closes the wrapped file, so seeking must not read it again
        from mechanize import response_seek_wrapper

        class ClosingResponse(BytesIO):
            def info(self):
                return {}

            def geturl(self):
                return "http://example.com/"

        response = response_seek_wrapper(ClosingResponse(b"original"))
        response.set_data(b"replaced")
        response.seek(3, 2)
        self.assertEqual(response.readlines(), [b"ced"])
        response.seek(3, 2)
        self.assertEqual(response.read(), b"ced")

    def testResponseSeekWrapper(self):
        from mechanize import response_seek_wrapper
        hdrs = {"Content-type": "text/html"}
        r = TestUnSeekableResponse(self.text, hdrs)
        rsw = response_seek_wrapper(r)
        rsw2 = self._testCopy(rsw)
        self.assertTrue(rsw is not rsw2)
        self.assertEqual(rsw.info(), rsw2.info())
        self.assertTrue(rsw.info() is not rsw2.info())

        # should be able to close already-closed object
        rsw2.close()
        rsw2.close()

    def testSetResponseData(self):
        from mechanize import response_seek_wrapper
        r = TestUnSeekableResponse(self.text, {'blah': 'yawn'})
        rsw = response_seek_wrapper(r)
        rsw.set_data(b"""\
A Seeming somwhat more than View;
  That doth instruct the Mind
  In Things that ly behind,
""")
        self.assertEqual(rsw.read(9), b"A Seeming")
        self.assertEqual(rsw.read(13), b" somwhat more")
        rsw.seek(0)
        self.assertEqual(rsw.read(9), b"A Seeming")
        self.assertEqual(rsw.readline(), b" somwhat more than View;\n")
        rsw.seek(0)
        self.assertEqual(rsw.readline(),
                         b"A Seeming somwhat more than View;\n")
        rsw.seek(-1, 1)
        self.assertEqual(rsw.read(7), b"\n  That")

        r = TestUnSeekableResponse(self.text, {'blah': 'yawn'})
        rsw = response_seek_wrapper(r)
        rsw.set_data(self.text)
        self._test2(rsw)
        rsw.seek(0)
        self._test4(rsw)

    def testGetResponseData(self):
        from mechanize import response_seek_wrapper
        r = TestUnSeekableResponse(self.text, {'blah': 'yawn'})
        rsw = response_seek_wrapper(r)

        self.assertEqual(rsw.get_data(), self.text)
        self._test2(rsw)
        rsw.seek(0)
        self._test4(rsw)


class ResponseJSONTests(TestCase):

    def test_json_preserves_partial_read_position(self):
        body = b'{"name": "mechanize", "items": [1, null]}'
        response = mechanize.make_response(body, [])
        self.addCleanup(response.close)
        self.assertEqual(response.read(5), body[:5])
        self.assertEqual(response.json(), {"name": "mechanize", "items": [1, None]})
        self.assertEqual(response.tell(), 5)
        self.assertEqual(response.read(), body[5:])
        self.assertEqual(response.json(), {"name": "mechanize", "items": [1, None]})
        self.assertEqual(response.tell(), len(body))

    def test_json_decodes_unicode(self):
        for encoding in ('utf-8', 'utf-16', 'utf-32'):
            with self.subTest(encoding=encoding):
                response = mechanize.make_response('"caf\u00e9"'.encode(encoding), [])
                self.addCleanup(response.close)
                self.assertEqual(response.json(), 'caf\u00e9')
                self.assertEqual(response.tell(), 0)

    def test_invalid_json_preserves_read_position(self):
        body = b'{"incomplete":'
        response = mechanize.make_response(body, [])
        self.addCleanup(response.close)
        response.read(3)
        with self.assertRaises(JSONDecodeError):
            response.json()
        self.assertEqual(response.tell(), 3)
        self.assertEqual(response.read(), body[3:])

    def test_json_after_close(self):
        response = mechanize.make_response(b'{"a": 1}', [])
        response.read()
        response.close()
        self.assertEqual(response.json(), {"a": 1})

    def test_json_on_copy(self):
        response = mechanize.make_response(b'[1, 2]', [])
        self.addCleanup(response.close)
        self.assertEqual(copy.copy(response).json(), [1, 2])

    def test_json_on_http_error(self):
        from mechanize._response import make_headers, upgrade_response
        error = mechanize.HTTPError(
            "http://example.com/", 404, "Not Found", make_headers([]),
            BytesIO(b'{"error": "missing"}'))
        response = upgrade_response(error)
        self.addCleanup(response.close)
        self.assertIsInstance(response, mechanize.HTTPError)
        self.assertEqual(response.json(), {"error": "missing"})


class UpgradeResponseTests(TestCase):

    # urllib response objects close their file when garbage collected, so
    # upgrading one must not leave it unreferenced while the file is in use

    def assert_body_readable_after_upgrade(self, make_original):
        from mechanize._response import upgrade_response
        # the original response is referenced only by upgrade_response()
        response = upgrade_response(make_original())
        gc.collect()
        self.assertEqual(response.read(), b"body")

    def test_discarded_http_error(self):
        from mechanize._response import make_headers
        self.assert_body_readable_after_upgrade(lambda: mechanize.HTTPError(
            "http://example.com/", 403, "Forbidden", make_headers([]),
            BytesIO(b"body")))

    def test_discarded_urllib_response(self):
        from mechanize._response import make_headers
        self.assert_body_readable_after_upgrade(lambda: addinfourl(
            BytesIO(b"body"), make_headers([]), "http://example.com/", 200))


class CloseableResponseTests(TestCase):

    def test_reads_after_close_return_nothing(self):
        compressed = gzip.compress(b'first\nsecond\n')
        for fp in (BytesIO(b'first\nsecond\n'),
                   create_gzip_decompressor(BytesIO(compressed))):
            with self.subTest(fp=fp):
                response = closeable_response(fp, make_headers([]), 'url')
                self.assertEqual(response.readline(), b'first\n')
                response.close()
                self.assertEqual(response.read(), b'')
                self.assertEqual(response.readline(), b'')
                self.assertEqual(response.readlines(), [])

    def test_iteration(self):
        data = b'first\nsecond\nlast'
        for fp in (BytesIO(data),
                   create_gzip_decompressor(BytesIO(gzip.compress(data)))):
            with self.subTest(fp=fp):
                response = closeable_response(fp, make_headers([]), 'url')
                self.assertIs(iter(response), response)
                self.assertEqual(next(response), b'first\n')
                self.assertEqual(response.next(), b'second\n')
                self.assertEqual(list(response), [b'last'])
                self.assertEqual(list(response), [])

    def test_close_ends_iteration(self):
        response = closeable_response(
            BytesIO(b'first\nsecond\n'), make_headers([]), 'url')
        lines = iter(response)
        self.assertEqual(next(lines), b'first\n')
        response.close()
        self.assertRaises(StopIteration, next, lines)
        self.assertEqual(list(response), [])


class DocTests(TestCase):
    def test_read_complete(self):
        text = b"To err is human, to moo, bovine.\n" * 10

        def get_wrapper():
            from mechanize._response import seek_wrapper
            f = BytesIO(text)
            wr = seek_wrapper(f)
            return wr

        wr = get_wrapper()
        self.assertFalse(wr.read_complete)
        wr.read()
        self.assertTrue(wr.read_complete)
        wr.seek(0)
        self.assertTrue(wr.read_complete)

        wr = get_wrapper()
        wr.read(10)
        self.assertFalse(wr.read_complete)
        wr.readline()
        self.assertFalse(wr.read_complete)
        wr.seek(0, 2)
        self.assertTrue(wr.read_complete)
        wr.seek(0)
        self.assertTrue(wr.read_complete)

        wr = get_wrapper()
        wr.readlines()
        self.assertTrue(wr.read_complete)
        wr.seek(0)
        self.assertTrue(wr.read_complete)

        wr = get_wrapper()
        wr.seek(10)
        self.assertFalse(wr.read_complete)
        wr.seek(1000000)

        wr = get_wrapper()
        wr.read(1000000)
        # we read to the end, but don't know it yet
        self.assertFalse(wr.read_complete)
        wr.read(10)
        self.assertTrue(wr.read_complete)

        wr = get_wrapper()
        wr.read(len(text) - 10)
        self.assertFalse(wr.read_complete)
        wr.readline()
        # we read to the end, but don't know it yet
        self.assertFalse(wr.read_complete)
        wr.readline()
        self.assertTrue(wr.read_complete)

        # Test copying and sharing of .read_complete state

        wr = get_wrapper()
        wr2 = copy.copy(wr)
        self.assertFalse(wr.read_complete)
        self.assertFalse(wr2.read_complete)
        wr2.read()
        self.assertTrue(wr.read_complete)
        self.assertTrue(wr2.read_complete)

        # Fix from -r36082: .read() after .close() used to break
        # .read_complete state

        from mechanize._response import test_response
        r = test_response(text)
        r.read(64)
        r.close()
        self.assertFalse(r.read_complete)
        self.assertFalse(r.read())
        ''
        self.assertFalse(r.read_complete)

    def test_upgrade_response(self):
        def is_response(r):
            names = "get_data read readline readlines close seek code msg".split(
            )
            for name in names:
                self.assertTrue(
                    hasattr(r, name), 'No attr named: {}'.format(name))
            self.assertEqual(r.get_data(), b"test data")

        from mechanize._response import upgrade_response, make_headers, make_response, closeable_response, seek_wrapper
        data = b"test data"
        url = "http://example.com/"
        code = 200
        msg = "OK"

        # Normal response (closeable_response wrapped with seek_wrapper): return a copy

        r1 = make_response(data, [], url, code, msg)
        r2 = upgrade_response(r1)
        is_response(r2)
        self.assertIsNot(r1, r2)
        self.assertIs(r1.wrapped, r2.wrapped)

        # closeable_response with no seek_wrapper: wrap with seek_wrapper

        r1 = closeable_response(
            BytesIO(data), make_headers([]), url, code, msg)
        self.assertRaises(AssertionError, is_response, r1)
        r2 = upgrade_response(r1)
        is_response(r2)
        self.assertIsNot(r1, r2)
        self.assertIs(r1, r2.wrapped)

        # addinfourl: extract .fp and wrap it with closeable_response and seek_wrapper

        from mechanize.polyglot import addinfourl
        r1 = addinfourl(BytesIO(data), make_headers([]), url)
        self.assertRaises(AssertionError, is_response, r1)
        r2 = upgrade_response(r1)
        is_response(r2)
        self.assertIsNot(r1, r2)
        self.assertIsNot(r1, r2.wrapped)
        self.assertIs(r1.fp, r2.wrapped.fp)

        # addinfourl with code, msg

        r1 = addinfourl(BytesIO(data), make_headers([]), url)
        r1.code = 206
        r1.msg = "cool"
        r2 = upgrade_response(r1)
        is_response(r2)
        self.assertEqual(r2.code, r1.code)
        self.assertEqual(r2.msg, r1.msg)

        # addinfourl with seek wrapper: cached data is not lost

        r1 = addinfourl(BytesIO(data), make_headers([]), url)
        r1 = seek_wrapper(r1)
        self.assertEqual(r1.read(4), b'test')
        r2 = upgrade_response(r1)
        is_response(r2)

        # addinfourl wrapped with HTTPError -- remains an HTTPError of the same subclass (through horrible trickery)

        hdrs = make_headers([])
        r1 = addinfourl(BytesIO(data), hdrs, url)

        class MyHTTPError(mechanize.HTTPError):
            pass

        r1 = MyHTTPError(url, code, msg, hdrs, r1)
        self.assertRaises(AssertionError, is_response, r1)
        r2 = upgrade_response(r1)
        is_response(r2)
        self.assertIsInstance(r2, MyHTTPError)
        name = MyHTTPError.__module__ + '.' + MyHTTPError.__name__
        self.assertTrue(
            repr(r2).startswith(
                '<httperror_seek_wrapper ({} instance) at'.format(name)))

        # The trickery does not cause double-wrapping

        r3 = upgrade_response(r2)
        is_response(r3)
        self.assertIsNot(r3, r2)
        self.assertIs(r3.wrapped, r2.wrapped)

        # Test dynamically-created class __repr__ for case where we have the module name

        r4 = addinfourl(BytesIO(data), hdrs, url)
        r4 = mechanize.HTTPError(url, code, msg, hdrs, r4)
        r4 = upgrade_response(r4)
        q = '<httperror_seek_wrapper (urllib2.HTTPError instance) at'
        if not mechanize.polyglot.is_py2:
            q = q.replace('urllib2', 'urllib.error')
        self.assertTrue(repr(r4).startswith(q))


if __name__ == "__main__":
    import unittest
    unittest.main()
