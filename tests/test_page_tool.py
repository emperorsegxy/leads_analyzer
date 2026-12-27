"""The page reader, against a real local server."""

import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from leads_analyzer import page_tool
from leads_analyzer.page_tool import MAX_CHARACTERS, GuardedScrapeTool

HTML = "<html><head><title>AXP</title></head><body><h1>Café</h1>\n\n<p>Homes  for   all</p></body></html>"
PAGES = {
    "/page": ("text/html; charset=utf-8", HTML.encode()),
    "/latin": ("text/html; charset=iso-8859-1", HTML.encode("iso-8859-1")),
    "/sitemap.xml": ("application/xml", b"<urlset><loc>https://a.example/b</loc></urlset>"),
    "/advert": (
        "text/html",
        b'<script type="application/ld+json">{"@type":"JobPosting","datePosted":"2026-11-10"}</script><h1>Sales</h1>',
    ),
    "/hotjobs/7": ("text/html", b"<h1>Door Installer</h1> Posted on Wed 09th Oct, 2019 <p>Posted: 09 Oct 2019</p>"),
    "/blog/7": ("text/html", b"<h1>New showroom</h1> Posted on 14 May 2026. It opened on 12 May 2026."),
    "/untyped": ("", HTML.encode()),
    "/pdf": ("application/pdf", b"%PDF-1.4 " + b"x" * 5_000_000),
    "/hidden-pdf": ("text/html", b"%PDF-1.4 " + b"x" * 5_000_000),
    "/image": ("image/png", b"\x89PNG"),
    "/binary": ("text/plain", b"ab\0\0cd" * 100),
    "/long": ("text/html", b"<p>" + b"word " * 2_000_000),
}


@pytest.fixture(scope="module")
def site():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            kind, body = PAGES.get(self.path, ("text/html", b"<h1>Access denied</h1>"))
            self.send_response(200 if self.path in PAGES else 403)
            if kind:
                self.send_header("Content-Type", kind)
            self.end_headers()
            try:
                self.wfile.write(body)
            except ConnectionError:
                pass  # The reader stopped early, as it should.

        def log_message(self, *_):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


@pytest.fixture
def read(site, monkeypatch):
    # CrewAI refuses local addresses, which is right everywhere but here.
    monkeypatch.setattr(page_tool, "validate_url", lambda url: url)
    monkeypatch.setenv("NO_PROXY", "*")
    return lambda path: GuardedScrapeTool().run(website_url=site + path)


@pytest.mark.parametrize("path", ["/page", "/latin", "/untyped"])
def test_pages_are_read_as_before(read, path):
    text = read(path)
    assert text.startswith("The following text is scraped website content:")
    assert "Café" in text and "Homes for all" in text


def test_sitemaps_are_read(read):
    assert "https://a.example/b" in read("/sitemap.xml")


@pytest.mark.parametrize("path", ["/pdf", "/hidden-pdf", "/image", "/binary"])
def test_files_are_skipped(read, path):
    text = read(path)
    assert "can't be read" in text
    assert len(text) < 200


def test_long_pages_are_cut(read):
    text = read("/long")
    assert MAX_CHARACTERS < len(text) < MAX_CHARACTERS + 200
    assert text.endswith("[The page is longer. Only the first part is shown.]")


def test_addresses_are_still_checked():
    with pytest.raises(ValueError):
        GuardedScrapeTool()._run(website_url="http://127.0.0.1/admin")


def test_agents_know_it_by_the_same_name():
    assert GuardedScrapeTool().name == "Read website content"


def test_a_date_only_in_a_job_pages_text_counts_as_the_adverts(read, site):
    page_tool.pages.clear()
    read("/hotjobs/7")
    assert page_tool.pages.posted(f"{site}/hotjobs/7") == date(2019, 10, 9)
    read("/blog/7")  # When a post was written isn't when the thing in it happened.
    assert page_tool.pages.posted(f"{site}/blog/7") is None


def test_an_error_page_isnt_read_as_the_site(read, site):
    page_tool.pages.clear()
    assert "couldn't be opened (error 403)" in read("/closed")
    assert not page_tool.pages.opened(f"{site}/closed")


def test_an_adverts_hidden_date_reaches_the_agents_and_the_checks(read):
    page_tool.pages.clear()
    assert "Date posted: 2026-11-10\nSales" in read("/advert")
    ((address, text),) = page_tool.pages
    assert "2026-11-10" in text and "datePosted" not in text
    assert page_tool.pages.right_day(date(2026, 12, 4), [address], date(2026, 12, 27)) == date(2026, 11, 10)
