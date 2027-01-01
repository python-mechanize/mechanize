from __future__ import absolute_import

import struct
import zlib
from io import BytesIO
from io import DEFAULT_BUFFER_SIZE

from ._response import normalize_read_size
from ._urllib2_fork import BaseHandler


CRC_MASK = 0xffffffff


def gzip_prefix():
    # See http://www.gzip.org/zlib/rfc-gzip.html
    return b''.join((
        b'\x1f\x8b',  # ID1 and ID2: gzip marker
        b'\x08',  # CM: compression method
        b'\x00',  # FLG: none set
        # MTIME: 4 bytes, set to zero so as not to leak timezone information
        b'\0\0\0\0',
        b'\x02',  # XFL: max compression, slowest algo
        b'\xff',  # OS: unknown
    ))


def compress_readable_output(src_file, compress_level=6):
    crc = zlib.crc32(b"")
    size = 0
    zobj = zlib.compressobj(compress_level, zlib.DEFLATED, -zlib.MAX_WBITS,
                            zlib.DEF_MEM_LEVEL, zlib.Z_DEFAULT_STRATEGY)
    # emitted with the first chunk of output, even if src_file is empty
    prefix = gzip_prefix()
    while True:
        data = src_file.read(DEFAULT_BUFFER_SIZE)
        if not data:
            break
        size += len(data)
        crc = zlib.crc32(data, crc)
        yield prefix + zobj.compress(data)
        prefix = b''
    # ISIZE is the size of the input modulo 2**32 (RFC 1952)
    trailer = struct.pack(b"<LL", crc & CRC_MASK, size & 0xffffffff)
    yield prefix + zobj.flush() + trailer


def read_amt(f, amt):
    ans = b''
    while len(ans) < amt:
        extra = f.read(amt - len(ans))
        if not extra:
            raise EOFError('Unexpected end of compressed stream')
        ans += extra
    return ans


class UnzipWrapper:
    def __init__(self, fp):
        self.__decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        # decompressed data not yet returned
        self.__data = BytesIO()
        self.__crc = zlib.crc32(b'') & CRC_MASK
        self.__fp = fp
        self.__size = 0
        self.__is_fully_read = False
        self.__has_trailing_data = False

    def read(self, sz=-1):
        sz = normalize_read_size(sz)
        ans = [self.__data.read(sz)]
        amt_read = len(ans[0])
        while not self.__is_fully_read and (sz < 0 or amt_read < sz):
            chunk = self.__decompress_chunk()
            ans.append(chunk)
            amt_read += len(chunk)

        ans = b''.join(ans)
        if len(ans) > sz and sz > -1:
            ans, self.__data = ans[:sz], BytesIO(ans[sz:])
        return ans

    def __decompress_chunk(self):
        # The offending data has been consumed from the underlying file, so
        # it cannot be detected again, the error has to be remembered.
        if self.__has_trailing_data:
            raise ValueError('unsupported trailing data after gzip stream')
        ans = b''
        if not self.__decoder.unused_data:
            chunk = self.__fp.read(1024)
            if not chunk:
                raise ValueError(
                    'unexpected end of compressed gzip data,'
                    ' before reading trailer')
            ans = self.__decoder.decompress(chunk)
            self.__size += len(ans)
            self.__crc = zlib.crc32(ans, self.__crc)

        if self.__decoder.unused_data:
            # End of compressed stream reached
            tail = self.__decoder.unused_data
            if len(tail) < 8:
                tail += read_amt(self.__fp, 8 - len(tail))
            # Allow zero padding after the trailer, as the gzip module
            # does. Other data, such as further gzip members, is not
            # supported, so fail rather than silently truncate.
            extra = tail[8:]
            while True:
                if extra.strip(b'\0'):
                    self.__has_trailing_data = True
                    raise ValueError(
                        'unsupported trailing data after gzip stream')
                extra = self.__fp.read(DEFAULT_BUFFER_SIZE)
                if not extra:
                    break
            # check CRC, ignore size mismatch
            crc, size = struct.unpack(b'<LL', tail[:8])
            if (crc & CRC_MASK) != (self.__crc & CRC_MASK):
                raise ValueError(
                    'gzip stream is corrupted, CRC does not match')
            self.__is_fully_read = True
        return ans

    def readline(self, sz=-1):
        sz = normalize_read_size(sz)
        ans = []
        amt_read = 0
        while True:
            line = self.__data.readline(sz - amt_read if sz > -1 else -1)
            ans.append(line)
            amt_read += len(line)
            if (line.endswith(b'\n') or -1 < sz <= amt_read
                    or self.__is_fully_read):
                return b''.join(ans)
            self.__data = BytesIO(self.__decompress_chunk())

    def readlines(self, sizehint=-1):
        sizehint = normalize_read_size(sizehint)
        lines = []
        size = 0
        for line in self:
            lines.append(line)
            size += len(line)
            if 0 < sizehint <= size:
                break
        return lines

    def close(self):
        self.__fp.close()

    def fileno(self):
        return self.__fp.fileno()

    def __iter__(self):
        return self

    def __next__(self):
        ans = self.readline()
        if not ans:
            raise StopIteration()
        return ans
    next = __next__


def create_gzip_decompressor(zipped_file):
    prefix = read_amt(zipped_file, 10)
    if prefix[:2] != b'\x1f\x8b':
        raise ValueError('gzip stream has incorrect magic bytes: %r' %
                         prefix[:2])
    if prefix[2:3] != b'\x08':
        raise ValueError('gzip stream has unknown compression method: %r' %
                         prefix[2])
    flag = ord(prefix[3:4])
    if flag & 4:  # extra
        extra_amt = struct.unpack(b'<H', read_amt(zipped_file, 2))[0]
        if extra_amt:
            read_amt(zipped_file, extra_amt)
    if flag & 8:  # filename
        while read_amt(zipped_file, 1) != b'\0':
            continue
    if flag & 16:  # comment
        while read_amt(zipped_file, 1) != b'\0':
            continue
    if flag & 2:  # crc
        read_amt(zipped_file, 2)
    return UnzipWrapper(zipped_file)


# Codings that cannot be undone here. Anything else that is not gzip, such as
# identity or a misspelling, is ignored when looking for gzip, as in Firefox.
OTHER_CODINGS = frozenset(
    ('br', 'compress', 'deflate', 'x-compress', 'x-deflate', 'zstd'))


class HTTPGzipProcessor(BaseHandler):
    handler_order = 200  # response processing before HTTPEquivProcessor

    def __init__(self, request_gzip=False):
        self.request_gzip = request_gzip

    def __copy__(self):
        return self.__class__(self.request_gzip)

    def http_request(self, request):
        if self.request_gzip:
            existing = [
                x.strip().lower()
                for x in request.get_header('Accept-Encoding', '').split(',')
            ]
            if 'gzip' not in existing:
                existing.append('gzip')
                request.add_header("Accept-Encoding",
                                   ', '.join(filter(None, existing)))
        return request

    def http_response(self, request, response):
        # post-process response
        h = response.info()
        encodings = [
            coding.strip()
            for header in h.getheaders('Content-Encoding')
            for coding in header.split(',')
            if coding.strip().lower() not in ('', 'identity')
        ]
        decoded = False
        # Codings are listed in the order they were applied (RFC 9110, 8.4)
        for i in reversed(range(len(encodings))):
            coding = encodings[i].lower()
            if coding in ('gzip', 'x-gzip'):
                response._set_fp(create_gzip_decompressor(response.fp))
                del encodings[i]
                decoded = True
            elif coding in OTHER_CODINGS:
                break
        if decoded:
            del h['Content-Encoding']
            del h['Content-Length']
            if encodings:
                h['Content-Encoding'] = ', '.join(encodings)
        return response

    https_response = http_response
    https_request = http_request
