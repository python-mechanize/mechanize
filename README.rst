mechanize - Automate interaction with HTTP web servers
##########################################################

|pypi| |build|

.. contents::


Major features
-----------------

Stateful programmatic web browsing in Python

- The browser class `mechanize.Browser` implements the
  interface of `urllib2.OpenerDirector`, so any URL can
  be opened not just `http`.

- Easy HTML form filling.

- Convenient link parsing and following.

- Browser history (`.back()` and `.reload()` methods).

- The `Referer` HTTP header is added properly (optional).

- Automatic observance of `robots.txt <http://www.robotstxt.org/wc/norobots.html>`_.

- Automatic handling of HTTP-Equiv and Refresh.

- Reusable browser workflows with extraction, bounded pagination, and
  configurable retries for read-only navigation.


Installation
-----------------

To install for normal usage:

.. code-block:: bash

    pip3 install mechanize

To install for development:

.. code-block:: bash

    git clone https://github.com/python-mechanize/mechanize.git
    cd mechanize
    pip3 install -e .

To install manually, simply add the `mechanize` sub-directory somewhere on your
`PYTHONPATH`.


Documentation
---------------

See https://mechanize.readthedocs.io/en/latest/

Browser workflows
-----------------

Build a workflow by chaining steps, then call ``run(browser)`` on a
``mechanize.Browser`` instance. The steps use the supplied browser's current
session. This example submits a search form, checks the result page, and
collects item URLs from up to five pages.

.. code-block:: python

    import re
    import mechanize

    def item_urls(browser):
        return (link.absolute_url for link in
                browser.links(url_regex=re.compile(r"^/items/")))

    workflow = (
        mechanize.Workflow(retry=mechanize.RetryPolicy(attempts=3, delay=0.5))
        .open("https://example.com/catalog")
        .select_form(name="search")
        .fill(query="notebooks")
        .submit()
        .expect_title("Search results")
        .paginate(item_urls, next_link={"text": "Next"}, max_pages=5)
    )

    browser = mechanize.Browser()
    try:
        result = workflow.run(browser)
        if not result.ok:
            failed_step = result.steps[-1]
            raise RuntimeError(f"Workflow failed at {failed_step.name}") from failed_step.error
        print(result.items)
    finally:
        browser.close()

Use ``extract(callback)`` to collect items from just the current page.
``paginate()`` includes the current page in its limit and stops when it
reaches the limit, finds no next link, or encounters a previously visited
URL. Retries are opt-in and apply to page opens and pagination. A form
submission executes once. See the browser API documentation for all step
arguments, retry settings, result fields, and an offline testing example.

Credits
-----------------

python-mechanize was the creation of John J. Lee. Maintenance was taken over by
Kovid Goyal in 2017.

Much of the code was originally derived from the work of the following people:

- Gisle Aas -- [libwww-perl]

- Jeremy Hylton (and many others) -- [urllib2]

- Andy Lester -- [WWW::Mechanize]

- Johnny Lee (coincidentally-named) -- MSIE CookieJar Perl code from which
  mechanize's support for that is derived.

Also:

- Gary Poster and Benji York at Zope Corporation -- contributed significant
  changes to the HTML forms code

- Ronald Tschalar -- provided help with Netscape cookies

Thanks also to the many people who have contributed bug reports and
patches.

.. |pypi| image:: https://img.shields.io/pypi/v/mechanize.svg?label=version
    :target: https://pypi.python.org/pypi/mechanize
    :alt: Latest version released on PyPi

.. |build| image:: https://github.com/python-mechanize/mechanize/actions/workflows/ci.yml/badge.svg?branch=master
    :target: https://github.com/python-mechanize/mechanize/actions/workflows/ci.yml?query=branch%3Amaster
    :alt: Build status of the master branch
