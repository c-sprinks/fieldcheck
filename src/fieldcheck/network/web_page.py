"""What a device's own web page says, asked over the cable only."""

import re
import shlex
import urllib.parse

from fieldcheck.network.link import IFACE
from fieldcheck.shell import sh

MAX_REDIRECTS = 2
MAX_BYTES = 100_000  # a page that never ends must not fill the Zero's memory
TITLE = re.compile(r"(?i)<title[^>]*>([^<]*)")


def own_page(url, location):
    """The page that a redirect points to, or "" when it is on another host."""
    try:
        onward = urllib.parse.urljoin(url, location)
        there, here = urllib.parse.urlsplit(onward), urllib.parse.urlsplit(url)
    except ValueError:
        return ""
    return onward if there.scheme in ("http", "https") and there.hostname == here.hostname else ""


def page_at(url):
    """-> (HTTP status, title), both "" without an answer.

    A redirect to another host is not followed: that would ask an address nobody chose, and show its title as this
    device's.
    """
    status = title = ""
    for _ in range(1 + MAX_REDIRECTS):
        get = f"curl -q -sik -m 5 --interface {IFACE} --globoff {shlex.quote(url)} | head -c {MAX_BYTES}"
        head, _, body = sh(get, 8).partition("\n\n")
        first = re.match(r"HTTP/\S+ (\d{3})", head)
        if not first:
            break
        status = first[1]
        found = TITLE.search(body)
        title = " ".join(found[1].split()) if found else ""
        location = re.search(r"(?im)^location:\s*(\S+)", head)
        url = own_page(url, location[1]) if status.startswith("3") and location else ""
        if not url:
            break
    return status, title
