"""Hugging Face Daily Papers.

Tarih olarak makalenin arXiv yayın tarihi değil, HF'te öne çıktığı gün
(submittedOnDailyAt) kullanılır; ikisi arasında haftalar olabilir.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx

from agent.config import SourceCfg
from agent.core.models import Item

API = "https://huggingface.co/api/daily_papers"


class HFPapers:
    name = "hf_papers"

    def fetch(self, client: httpx.Client, cfg: SourceCfg, start: datetime, end: datetime) -> list[Item]:
        items: dict[str, Item] = {}
        day = start.astimezone(UTC).date()
        while day <= end.astimezone(UTC).date():
            resp = client.get(API, params={"date": day.isoformat()})
            resp.raise_for_status()
            for it in parse(resp.json(), cfg, fallback_day=day):
                if start <= it.published_at < end:
                    items[it.id] = it
            day += timedelta(days=1)
        return list(items.values())


def parse(data: list[dict], cfg: SourceCfg, fallback_day=None) -> list[Item]:
    out = []
    for entry in data:
        p = entry.get("paper") or {}
        arxiv_id = p.get("id")
        title = (p.get("title") or entry.get("title") or "").strip()
        if not arxiv_id or not title:
            continue
        featured = p.get("submittedOnDailyAt")
        if featured:
            published = datetime.fromisoformat(featured.replace("Z", "+00:00"))
        elif fallback_day:
            published = datetime(fallback_day.year, fallback_day.month, fallback_day.day, tzinfo=UTC)
        else:
            continue
        org = entry.get("organization") or p.get("organization") or {}
        out.append(Item(
            source="hf_papers",
            kind="paper",
            url=f"https://arxiv.org/abs/{arxiv_id}",
            title=" ".join(title.split()),
            summary=(p.get("summary") or entry.get("summary") or "").strip(),
            published_at=published,
            signal=float(p.get("upvotes") or 0),
            reliability=cfg.reliability,
            extra={
                "arxiv_id": arxiv_id,
                "hf_url": f"https://huggingface.co/papers/{arxiv_id}",
                "arxiv_published_at": p.get("publishedAt"),
                "github": p.get("githubRepo"),
                "project_page": p.get("projectPage"),
                "organization": org.get("fullname") or org.get("name"),
            },
        ))
    return out
