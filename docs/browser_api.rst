.. _browser_api:

Browser API
======================================================

.. module:: mechanize._mechanize
    :synopsis: The API for mechanize browsers
    
API documentation for the mechanize :class:`Browser` object.
You can create a mechanize :class:`Browser` instance as:

.. code-block:: python

    from mechanize import Browser
    br = Browser()

.. contents:: Contents

The Browser
----------------

.. autoclass:: mechanize.Browser
   :members:
   :inherited-members:

Reading robots.txt
~~~~~~~~~~~~~~~~~~

Use :meth:`mechanize.Browser.robots_txt` with an absolute HTTP or HTTPS URL
to fetch and parse the site's root ``/robots.txt``. The current page and
browser history are preserved. The parser uses the same rules as mechanize's
automatic robots handling, including treating HTTP 401 and 403 as disallowing
access and HTTP 404 as allowing access. An empty robots.txt allows access.
Other errors, such as connection failures, are raised. Only the first 500 KiB
of the file is parsed.

The request is made with the browser's handlers, so it follows redirects and
sends (and stores) cookies and credentials as for any other request. Pass
``timeout`` to limit how long the request may take.

.. code-block:: python

    url = "https://example.com/catalog"
    robots = br.robots_txt(url)
    allowed = robots.can_fetch("MyCrawler", url)
    sitemaps = robots.site_maps()
    delay = robots.crawl_delay("MyCrawler")

The returned parser also exposes ``request_rate()``. These methods report
parsed directives. They do not schedule requests.

The Request
--------------

.. autoclass:: mechanize.Request
   :members:
   :inherited-members:


The Response
---------------

Response objects in mechanize are `seek()` able :class:`file`-like objects that support
some additional methods, depending on the protocol used for the connection. The documentation
below is for HTTP(s) responses, as these are the most common.

Additional methods present for HTTP responses:

.. class:: HTTPResponse

    .. attribute:: code

        The HTTP status code

    .. method:: getcode()
        
        Return HTTP status code

    .. method:: geturl()

        Return the URL of the resource retrieved, commonly used to determine if
        a redirect was followed

    .. method:: json()

        Decode the complete response body as JSON and return the resulting
        Python value. The body is read from the beginning, and the response's
        read position is preserved even if decoding fails.

        This method is available only on seekable responses, which is what
        :class:`Browser` always returns. It is not present when seekable
        responses have been turned off with
        ``mechanize.UserAgent.set_seekable_responses(False)``. It also works on the
        ``HTTPError`` responses raised by :class:`Browser`, so JSON error
        bodies can be decoded with ``e.json()``.

        It reads the whole body into memory and uses Python's
        :func:`json.loads` to detect UTF-8, UTF-16, or UTF-32. It does not
        check the ``Content-Type`` header. Invalid JSON raises
        :exc:`json.JSONDecodeError` and invalid text encoding can raise
        :exc:`UnicodeDecodeError`, both subclasses of :exc:`ValueError`.
        Hostile input can also raise :exc:`ValueError` (integers that exceed
        Python's integer string conversion length limit) or
        :exc:`RecursionError` (very deeply nested arrays or objects).

        .. code-block:: python

            response = br.open("https://example.com/data.json")
            data = response.json()

    .. method:: get_all_header_names(normalize=True)

        Return a list of all headers names. When `normalize` is `True`, the
        case of the header names is normalized.

    .. method:: get_all_header_values(name, normalize=True)

        Return a list of all values for the specified header `name` (which is
        case-insensitive. Since headers in HTTP can be specified multiple
        times, the returned value is always a list. See
        :meth:`rfc822.Message.getheaders`.

    .. method:: info()

        Return the headers of the response as a :class:`rfc822.Message`
        instance.

    .. method:: __getitem__(header_name)

        Return the *last* HTTP Header matching the specified name as string. 
        mechanize Response object act like dictionaries for convenient access
        to header values. For example: :code:`response['Date']`. You can access
        header values using the header names, case-insensitively. Note that
        when more than one header with the same name is present, only the value
        of the last header is returned, use :meth:`get_all_header_values()` to
        get the values of all headers.

    .. method:: get(header_name, default=None):
        
        Return the header value for the specified `header_name` or `default` if
        the header is not present. See :meth:`__getitem__`.

Miscellaneous
-----------------

.. autoclass:: mechanize.Link
   :members:

.. autoclass:: mechanize.History
   :members:

.. automodule:: mechanize._html
   :members: content_parser
