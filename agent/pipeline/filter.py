"""Ön eleme (model kullanmaz): tarih, anahtar kelime, başlık benzerliği, aday sınırı."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict

from rapidfuzz import fuzz

from agent.config import FilterCfg, Settings
from agent.core.models import Status
from agent.core.store import Store, days_ago, parse_dt


def keyword_pattern(words: list[str]) -> re.Pattern:
    alts = sorted((re.escape(w.lower()) for w in words), key=len, reverse=True)
    return re.compile(r"(?<![\w-])(" + "|".join(alts) + r")(?![\w-])", re.I)


def similar(a: str, b: str, threshold: int) -> bool:
    return fuzz.token_sort_ratio(a.lower(), b.lower()) >= threshold


def run_filter(store: Store, s: Settings, run_id: int) -> dict:
    f: FilterCfg = s.filter
    ai_re, domain_re = keyword_pattern(f.ai_keywords), keyword_pattern(f.domain_keywords)
    oldest = days_ago(s.schedule.max_window_days)
    previous = store.processed_titles(days_ago(f.dedupe_days))
    stats = defaultdict(int)

    survivors: list[tuple[sqlite3.Row, int]] = []
    for row in store.items(Status.COLLECTED):
        text = f"{row['title']} {row['summary']}"
        extra = json.loads(row["extra"])
        if parse_dt(row["published_at"]) < oldest:
            store.reject(row["id"], "eski")
            stats["eski"] += 1
        elif extra.get("needs_ai_keyword") and not ai_re.search(text):
            store.reject(row["id"], "anahtar kelime yok")
            stats["anahtar_kelime_yok"] += 1
        elif any(similar(row["title"], t, f.title_similarity) for t in previous):
            store.reject(row["id"], "daha önce işlendi (benzer başlık)")
            stats["daha_once_islendi"] += 1
        else:
            domain_hits = len({m.lower() for m in domain_re.findall(text)})
            survivors.append((row, domain_hits))

    # Aynı haftada benzer başlık: sinyali yüksek olan kalır.
    survivors.sort(key=lambda x: x[0]["signal"], reverse=True)
    unique: list[tuple[sqlite3.Row, int]] = []
    for row, hits in survivors:
        if any(similar(row["title"], u["title"], f.title_similarity) for u, _ in unique):
            store.reject(row["id"], "tekrar (benzer başlık)")
            stats["tekrar"] += 1
        else:
            unique.append((row, hits))

    # Öncelik: alan kelimesi sayısı + kaynağın içinde normalize sinyal.
    max_signal = defaultdict(float)
    for row, _ in unique:
        max_signal[row["source"]] = max(max_signal[row["source"]], row["signal"])

    def prio(x: tuple[sqlite3.Row, int]) -> float:
        row, hits = x
        return hits + row["signal"] / (max_signal[row["source"]] or 1)

    unique.sort(key=prio, reverse=True)
    per_source = defaultdict(int)
    chosen = []
    for row, hits in unique:
        cap = f.max_per_source.get(row["source"], f.max_candidates)
        if per_source[row["source"]] < cap and len(chosen) < f.max_candidates:
            per_source[row["source"]] += 1
            chosen.append(row["id"])
            store.update_item(row["id"], status=Status.FILTERED, run_id=run_id)
        else:
            store.reject(row["id"], "aday sınırı")
            stats["aday_siniri"] += 1

    stats["aday"] = len(chosen)
    return dict(stats)

