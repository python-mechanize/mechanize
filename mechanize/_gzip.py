from __future__ import absolute_import

import ipaddress
import struct
import zlib
from io import BytesIO
from io import DEFAULT_BUFFER_SIZE
from urllib.parse import urlsplit

from ._response import normalize_read_size
from ._headersutil import normalize_header_name
from ._urllib2_fork import BaseHandler

try:
    from compression import zstd
except ImportError:  # Python < 3.14, or built without libzstd
    zstd = None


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


class DecompressingReader:
    """A file of the data that is compressed in the file fp.

    Subclasses implement _decompress_chunk(), which returns the next piece of
    data and sets _is_fully_read after the last one.
    """

    def __init__(self, fp):
        # decompressed data not yet returned
        self.__data = BytesIO()
        self._fp = fp
        self._is_fully_read = False

    def read(self, sz=-1):
        sz = normalize_read_size(sz)
        ans = [self.__data.read(sz)]
        amt_read = len(ans[0])
        while not self._is_fully_read and (sz < 0 or amt_read < sz):
            chunk = self._decompress_chunk()
            ans.append(chunk)
            amt_read += len(chunk)

        ans = b''.join(ans)
        if len(ans) > sz and sz > -1:
            ans, self.__data = ans[:sz], BytesIO(ans[sz:])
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
                    or self._is_fully_read):
                return b''.join(ans)
            self.__data = BytesIO(self._decompress_chunk())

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
        self._fp.close()

    def fileno(self):
        return self._fp.fileno()

    def __iter__(self):
        return self

    def __next__(self):
        ans = self.readline()
        if not ans:
            raise StopIteration()
        return ans
    next = __next__


class UnzipWrapper(DecompressingReader):
    """Decompress gzip data, after its header."""

    def __init__(self, fp):
        DecompressingReader.__init__(self, fp)
        self.__decoder = zlib.decompressobj(-zlib.MAX_WBITS)
        self.__crc = zlib.crc32(b'') & CRC_MASK
        self.__size = 0
        self.__has_trailing_data = False

    def _decompress_chunk(self):
        # The offending data has been consumed from the underlying file, so
        # it cannot be detected again, the error has to be remembered.
        if self.__has_trailing_data:
            raise ValueError('unsupported trailing data after gzip stream')
        ans = b''
        if not self.__decoder.unused_data:
            chunk = self._fp.read(1024)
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
                tail += read_amt(self._fp, 8 - len(tail))
            # Allow zero padding after the trailer, as the gzip module
            # does. Other data, such as further gzip members, is not
            # supported, so fail rather than silently truncate.
            extra = tail[8:]
            while True:
                if extra.strip(b'\0'):
                    self.__has_trailing_data = True
                    raise ValueError(
                        'unsupported trailing data after gzip stream')
                extra = self._fp.read(DEFAULT_BUFFER_SIZE)
                if not extra:
                    break
            # check CRC, ignore size mismatch
            crc, size = struct.unpack(b'<LL', tail[:8])
            if (crc & CRC_MASK) != (self.__crc & CRC_MASK):
                raise ValueError(
                    'gzip stream is corrupted, CRC does not match')
            self._is_fully_read = True
        return ans


def is_zlib_header(data):
    # RFC 1950: the method is deflate, with a window of at most 32K, and the
    # two bytes are a multiple of 31
    return (len(data) >= 2 and data[0] & 0x0f == 8 and data[0] >> 4 <= 7 and
            (data[0] << 8 | data[1]) % 31 == 0)


class InflateWrapper(DecompressingReader):
    """Decompress data with the deflate content coding, as browsers do.

    That is the zlib format, but some servers send a bare deflate stream,
    which is decoded by putting a zlib header in front of it. As in browsers,
    a truncated stream is not an error and data after the stream is ignored.
    For a bare stream, the four bytes after it are read as the checksum of the
    zlib format, so that much other data is an error.
    """

    def __init__(self, fp):
        DecompressingReader.__init__(self, fp)
        self.__decoder = zlib.decompressobj()
        self.__started = False
        self.__error = None

    def _decompress_chunk(self):
        # data has been lost, so this must not look like a truncated stream
        if self.__error is not None:
            raise ValueError(self.__error)
        chunk = self._fp.read(1024)
        if not self.__started:
            while len(chunk) == 1:
                more = self._fp.read(1024)
                if not more:
                    break
                chunk += more
            if not is_zlib_header(chunk):
                chunk = b'\x78\x9c' + chunk
            self.__started = True
        elif not chunk:
            self._is_fully_read = True
            return b''
        try:
            ans = self.__decoder.decompress(chunk)
        except zlib.error as err:
            self.__error = 'deflate stream is corrupted: %s' % err
            raise ValueError(self.__error)
        if self.__decoder.eof:
            self._is_fully_read = True
        return ans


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


class ZstdWrapper(DecompressingReader):
    """Decompress data with the zstd content coding, as browsers do.

    All frames are decoded. As in browsers, a truncated stream is not an error,
    but other data after a frame is, as is a window larger than 8MB, the limit
    for HTTP (RFC 9659).
    """

    def __init__(self, fp):
        DecompressingReader.__init__(self, fp)
        self.__decoder = None
        self.__error = None

    def _decompress_chunk(self):
        # data has been lost, so this must not look like a truncated stream
        if self.__error is not None:
            raise ValueError(self.__error)
        chunk = b''
        if self.__decoder is not None and self.__decoder.eof:
            # the start of the next frame
            chunk = self.__decoder.unused_data
            self.__decoder = None
        chunk = chunk or self._fp.read(1024)
        if not chunk:
            self._is_fully_read = True
            return b''
        if self.__decoder is None:
            self.__decoder = zstd.ZstdDecompressor(
                options={zstd.DecompressionParameter.window_log_max: 23})
        try:
            return self.__decoder.decompress(chunk)
        except zstd.ZstdError as err:
            self.__error = 'zstd stream is corrupted: %s' % err
            raise ValueError(self.__error)


DECOMPRESSORS = {
    'gzip': create_gzip_decompressor,
    'x-gzip': create_gzip_decompressor,
    'deflate': InflateWrapper,
}
# the codings that servers are asked to use
REQUESTED_CODINGS = ('gzip', 'deflate')
if zstd is not None:
    DECOMPRESSORS['zstd'] = ZstdWrapper
    REQUESTED_CODINGS += ('zstd',)
# Codings that cannot be undone here. Any other coding, such as identity or a
# misspelling, is ignored when looking for ones that can be, as in Firefox.
OTHER_CODINGS = frozenset(('br', 'compress', 'x-compress', 'zstd'))
# Codings that browsers use only with secure origins
SECURE_ONLY_CODINGS = frozenset(('zstd',))


def is_secure_origin(url):
    """Whether browsers consider url secure: https, or this computer."""
    parts = urlsplit(url)
    if parts.scheme == 'https':
        return True
    host = (parts.hostname or '').rstrip('.')
    if host == 'localhost' or host.endswith('.localhost'):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:  # not an IP address
        return False


class HTTPGzipProcessor(BaseHandler):
    """Decompress responses with the gzip, deflate or zstd content codings.

    zstd needs Python 3.14 or newer and, as in browsers, is used only with
    secure origins: https URLs, and this computer.

    If request_gzip is true, ask servers to use them.
    """
    handler_order = 200  # response processing before HTTPEquivProcessor

    def __init__(self, request_gzip=False):
        self.request_gzip = request_gzip

    def __copy__(self):
        return self.__class__(self.request_gzip)

    def http_request(self, request):
        if self.request_gzip:
            name = normalize_header_name('Accept-Encoding')
            # request.headers holds what the caller set, which is kept on
            # redirects
            value = request.headers.get(name, request.get_header(name, ''))
            existing = [x.strip().lower() for x in value.split(',')]
            secure = is_secure_origin(request.get_full_url())
            missing = [
                x for x in REQUESTED_CODINGS
                if x not in existing and
                (secure or x not in SECURE_ONLY_CODINGS)
            ]
            if missing:
                existing.extend(missing)
                # Sent instead of the caller's value. Not kept on redirects, as
                # the codings depend on the URL.
                request.add_unredirected_header(
                    name, ', '.join(filter(None, existing)))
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
        secure = is_secure_origin(request.get_full_url())
        decoded = False
        # Codings are listed in the order they were applied (RFC 9110, 8.4)
        for i in reversed(range(len(encodings))):
            coding = encodings[i].lower()
            if (coding in DECOMPRESSORS and
                    (secure or coding not in SECURE_ONLY_CODINGS)):
                response._set_fp(DECOMPRESSORS[coding](response.fp))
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
