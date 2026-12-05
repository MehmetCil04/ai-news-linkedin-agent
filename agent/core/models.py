"""Ortak haber kaydı ve durum makinesi."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime
from enum import StrEnum
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, Field


class Status(StrEnum):
    COLLECTED = "collected"
    FILTERED = "filtered"   # aday listesinde
    SCORED = "scored"
    SELECTED = "selected"
    ENRICHED = "enriched"
    DRAFTED = "drafted"
    CHECKED = "checked"
    VERIFIED = "verified"
    PUSHED = "pushed"
    REJECTED = "rejected"


class Item(BaseModel):
    id: str = ""
    source: str
    kind: str = "news"              # "paper" | "news"
    url: str
    title: str
    summary: str = ""
    published_at: datetime          # UTC; kaynağın bu haberi gösterdiği tarih
    signal: float = 0               # beğeni / puan
    reliability: int = 5
    extra: dict = Field(default_factory=dict)

    def model_post_init(self, _ctx) -> None:
        self.url = normalize_url(self.url)
        if not self.id:
            self.id = item_id(self.url)


_TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|mc_cid|mc_eid|ref|ref_src|source)$", re.I)
_ARXIV = re.compile(r"^/(?:abs|pdf|html)/(\d{4}\.\d{4,5})(?:v\d+)?(?:\.pdf)?/?$")


def normalize_url(url: str) -> str:
    """Aynı sayfaya giden farklı yazımları tek biçime indirir."""
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path or "/"
    if host.endswith("arxiv.org"):
        m = _ARXIV.match(path)
        if m:
            return f"https://arxiv.org/abs/{m.group(1)}"
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not _TRACKING.match(k)])
    if path != "/":
        path = path.rstrip("/")
    return urlunsplit(("https", host, path, query, ""))


def item_id(normalized_url: str) -> str:
    return hashlib.sha1(normalized_url.encode()).hexdigest()[:12]
