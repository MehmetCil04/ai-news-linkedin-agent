"""RSS/Atom beslemeleri (lab blogları, teknoloji haberleri, sektör yayınları).

Her besleme settings.yaml'da ad, URL, güvenilirlik ve "ai_keyword_gerekli" bilgisiyle
tanımlanır. Bir besleme hata verirse diğerleri devam eder; hatalar ayrıca raporlanır.
"""

from __future__ import annotations

import html
import logging
import re
from datetime import UTC, datetime

import feedparser
import httpx

from agent.config import FeedCfg, SourceCfg
from agent.core.models import Item

log = logging.getLogger(__name__)
_TAGS = re.compile(r"<[^>]+>")


class RSS:
    name = "rss"

    def __init__(self) -> None:
        self.feed_errors: dict[str, str] = {}

    def fetch(self, client: httpx.Client, cfg: SourceCfg, start: datetime, end: datetime) -> list[Item]:
        self.feed_errors = {}
        items: list[Item] = []
        for feed in cfg.feeds:
            if not feed.enabled:
                continue
            try:
                resp = client.get(feed.url)
                resp.raise_for_status()
            except httpx.HTTPError as e:
                self.feed_errors[feed.name] = f"{type(e).__name__}: {e}"[:200]
                log.warning("besleme alınamadı %s: %s", feed.name, e)
                continue
            items += [it for it in parse(resp.content, feed, cfg) if start <= it.published_at < end]
        if cfg.feeds and len(self.feed_errors) == len([f for f in cfg.feeds if f.enabled]):
            raise RuntimeError("hiçbir RSS beslemesi alınamadı")
        return items


def clean_html(text: str, limit: int = 1500) -> str:
    return " ".join(html.unescape(_TAGS.sub(" ", text or "")).split())[:limit]


def parse(content: bytes, feed: FeedCfg, cfg: SourceCfg) -> list[Item]:
    out = []
    for e in feedparser.parse(content).entries:
        t = e.get("published_parsed") or e.get("updated_parsed")
        link, title = e.get("link"), " ".join((e.get("title") or "").split())
        if not t or not link or not title:
            continue
        summary = e.get("summary") or ""
        if not summary and e.get("content"):
            summary = e.content[0].get("value", "")
        out.append(Item(
            source="rss",
            kind="news",
            url=link,
            title=html.unescape(title),
            summary=clean_html(summary),
            published_at=datetime(*t[:6], tzinfo=UTC),
            reliability=feed.reliability if feed.reliability is not None else cfg.reliability,
            extra={"feed": feed.name, "needs_ai_keyword": feed.ai_keyword_gerekli},
        ))
    return out
