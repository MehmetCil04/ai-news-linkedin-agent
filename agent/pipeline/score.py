"""Toplu puanlama: adaylar gruplar halinde rubriğe göre puanlanır."""

from __future__ import annotations

import logging
import random
import sqlite3

from pydantic import BaseModel, Field

from agent.config import Settings
from agent.core.models import Status
from agent.core.store import Store
from agent.llm.client import LLM, LLMError
from agent.pipeline.prompts import render

log = logging.getLogger(__name__)

_Score = Field(ge=0, le=10)


class ScoreRow(BaseModel):
    i: int
    novelty: int = _Score
    impact: int = _Score
    relevance: int = _Score
    clarity: int = _Score
    reason: str = ""


def total(row: ScoreRow, reliability: int, weights: dict[str, float]) -> float:
    parts = {
        "novelty": row.novelty, "impact": row.impact, "relevance": row.relevance,
        "clarity": row.clarity, "reliability": reliability,
    }
    return round(sum(weights.get(k, 0) * v for k, v in parts.items()), 2)


def format_items(rows: list[sqlite3.Row]) -> str:
    blocks = []
    for n, r in enumerate(rows, 1):
        summary = " ".join((r["summary"] or "").split())[:600] or "(özet yok)"
        blocks.append(f"[{n}] {r['title']}\nKaynak: {r['source']} ({r['kind']})\nÖzet: {summary}")
    return "\n\n".join(blocks)


CRITERIA = ("novelty", "impact", "relevance", "clarity")


def score_batch(s: Settings, llm: LLM, batch: list[sqlite3.Row], context: str) -> tuple[dict[str, ScoreRow], str]:
    prompt = render("score", company_domain=s.company.domain, context=context or "(yok)",
                    items=format_items(batch))
    result = llm.complete("score", [{"role": "user", "content": prompt}],
                          schema=list[ScoreRow], temperature=0.2)
    by_index = {r.i: r for r in result.data}
    return {row["id"]: by_index[n] for n, row in enumerate(batch, 1) if n in by_index}, result.model


def averaged(rows: list[ScoreRow]) -> ScoreRow:
    """Turların ortalaması; tam sayı alanlar float olur (ağırlıklı toplam için sorun değil)."""
    avg = {k: sum(getattr(r, k) for r in rows) / len(rows) for k in CRITERIA}
    return ScoreRow.model_construct(i=rows[0].i, reason=rows[0].reason, **avg)


def run_score(store: Store, s: Settings, llm: LLM, run_id: int, context: str = "") -> dict:
    """Her aday scoring.passes kez puanlanır, kriter puanlarının ortalaması alınır. Sonraki
    turlarda sıra karıştırılır: her haber farklı bir grupla, farklı sırada değerlendirilir.
    Ücretsiz modellerin puanları turdan tura ~1 puan oynuyor; ortalama seçimi dengeler."""
    pending = store.items(Status.FILTERED, run_id)
    size = s.scoring.batch_size
    rounds: dict[str, list[ScoreRow]] = {}
    models: dict[str, list[str]] = {}
    failed = 0

    # 1. tur: her grup hemen kaydedilir (çalışma yarıda kalırsa puanlananlar tekrarlanmaz).
    for b in range(0, len(pending), size):
        batch = pending[b:b + size]
        got, model = score_batch(s, llm, batch, context)
        for row in batch:
            sr = got.get(row["id"])
            if sr is None:
                store.reject(row["id"], "puanlanamadı")
                failed += 1
                continue
            rounds[row["id"]], models[row["id"]] = [sr], [model]
            store.update_item(row["id"], status=Status.SCORED,
                              score=total(sr, row["reliability"], s.scoring.weights),
                              score_detail=sr.model_dump() | {"model": model})
        log.info("puanlama 1. tur: %d/%d (%s)", min(b + size, len(pending)), len(pending), model)

    # Ek turlar: başarısız olursa ilk turun puanı geçerli kalır.
    scored = [r for r in pending if r["id"] in rounds]
    extra_ok = 0
    for p in range(1, s.scoring.passes):
        order = random.Random(f"{run_id}:{p}").sample(scored, len(scored))
        try:
            for b in range(0, len(order), size):
                batch = order[b:b + size]
                got, model = score_batch(s, llm, batch, context)
                for row in batch:
                    if row["id"] not in got:
                        continue
                    rounds[row["id"]].append(got[row["id"]])
                    models[row["id"]].append(model)
                    avg = averaged(rounds[row["id"]])
                    store.update_item(row["id"], score=total(avg, row["reliability"], s.scoring.weights),
                                      score_detail={k: round(getattr(avg, k), 2) for k in CRITERIA}
                                      | {"reason": avg.reason, "model": ", ".join(models[row["id"]]),
                                         "turlar": [r.model_dump(exclude={"i"}) for r in rounds[row["id"]]]})
                    extra_ok += 1
                log.info("puanlama %d. tur: %d/%d (%s)", p + 1, min(b + size, len(order)), len(order), model)
        except LLMError as e:
            log.warning("puanlama %d. turu tamamlanamadı, eldeki puanlar kullanılıyor: %s", p + 1, e)
            break
    return {"puanlanan": len(scored), "puanlanamayan": failed, "ek_tur_puani": extra_ok}


def top_scored(store: Store, run_id: int, limit: int) -> list[sqlite3.Row]:
    return store.db.execute(
        "SELECT * FROM items WHERE run_id=? AND score IS NOT NULL ORDER BY score DESC LIMIT ?",
        (run_id, limit),
    ).fetchall()
