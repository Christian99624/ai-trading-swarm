"""Public crypto news RSS feeds. Real headlines only: when a feed is unreachable it is skipped."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import defusedxml.ElementTree as ET
import httpx
import structlog

from swarm_core.agents.base import NewsItem

log = structlog.get_logger("news")

FEEDS: dict[str, str] = {
    "coindesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "cointelegraph": "https://cointelegraph.com/rss",
    "decrypt": "https://decrypt.co/feed",
    "theblock": "https://www.theblock.co/rss.xml",
    "cryptoslate": "https://cryptoslate.com/feed/",
    "bitcoinmagazine": "https://bitcoinmagazine.com/feed",
    "bitcoinist": "https://bitcoinist.com/feed/",
    "newsbtc": "https://www.newsbtc.com/feed/",
}


def parse_rss(source: str, xml: bytes) -> list[NewsItem]:
    root = ET.fromstring(xml)
    out: list[NewsItem] = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = item.findtext("pubDate")
        if not title or not pub:
            continue
        try:
            ts = parsedate_to_datetime(pub)
        except (TypeError, ValueError):
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=UTC)
        out.append(NewsItem(ts=ts.astimezone(UTC), source=source, title=title, url=link))
    return out


async def fetch_all(client: httpx.AsyncClient, feeds: dict[str, str] | None = None) -> tuple[list[NewsItem], list[str]]:
    """Returns (items newest first, names of feeds that failed)."""
    items: list[NewsItem] = []
    failed: list[str] = []
    for name, url in (feeds or FEEDS).items():
        try:
            r = await client.get(url, timeout=10, follow_redirects=True,
                                 headers={"User-Agent": "ai-trading-swarm/0.1 (rss reader)"})
            r.raise_for_status()
            items.extend(parse_rss(name, r.content))
        except Exception as e:
            failed.append(name)
            log.warning("feed_failed", feed=name, error=str(e)[:200])
    items.sort(key=lambda n: n.ts, reverse=True)
    return items, failed


BACKOFF_START_S = 600  # first pause after a 429 or an error
BACKOFF_MAX_S = 3600


@dataclass
class _FeedState:
    items: list[NewsItem] = field(default_factory=list)
    etag: str | None = None
    modified: str | None = None
    next_at: float = 0.0
    backoff_s: float = 0.0


class FeedPoller:
    """Polls each feed politely: conditional requests, Retry-After on 429, exponential backoff on errors.

    The last good headlines of a feed are kept while it is paused or failing, so one throttled source
    does not blank its news out of the agents' view.
    """

    def __init__(self, feeds: dict[str, str] | None = None, clock=time.monotonic) -> None:
        self.feeds = feeds or FEEDS
        self.state = {name: _FeedState() for name in self.feeds}
        self.clock = clock

    def _pause(self, st: _FeedState, retry_after: str | None) -> float:
        st.backoff_s = min(BACKOFF_MAX_S, st.backoff_s * 2) if st.backoff_s else BACKOFF_START_S
        wait = st.backoff_s
        if retry_after and retry_after.strip().isdigit():
            wait = max(wait, min(float(retry_after), BACKOFF_MAX_S))
        st.next_at = self.clock() + wait
        return wait

    async def poll(self, client: httpx.AsyncClient) -> tuple[list[NewsItem], list[str]]:
        """Returns (cached items of all feeds newest first, names of feeds failing or paused)."""
        failed: list[str] = []
        now = self.clock()
        for name, url in self.feeds.items():
            st = self.state[name]
            if now < st.next_at:
                if st.backoff_s:
                    failed.append(name)
                continue
            headers = {"User-Agent": "ai-trading-swarm/0.1 (rss reader)"}
            if st.etag:
                headers["If-None-Match"] = st.etag
            if st.modified:
                headers["If-Modified-Since"] = st.modified
            try:
                r = await client.get(url, timeout=10, follow_redirects=True, headers=headers)
                if r.status_code == 429:
                    wait = self._pause(st, r.headers.get("Retry-After"))
                    failed.append(name)
                    log.warning("feed_throttled", feed=name, pause_s=int(wait))
                    continue
                if r.status_code != 304:
                    r.raise_for_status()
                    st.items = parse_rss(name, r.content)
                    st.etag, st.modified = r.headers.get("ETag"), r.headers.get("Last-Modified")
                st.backoff_s = 0.0
            except Exception as e:
                wait = self._pause(st, None)
                failed.append(name)
                log.warning("feed_failed", feed=name, pause_s=int(wait), error=str(e)[:200])
        items = [n for st in self.state.values() for n in st.items]
        items.sort(key=lambda n: n.ts, reverse=True)
        return items, failed


def age_minutes(item: NewsItem, now: datetime | None = None) -> float:
    return ((now or datetime.now(UTC)) - item.ts).total_seconds() / 60
