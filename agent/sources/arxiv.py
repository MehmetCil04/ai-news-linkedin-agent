"""arXiv API: seçili kategorilerde, alan anahtar kelimeleri özette geçen makaleler.

API kuralı: istekler arasında en az 3 sn. Tek sorgu genelde yeter (haftada ~30 makale);
fazlası sayfalanır.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime

import feedparser
import httpx

from agent.config import SourceCfg
from agent.core.models import Item

API = "https://export.arxiv.org/api/query"
PAGE = 200


class Arxiv:
    name = "arxiv"

    def fetch(self, client: httpx.Client, cfg: SourceCfg, start: datetime, end: datetime) -> list[Item]:
        items: list[Item] = []
        offset = 0
        while True:
            resp = client.get(API, params={
                "search_query": build_query(cfg, start, end),
                "start": offset, "max_results": PAGE,
                "sortBy": "submittedDate", "sortOrder": "descending",
            }, timeout=60)
            resp.raise_for_status()
            page = parse(resp.content, cfg)
            items += page
            offset += PAGE
            if len(page) < PAGE or offset >= 1000:
                return items
            time.sleep(3)


def build_query(cfg: SourceCfg, start: datetime, end: datetime) -> str:
    cats = " OR ".join(f"cat:{c}" for c in cfg.categories)
    kws = " OR ".join(f'abs:"{k}"' for k in cfg.keywords)
    span = f"submittedDate:[{start.astimezone(UTC):%Y%m%d%H%M} TO {end.astimezone(UTC):%Y%m%d%H%M}]"
    return f"({cats}) AND ({kws}) AND {span}"


def parse(content: bytes, cfg: SourceCfg) -> list[Item]:
    out = []
    for e in feedparser.parse(content).entries:
        t = e.get("published_parsed")
        if not t or not e.get("id"):
            continue
        arxiv_id = e.id.rsplit("/abs/", 1)[-1].split("v")[0]
        out.append(Item(
            source="arxiv",
            kind="paper",
            url=f"https://arxiv.org/abs/{arxiv_id}",
            title=" ".join(e.title.split()),
            summary=" ".join(e.get("summary", "").split()),
            published_at=datetime(*t[:6], tzinfo=UTC),
            reliability=cfg.reliability,
            extra={"arxiv_id": arxiv_id,
                   "categories": [tag["term"] for tag in e.get("tags", [])]},
        ))
    return out
