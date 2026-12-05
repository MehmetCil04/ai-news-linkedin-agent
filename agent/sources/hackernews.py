"""Hacker News (Algolia). Yalnızca harici linki olan, puan eşiğini geçen hikâyeler.

HN genel bir kaynak; yapay zekâ anahtar kelimesi elemesi filter adımında yapılır.
"""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from agent.config import SourceCfg
from agent.core.models import Item

API = "https://hn.algolia.com/api/v1/search_by_date"


class HackerNews:
    name = "hackernews"

    def fetch(self, client: httpx.Client, cfg: SourceCfg, start: datetime, end: datetime) -> list[Item]:
        resp = client.get(API, params={
            "tags": "story",
            "numericFilters": (
                f"points>={cfg.min_points},"
                f"created_at_i>={int(start.timestamp())},created_at_i<{int(end.timestamp())}"
            ),
            "hitsPerPage": 1000,
        })
        resp.raise_for_status()
        return parse(resp.json(), cfg)


def parse(data: dict, cfg: SourceCfg) -> list[Item]:
    out = []
    for h in data.get("hits", []):
        url, title = h.get("url"), (h.get("title") or "").strip()
        if not url or not title:
            continue
        out.append(Item(
            source="hackernews",
            kind="news",
            url=url,
            title=title,
            published_at=datetime.fromtimestamp(int(h["created_at_i"]), UTC),
            signal=float(h.get("points") or 0),
            reliability=cfg.reliability,
            extra={
                "hn_url": f"https://news.ycombinator.com/item?id={h['objectID']}",
                "num_comments": h.get("num_comments") or 0,
                "needs_ai_keyword": True,
            },
        ))
    return out
