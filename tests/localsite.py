"""A small web site on 127.0.0.1 for the crawl tests: a dict of paths to replies, a robots.txt, a log of
what was asked for and in what order. No network beyond the loopback, no model."""

import http.server
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

FILLER = " ".join(["The agency publishes this information for citizens and records it here."] * 20)


def html(
    title: str, links: list[tuple[str, str]] = (), menu: bool = True, words: str = FILLER
) -> str:
    """A page of more than 150 words. `links` are (href, text); with menu=True they sit in a <nav>."""
    anchors = "".join(f'<li><a href="{h}">{t}</a></li>' for h, t in links)
    block = f"<nav><ul>{anchors}</ul></nav>" if menu else f"<div><ul>{anchors}</ul></div>"
    return f"<html><head><title>{title}</title></head><body>{block}<p>{words}</p></body></html>"


def blank_pdf(pages: int = 12) -> bytes:
    """A PDF with no text on any page: the app reads it as a scan."""
    import io

    from pypdf import PdfWriter

    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


@dataclass
class Reply:
    body: bytes | str = ""
    status: int = 200
    ctype: str = "text/html"
    headers: dict = field(default_factory=dict)


class Site:
    def __init__(self, pages: dict[str, Reply | str], robots: str | None = None):
        self.pages = {k: (v if isinstance(v, Reply) else Reply(v)) for k, v in pages.items()}
        self.robots = robots
        self.log: list[str] = []
        self.heads: list[str] = []  # paths asked with HEAD (a size check before a download)
        self.counts: dict[str, int] = {}
        self.script: dict[str, list[Reply]] = {}  # path -> replies to give in turn, then the page
        self.base = ""

    def count(self, path: str) -> int:
        return self.counts.get(path, 0)


@contextmanager
def serve(site: Site) -> Iterator[Site]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_HEAD(self):
            reply = site.pages.get(self.path) or site.pages.get(self.path.split("?")[0]) or Reply("", 404)
            body = reply.body.encode() if isinstance(reply.body, str) else reply.body
            site.heads.append(self.path)
            self.send_response(reply.status)
            self.send_header("content-type", reply.ctype)
            self.send_header("content-length", str(len(body)))
            self.end_headers()

        def do_GET(self):
            path = self.path
            if path == "/robots.txt":
                if site.robots is None:
                    self.send_response(404)
                    self.end_headers()
                else:
                    body = site.robots.encode()
                    self.send_response(200)
                    self.send_header("content-type", "text/plain")
                    self.send_header("content-length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                return
            site.log.append(path)
            site.counts[path] = site.counts.get(path, 0) + 1
            queue = site.script.get(path)
            reply = (
                queue.pop(0)
                if queue
                else site.pages.get(path) or site.pages.get(path.split("?")[0]) or Reply("", 404)
            )  # a path with its query first (a paged list), then the path alone
            body = reply.body.encode() if isinstance(reply.body, str) else reply.body
            self.send_response(reply.status)
            self.send_header("content-type", reply.ctype)
            self.send_header("content-length", str(len(body)))
            for k, v in reply.headers.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    site.base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield site
    finally:
        server.shutdown()
