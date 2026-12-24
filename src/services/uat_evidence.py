"""When two citations are really one source, and when a citation was never seen.

A model can cite one page under two spellings, or two pages of one publisher,
and a rule that counts addresses calls that agreement. Here a source is a
publisher: the registered domain. Where the domain cannot settle it (two authors
on one platform), they count as one, because a missed source costs a rewrite and
a false one costs money.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

# Country domains sold one level down: bbc.co.uk is a publisher, co.uk is not.
_SECOND_LEVEL = frozenset("ac co com edu gob gouv gov go id ltd mil ne net nhs nom or org plc sch".split())
# These pass a visitor on. The publisher is whoever they point at, which the address does not say.
_FORWARDERS = frozenset(("bit.ly", "goo.gl", "lnkd.in", "ow.ly", "t.co", "tinyurl.com"))
_COPY_OF = re.compile(r"^https?://web\.archive\.org/web/[^/]+/(https?://.+)$", re.I)
_URL = re.compile(r'https?://[^\s"<>\\^`{|}]+', re.I)


def _host(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        host = (parts.hostname or "").rstrip(".").lower()
        return host.encode("idna").decode() if parts.scheme.lower() in ("http", "https") and host else ""
    except ValueError:                             # includes UnicodeError: not a usable address
        return ""


def site(url) -> str | None:
    """The publisher behind a web address, or None when the address names none."""
    if not isinstance(url, str):
        return None
    copied = _COPY_OF.match(url.strip())
    host = _host(copied[1] if copied else url)
    labels = host.split(".")
    if len(labels) < 2 or not all(labels):
        return None
    try:
        ipaddress.ip_address(host)
        return None                                # a bare number names nobody
    except ValueError:
        pass
    deep = len(labels) > 2 and len(labels[-1]) == 2 and (
        labels[-2] in _SECOND_LEVEL or labels[-1] == "us" and len(labels[-2]) == 2)
    name = ".".join(labels[-3 if deep else -2:])
    return None if name in _FORWARDERS else name


def independent_sites(evidence) -> set[str]:
    """Distinct publishers cited in a list of {"url", "claim"} records."""
    return {s for e in evidence or () if isinstance(e, dict) and (s := site(e.get("url")))}


def canonical(url: str) -> str:
    """One spelling per page: the scheme, host case, default port, fragment and final slash say nothing."""
    try:
        parts = urlsplit(url.strip())
        port = f":{parts.port}" if parts.port not in (None, 80, 443) else ""
    except ValueError:
        return url.strip()
    return (f"{_host(url) or parts.netloc.lower()}{port}{parts.path.rstrip('/')}"
            + (f"?{parts.query}" if parts.query else ""))


def urls_in(text: str) -> set[str]:
    """Every address written in a text, in canonical form. JSON escapes are read first."""
    text = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), text).replace("\\/", "/")
    found = set()
    for run in _URL.findall(text):
        for raw in (run, *re.split(r"(?=https?://)", run)):     # "a,b" is two addresses; an archive copy is one
            while raw:
                found.add(canonical(raw))
                if raw[-1] not in ".,;:!?)]}'*_":
                    break
                raw = raw[:-1]
    return found


def drop_unseen(node, seen: set[str]):
    """Remove cited addresses that were in nothing the model was shown."""
    def unseen(v):
        return isinstance(v, str) and bool(v) and canonical(v) not in seen
    if isinstance(node, dict):
        return {k: "" if k in ("url", "source_url") and unseen(v) else drop_unseen(v, seen)
                for k, v in node.items()}
    if isinstance(node, list):
        return [drop_unseen(v, seen) for v in node if not (isinstance(v, dict) and unseen(v.get("url")))]
    return node
