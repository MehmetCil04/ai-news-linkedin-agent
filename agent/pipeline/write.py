"""Post yazımı: marka diline uygun Türkçe post + iddia listesi."""

from __future__ import annotations

import logging
import re
import sqlite3

from pydantic import BaseModel

from agent.config import Settings
from agent.core.models import Status
from agent.core.store import Store
from agent.llm.client import LLM, AllModelsFailed
from agent.pipeline import prompts
from agent.pipeline.checks import check_post

log = logging.getLogger(__name__)


class Claim(BaseModel):
    claim: str
    evidence: str = ""


class DraftOut(BaseModel):
    baslik: str = ""
    post: str
    claims: list[Claim] = []


_HASHTAG_LINE = re.compile(r"^\s*(#\w+\s*)+$", re.U)


def add_link(post: str, url: str) -> str:
    """Kaynak linkini hashtag satırının önüne ekler (link modele yazdırılmaz)."""
    lines = post.strip().splitlines()
    link = f"Kaynak: {url}"
    if lines and _HASHTAG_LINE.match(lines[-1]):
        return "\n".join(lines[:-1]).rstrip() + f"\n\n{link}\n\n{lines[-1].strip()}"
    return post.strip() + f"\n\n{link}"


def attach_link(s: Settings, post: str, url: str) -> str:
    """Ayara göre linki posta ekler; 'yorum' modunda post linksiz kalır (Make ilk yoruma yazar)."""
    return post.strip() if s.writing.link_placement == "yorum" else add_link(post, url)


def strip_link(post: str) -> str:
    """add_link'in eklediği 'Kaynak: …' satırını çıkarır (kontrol ve doğrulamaya gövde gider)."""
    lines = [ln for ln in post.splitlines() if not ln.startswith("Kaynak: ")]
    return "\n".join(lines).replace("\n\n\n", "\n\n").strip()


def post_link(row: sqlite3.Row) -> str:
    return row["url"]


def write_prompt(s: Settings, row: sqlite3.Row) -> str:
    w = s.writing
    return prompts.render(
        "write",
        company_name=s.company.name, company_domain=s.company.domain,
        brand_guide=prompts.brand_guide(), examples=prompts.examples(),
        glossary="\n".join(f"- {en} → {tr}" for en, tr in w.terms.items()) or "(yok)",
        banned_words=", ".join(w.banned_words), min_words=w.min_words, max_words=w.max_words,
        min_hashtags=w.min_hashtags, max_hashtags=w.max_hashtags,
        hashtags=" ".join(f"#{t}" for t in w.hashtags),
        list_min=w.list_items[0], list_max=w.list_items[1],
        max_first_line_chars=w.max_first_line_chars, max_title_chars=w.max_title_chars,
        max_paragraph_sentences=w.max_paragraph_sentences,
        title=row["title"], url=post_link(row),
        kind="akademik makale" if row["kind"] == "paper" else "haber",
        content=row["content"],
    )


def clean_post(text: str) -> str:
    return text.replace("\\n", "\n").strip()


def check_draft(s: Settings, draft: DraftOut, row: sqlite3.Row) -> list[str]:
    return check_post(clean_post(draft.post), row["content"], s.writing, title=draft.baslik)


def write_checked(s: Settings, llm: LLM, row: sqlite3.Row) -> tuple[DraftOut, str, list[str]]:
    """Yazar ve kontrol eder. Geçemezse aynı model hata listesiyle bir kez düzeltir;
    yine geçemezse başka bir modelle baştan yazılır. (taslak, model, kalan hatalar) döner."""
    messages = [{"role": "user", "content": write_prompt(s, row)}]
    tried: set[str] = set()
    last: tuple[DraftOut, str, list[str]] | None = None
    for attempt in range(2):
        try:
            res = llm.complete("write", messages, schema=DraftOut, temperature=0.6, exclude=tried)
        except AllModelsFailed:
            if last is None:
                raise       # hiç yazılamadı: çalışma durur, sonra devam edilir
            break           # denenecek başka model kalmadı
        tried.add(res.model)
        draft, errors = res.data, check_draft(s, res.data, row)
        if not errors:
            return draft, res.model, []
        log.info("kontrol: %s (%s) → %s", row["title"][:50], res.model, " | ".join(errors))
        fix = messages + [
            {"role": "assistant", "content": res.text},
            {"role": "user", "content": prompts.render("fix", errors="\n".join(f"- {e}" for e in errors))},
        ]
        try:
            res = llm.complete("write", fix, schema=DraftOut, temperature=0.4, only=res.model)
            draft = res.data
            errors = check_draft(s, draft, row)
        except AllModelsFailed as e:
            log.warning("düzeltme isteği başarısız: %s", e)
        if not errors:
            return draft, res.model, []
        last = (draft, res.model, errors)
    return last


def run_write(store: Store, s: Settings, llm: LLM, run_id: int) -> dict:
    """Model hataları (AllModelsFailed, QuotaExceeded) yukarı çıkar; yazılmış
    taslaklar kayıtlı kaldığı için çalışma sonra kaldığı yerden devam eder."""
    passed = failed = 0
    for row in store.items(Status.ENRICHED, run_id):
        draft, model, errors = write_checked(s, llm, row)
        post = attach_link(s, clean_post(draft.post), post_link(row))
        store.add_draft(row["id"], run_id, post, [c.model_dump() for c in draft.claims], model,
                        title=draft.baslik.strip())
        if errors:
            store.reject(row["id"], "kontrol: " + " | ".join(errors))
            failed += 1
            log.info("elendi (kontrol): %s", row["title"][:60])
        else:
            store.update_item(row["id"], status=Status.CHECKED)
            passed += 1
            log.info("yazıldı: %s (%s)", row["title"][:60], model)
    return {"gecen": passed, "kontrolden_kalan": failed}
