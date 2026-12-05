"""Derin okuma: en yüksek puanlılardan başlayarak kaynak metni çeker.
Metni yetersiz olan aday elenir, sıradaki denenir."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from collections import Counter

import httpx
import trafilatura

from agent.config import Settings
from agent.core.models import Status
from agent.core.store import Store
from agent.sources.base import http_client

log = logging.getLogger(__name__)


def fetch_text(client: httpx.Client, url: str) -> str:
    try:
        resp = client.get(url)
        resp.raise_for_status()
    except httpx.HTTPError as e:
        log.info("sayfa alınamadı %s: %s", url, e)
        return ""
    if "html" not in resp.headers.get("content-type", ""):
        return ""
    return trafilatura.extract(resp.text, include_comments=False, include_tables=False) or ""


def source_text(client: httpx.Client, row: sqlite3.Row) -> str:
    extra = json.loads(row["extra"])
    summary = (row["summary"] or "").strip()
    if row["kind"] == "paper" and extra.get("arxiv_id"):
        body = fetch_text(client, f"https://arxiv.org/html/{extra['arxiv_id']}")
        return f"Özet:\n{summary}\n\nMakale metni:\n{body}" if body else f"Özet:\n{summary}"
    body = fetch_text(client, row["url"])
    if summary and summary not in body:
        body = f"{summary}\n\n{body}".strip()
    return body


def fill_summaries(store: Store, s: Settings, run_id: int, min_len: int = 50, max_len: int = 600) -> dict:
    """Özeti olmayan adayların (HN, bazı RSS) sayfasından ilk paragrafları özet yapar;
    yoksa model yalnızca başlıktan puanlar ve bu adaylar haksız yere geride kalır."""
    rows = [r for r in store.items(Status.FILTERED, run_id) if len((r["summary"] or "").strip()) < min_len]
    filled = 0
    with http_client(timeout=s.enrich.timeout) as client:
        for row in rows:
            text = fetch_text(client, row["url"]).strip()
            if len(text) >= min_len:
                store.update_item(row["id"], summary=text[:max_len])
                filled += 1
    return {"ozetsiz": len(rows), "sayfadan_doldurulan": filled}


_STOP = {"a", "an", "the", "of", "for", "to", "in", "on", "with", "and", "via", "from", "by",
         "at", "is", "are", "towards", "toward", "using", "your", "you", "we", "how", "why", "what"}


def topic_bigrams(title: str) -> set[tuple[str, str]]:
    """Başlıktaki anlamlı ardışık kelime çiftleri; ortak çift = aynı konu sayılır."""
    words = [w[:-1] if len(w) > 3 and w.endswith("s") else w
             for w in re.findall(r"[\w-]+", title.lower()) if w not in _STOP]
    return set(zip(words, words[1:]))


def run_enrich(store: Store, s: Settings, run_id: int) -> dict:
    """Puan sırasıyla ilerler; top_n kadar zenginleştirilmiş haber olunca durur.
    Çeşitlilik: kaynak başına en fazla max_per_source_selected haber, aynı konudan bir haber."""
    target = s.scoring.top_n
    chosen = store.db.execute(
        "SELECT * FROM items WHERE run_id=? AND status NOT IN (?, ?, ?, ?)",
        (run_id, Status.FILTERED, Status.SCORED, Status.SELECTED, Status.REJECTED),
    ).fetchall()
    done = len(chosen)
    per_source = Counter(r["source"] for r in chosen)
    topics = [topic_bigrams(r["title"]) for r in chosen]
    rows = store.db.execute(
        "SELECT * FROM items WHERE run_id=? AND status IN (?, ?) ORDER BY score DESC",
        (run_id, Status.SCORED, Status.SELECTED),
    ).fetchall()
    rejected = skipped = 0
    with http_client(timeout=s.enrich.timeout) as client:
        for row in rows:
            if done >= target:
                break
            bigrams = topic_bigrams(row["title"])
            if (per_source[row["source"]] >= s.scoring.max_per_source_selected
                    or any(bigrams & t for t in topics)):
                skipped += 1
                continue
            store.update_item(row["id"], status=Status.SELECTED)
            text = source_text(client, row)
            min_chars = s.enrich.min_chars.get(row["kind"], s.enrich.min_chars.get("default", 1500))
            if len(text) < min_chars:
                store.reject(row["id"], f"yetersiz kaynak metni ({len(text)} karakter)")
                rejected += 1
                continue
            store.update_item(row["id"], status=Status.ENRICHED, content=text[: s.enrich.max_chars])
            done += 1
            per_source[row["source"]] += 1
            topics.append(bigrams)
    return {"zenginlestirilen": done, "yetersiz_kaynak": rejected, "cesitlilik_icin_atlanan": skipped}
