"""Sheets ↔ veritabanı.

sync: tablodaki durum, red sebebi, son metin ve yayın bilgisini taslaklara geri yazar;
      son_tarih'i geçmiş onaysız satırları 'suresi_doldu' yapar.
push: doğrulanmış taslakları puan sırasıyla 'sira' ve 'son_tarih' vererek ekler
      (id zaten tablodaysa tekrar eklemez).
"""

from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import date, timedelta

from agent.config import Settings
from agent.core.models import Status
from agent.core.store import Store, days_ago, iso, now
from agent.integrations.sheets import Sheet
from agent.pipeline.spelling import suspicious_words
from agent.pipeline.write import strip_link

log = logging.getLogger(__name__)


def next_monday(today: date) -> date:
    return today + timedelta(days=(7 - today.weekday()) or 7)


def expiry_date(today: date, publish_weekdays: list[int]) -> date:
    """Son tarih: yarından itibaren ilk yayın gününün haftasını kapsar (o haftanın
    ertesi Pazartesisi). Pazartesi çalışması → o haftanın Salı+Perşembesi; Perşembe
    çalışması → gelecek haftanın Salı+Perşembesi."""
    d = today + timedelta(days=1)
    while d.weekday() not in publish_weekdays:
        d += timedelta(days=1)
    return next_monday(d)


def run_sync(store: Store, sheet: Sheet, today: date) -> dict:
    expired, synced = [], 0
    for r in sheet.rows():
        item_id = r.get("id", "").strip()
        if not item_id:
            continue
        status = r.get("durum", "").strip().lower()
        if status in ("taslak", "onay") and r.get("son_tarih") and r["son_tarih"] < today.isoformat():
            expired.append((r["_row"], "durum", "suresi_doldu"))
            status = "suresi_doldu"
        draft = store.latest_draft(item_id)
        if draft is None:
            continue
        store.update_draft(draft["id"], sheet_status=status, final_text=r.get("post_metni", ""),
                           red_sebebi=r.get("red_sebebi", "").strip(),
                           yayin_tarihi=r.get("yayin_tarihi", ""), yayin_linki=r.get("yayin_linki", ""),
                           synced_at=iso(now()))
        synced += 1
    sheet.set_cells(expired)
    return {"senkronize": synced, "suresi_dolan": len(expired)}


def scoring_context(store: Store, published_days: int = 60, rejected_weeks: int = 8) -> str:
    """Puanlama için: son paylaşılan konular (tekrar önerilmesin) ve red sebepleri."""
    published = store.db.execute(
        "SELECT i.title FROM drafts d JOIN items i ON i.id = d.item_id"
        " WHERE d.sheet_status = 'yayinlandi' AND d.synced_at >= ? GROUP BY i.id",
        (iso(days_ago(published_days)),),
    ).fetchall()
    # 'kotu_turkce' yazımla ilgili, konuyla değil: puanlamaya "bu konuyu düşük puanla" diye gitmez.
    rejected = store.db.execute(
        "SELECT i.title, d.red_sebebi FROM drafts d JOIN items i ON i.id = d.item_id"
        " WHERE d.sheet_status = 'red' AND d.synced_at >= ? AND COALESCE(d.red_sebebi, '') != 'kotu_turkce'"
        " GROUP BY i.id",
        (iso(days_ago(rejected_weeks * 7)),),
    ).fetchall()
    parts = []
    if published:
        parts.append("Son günlerde zaten paylaşılan konular (benzerlerini düşük puanla):\n"
                     + "\n".join(f"- {r['title']}" for r in published))
    if rejected:
        by_reason = defaultdict(list)
        for r in rejected:
            by_reason[r["red_sebebi"] or "sebep belirtilmedi"].append(r["title"])
        parts.append("Editörün reddettiği haberler ve sebepleri (benzer haberleri düşük puanla):\n"
                     + "\n".join(f"- {reason}: " + "; ".join(titles[:5])
                                 for reason, titles in by_reason.items()))
    return "\n\n".join(parts)


def run_push(store: Store, s: Settings, sheet: Sheet, run_id: int, week: str, today: date) -> dict:
    existing = sheet.rows()
    ids = {r["id"] for r in existing}
    sira = max((int(r["sira"]) for r in existing if r.get("hafta") == week and r.get("sira", "").isdigit()),
               default=0)
    deadline = expiry_date(today, s.schedule.publish_weekdays).isoformat()
    new_rows, pushed = [], []
    rows = store.db.execute(
        "SELECT * FROM items WHERE run_id=? AND status=? ORDER BY score DESC", (run_id, Status.VERIFIED)
    ).fetchall()
    for row in rows:
        if row["id"] in ids:
            pushed.append(row["id"])
            continue
        draft = store.latest_draft(row["id"])
        reason = json.loads(row["score_detail"] or "{}").get("reason", "")
        verification = json.loads(row["verification"] or "{}").get("summary", "")
        typos = suspicious_words(strip_link(draft["post"]), row["content"] or "")
        if typos:
            verification += f" · yazım şüphesi: {', '.join(typos)}"
        sira += 1
        new_rows.append([row["id"], week, sira, deadline, draft["baslik"] or row["title"], row["url"],
                         f"{row['score']:.1f} — {reason}", draft["post"], verification,
                         "taslak", "", "", "", row["title"]])
        pushed.append(row["id"])
    sheet.append(new_rows)
    for item_id in pushed:
        store.update_item(item_id, status=Status.PUSHED)
    log.info("Sheets'e %d taslak eklendi (son tarih %s)", len(new_rows), deadline)
    return {"eklenen": len(new_rows), "son_tarih": deadline}
