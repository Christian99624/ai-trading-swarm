"""Public crypto news RSS feeds. Real headlines only: when a feed is unreachable it is skipped."""

from __future__ import annotations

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


def age_minutes(item: NewsItem, now: datetime | None = None) -> float:
    return ((now or datetime.now(UTC)) - item.ts).total_seconds() / 60
