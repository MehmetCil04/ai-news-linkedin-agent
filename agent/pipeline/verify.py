"""Doğrulama: yazım modelinden farklı bir model posttaki iddiaları kaynakla
karşılaştırır (ör. Sonnet yazar, Haiku denetler). Karar (GEÇTİ / DÜZELT / REDDET) modelin hükümlerinden kodda çıkarılır."""

from __future__ import annotations

import json
import logging
import sqlite3
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from agent.config import Settings
from agent.core.models import Status
from agent.core.store import Store
from agent.llm.client import LLM
from agent.pipeline import prompts
from agent.pipeline.checks import split_hashtags
from agent.pipeline.write import DraftOut, attach_link, check_draft, clean_post, post_link, strip_link, write_prompt

log = logging.getLogger(__name__)


class VerifiedClaim(BaseModel):
    claim: str
    verdict: Literal["destekleniyor", "kismen", "desteklenmiyor"]
    evidence: str = ""
    note: str = ""


class VerifyOut(BaseModel):
    claims: list[VerifiedClaim]
    attribution_ok: bool = True
    attribution_note: str = ""


class Decision(StrEnum):
    PASS = "GECTI"
    FIX = "DUZELT"
    REJECT = "REDDET"


def decide(v: VerifyOut) -> Decision:
    """Desteklenmeyen iddiaların yarısı ya da fazlası → REDDET; herhangi bir sorun → DÜZELT."""
    bad = [c for c in v.claims if c.verdict == "desteklenmiyor"]
    partial = [c for c in v.claims if c.verdict == "kismen"]
    if not v.claims:
        return Decision.FIX if not v.attribution_ok else Decision.PASS
    if len(bad) * 2 >= len(v.claims):
        return Decision.REJECT
    if bad or partial or not v.attribution_ok:
        return Decision.FIX
    return Decision.PASS


MAX_PARTIAL_AFTER_FIX = 2


def decide_after_fix(v: VerifyOut) -> Decision:
    """Düzeltmeden sonra: desteksiz iddia ya da atıf sorunu → REDDET. Yalnızca en fazla
    MAX_PARTIAL_AFTER_FIX "kısmen" kaldıysa GEÇTİ: notlar Sheets/Telegram'da editöre gösterilir,
    son karar insan onayında. (16.10: Haiku her turda yeni bir "kısmen" bulduğu için 5/5 elendi.)"""
    partial = sum(c.verdict == "kismen" for c in v.claims)
    if any(c.verdict == "desteklenmiyor" for c in v.claims) or not v.attribution_ok:
        return Decision.REJECT
    return Decision.PASS if partial <= MAX_PARTIAL_AFTER_FIX else Decision.REJECT


def editor_warnings(v: VerifyOut, n: int = 160) -> str:
    """Geçen taslakta kalan "kısmen" iddialar, editörün bakması için."""
    items = [f'"{c.claim[:n]}"' + (f" — {c.note[:n]}" if c.note else "") for c in v.claims if c.verdict == "kismen"]
    return ("⚠ editör baksın: " + " | ".join(items)) if items else ""


def summary(v: VerifyOut) -> str:
    """Sheets'teki 'dogrulama' sütunu için kısa özet."""
    n = len(v.claims)
    ok = sum(c.verdict == "destekleniyor" for c in v.claims)
    parts = [f"{n} iddia, {ok} destekli"]
    if n - ok:
        parts.append(f"{n - ok} sorunlu")
    if not v.attribution_ok:
        parts.append("atıf sorunu")
    return ", ".join(parts)


def issues(v: VerifyOut) -> list[str]:
    out = []
    for c in v.claims:
        if c.verdict != "destekleniyor":
            label = "Kaynakta yok" if c.verdict == "desteklenmiyor" else "Kısmen doğru"
            out.append(f"{label}: \"{c.claim}\"" + (f" — {c.note}" if c.note else ""))
    if not v.attribution_ok:
        out.append("Atıf hatası: post, şirketi bu çalışmanın parçası gibi gösteriyor."
                   + (f" {v.attribution_note}" if v.attribution_note else ""))
    return out


def verify_post(s: Settings, llm: LLM, row: sqlite3.Row, post: str, writer: str) -> tuple[VerifyOut, str]:
    body, _ = split_hashtags(post)
    prompt = prompts.render("verify", company_name=s.company.name, title=row["title"],
                            content=row["content"], post=body)
    res = llm.complete("verify", [{"role": "user", "content": prompt}], schema=VerifyOut,
                       temperature=0, exclude={writer})
    return res.data, res.model


def rewrite_for_verify(s: Settings, llm: LLM, row: sqlite3.Row, post: str, writer: str,
                       problems: list[str], title: str = "") -> tuple[DraftOut, str]:
    """Doğrulama sorunlarıyla bir kez yeniden yazdırır (önce aynı yazım modeli)."""
    messages = [
        {"role": "user", "content": write_prompt(s, row)},
        {"role": "assistant", "content": json.dumps({"baslik": title, "post": post}, ensure_ascii=False)},
        {"role": "user", "content": prompts.render(
            "fix", errors="\n".join(f"- {p}" for p in problems))},
    ]
    try:
        res = llm.complete("write", messages, schema=DraftOut, temperature=0.4, only=writer)
    except Exception:
        res = llm.complete("write", messages, schema=DraftOut, temperature=0.4)
    return res.data, res.model


def verify_one(store: Store, s: Settings, llm: LLM, row: sqlite3.Row, run_id: int) -> Decision:
    draft = store.latest_draft(row["id"])
    post, writer, title = clean_post(strip_link(draft["post"])), draft["model"], draft["baslik"] or ""

    result, checker = verify_post(s, llm, row, post, writer)
    decision = decide(result)
    log.info("doğrulama: %s → %s (%s; %s)", row["title"][:50], decision, summary(result), checker)

    if decision == Decision.FIX:
        new, writer = rewrite_for_verify(s, llm, row, post, writer, issues(result), title)
        new_post = clean_post(new.post)
        errors = check_draft(s, new, row)
        store.add_draft(row["id"], run_id, attach_link(s, new_post, post_link(row)),
                        [c.model_dump() for c in new.claims], writer, title=new.baslik.strip() or title)
        if errors:
            decision = Decision.REJECT
            reason = "düzeltme sonrası kontrol: " + " | ".join(errors)
        else:
            result, checker = verify_post(s, llm, row, new_post, writer)
            decision = decide_after_fix(result)
            reason = "düzeltme sonrası doğrulama: " + " | ".join(issues(result))
            log.info("yeniden doğrulama: %s → %s (%s)", row["title"][:50], decision, summary(result))
    else:
        reason = "doğrulama: " + " | ".join(issues(result))

    text = summary(result)
    if decision == Decision.PASS and editor_warnings(result):
        text += " · " + editor_warnings(result)
    store.update_item(row["id"], verification=json.dumps(
        {"summary": text, "decision": decision, "model": checker,
         "claims": [c.model_dump() for c in result.claims],
         "attribution_ok": result.attribution_ok}, ensure_ascii=False))
    if decision == Decision.PASS:
        store.update_item(row["id"], status=Status.VERIFIED)
    else:
        store.reject(row["id"], reason[:1000])
    return decision


def run_verify(store: Store, s: Settings, llm: LLM, run_id: int) -> dict:
    counts = {d.value: 0 for d in Decision}
    for row in store.items(Status.CHECKED, run_id):
        counts[verify_one(store, s, llm, row, run_id)] += 1
    return {"gecen": counts[Decision.PASS], "elenen": counts[Decision.REJECT] + counts[Decision.FIX]}

