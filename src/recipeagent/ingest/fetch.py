"""Safe HTTP fetch for user-supplied URLs (SSRF guard).

- http/https only, default ports only; every hop's host must resolve to public addresses (no private, loopback,
  link-local, multicast, reserved or metadata ranges). Redirects are followed by hand (max 5), each re-checked.
- Size cap (4 MB) and timeout (15 s). The body is untrusted data — it is parsed, never executed.
"""

from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

MAX_BYTES = 4 * 1024 * 1024
TIMEOUT_S = 15
MAX_REDIRECTS = 5
UA = "Mozilla/5.0 (compatible; RecipeAgent/0.1; +https://recipes.claytondavis.dev)"


class FetchError(Exception):
    """User-facing reason a URL couldn't be read."""


@dataclass
class Page:
    url: str
    status: int
    content_type: str
    body: bytes

    @property
    def text(self) -> str:
        charset = "utf-8"
        if "charset=" in self.content_type:
            charset = self.content_type.split("charset=")[-1].split(";")[0].strip() or "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def check_url(url: str, resolve=socket.getaddrinfo) -> str:
    p = urlsplit(url.strip())
    if p.scheme not in ("http", "https") or not p.hostname:
        raise FetchError("Only http and https links can be imported.")
    if p.port not in (None, 80, 443) or p.username or p.password:
        raise FetchError("That link isn't supported.")
    try:
        infos = resolve(p.hostname, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        raise FetchError("I couldn't find that website.") from None
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise FetchError("That link points somewhere I'm not allowed to fetch.")
    return url.strip()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


PAGE_TYPES = ("html", "text", "json")


def fetch(url: str, *, resolve=socket.getaddrinfo, opener=None, types: tuple[str, ...] = PAGE_TYPES,
          accept: str = "text/html,application/xhtml+xml", timeout: float = TIMEOUT_S) -> Page:
    """GET a public http(s) URL whose Content-Type contains one of `types` (pages by default)."""
    opener = opener or _opener
    for _ in range(MAX_REDIRECTS + 1):
        check_url(url, resolve)
        req = urllib.request.Request(url, headers={  # noqa: S310 — check_url allows only http(s) to public hosts
            "User-Agent": UA, "Accept": accept, "Accept-Language": "en-US,en;q=0.8"})
        try:
            resp = opener.open(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                url = urljoin(url, e.headers["Location"])
                continue
            if e.code in (401, 403, 429):
                raise FetchError("That site blocked me from reading the page. Paste the recipe text instead.") from None
            raise FetchError(f"The site returned an error ({e.code}).") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise FetchError("I couldn't reach that site.") from None
        with resp:
            ctype = resp.headers.get("Content-Type", "")
            if not any(t in ctype for t in types):
                raise FetchError("That link isn't a web page I can read.")
            body = resp.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise FetchError("That page is too large to read.")
            return Page(url=resp.geturl() or url, status=resp.status, content_type=ctype, body=body)
    raise FetchError("That link redirects too many times.")
