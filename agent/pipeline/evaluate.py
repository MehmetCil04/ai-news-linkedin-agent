"""Prompt değerlendirmesi: daha önce yazılmış haberleri güncel prompt ve kurallarla yeniden yazar,
eski ve yeni taslağı yan yana bir dosyaya koyar.

Haberlerin durumu, taslak geçmişi ve tablo değişmez; yalnızca model istekleri harcanır
(haber başına yaklaşık 2–4 istek). Kaynak metinler veritabanından okunur.
"""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

from agent.config import OUT_DIR, Settings
from agent.core.store import Store
from agent.llm.client import LLM, LLMError
from agent.pipeline.checks import check_post, split_hashtags, word_count
from agent.pipeline.compare import ensure_content
from agent.pipeline.spelling import suspicious_words
from agent.pipeline.verify import Decision, decide, issues, rewrite_for_verify, summary, verify_post
from agent.pipeline.write import attach_link, check_draft, clean_post, post_link, strip_link, write_checked

log = logging.getLogger(__name__)


def last_pushed_ids(store: Store) -> list[str]:
    run = store.last_done_run()
    if run is None:
        return []
    rows = store.db.execute("SELECT id FROM items WHERE run_id=? AND status='pushed' ORDER BY score DESC",
                            (run["id"],)).fetchall()
    return [r["id"] for r in rows]


def evaluate_one(s: Settings, llm: LLM, row) -> list[str]:
    lines = [f"## {row['title']}", row["url"], ""]
    try:
        draft, writer, errors = write_checked(s, llm, row)
        title, post = draft.baslik.strip(), clean_post(draft.post)
        verdict = ""
        if not errors:
            result, checker = verify_post(s, llm, row, post, writer)
            decision = decide(result)
            verdict = f"{decision} — {summary(result)} ({checker})"
            if decision == Decision.FIX:
                new, writer = rewrite_for_verify(s, llm, row, post, writer, issues(result), title)
                title, post = new.baslik.strip() or title, clean_post(new.post)
                errors = check_draft(s, new, row)
                if not errors:
                    result, checker = verify_post(s, llm, row, post, writer)
                    verdict += f" → düzeltme sonrası: {decide(result)} — {summary(result)}"
            problems = issues(result)
            if problems:
                verdict += "\n" + "\n".join(f"  - {p}" for p in problems)
        status = "✓ kontrollerden geçti" if not errors else "✗ " + " | ".join(errors)
        typos = suspicious_words(post, row["content"] or "")
        if typos:
            status += f" · yazım şüphesi: {', '.join(typos)}"
        body, _ = split_hashtags(post)
        lines += [f"### Yeni ({writer})", "", f"{status} · {word_count(body)} kelime", "",
                  f"Doğrulama: {verdict or 'yapılmadı (kontrol hatası)'}", "",
                  f"**Başlık:** {title}", "", "```text", attach_link(s, post, post_link(row)), "```", ""]
    except LLMError as e:
        lines += ["### Yeni", "", f"**Yazılamadı:** {e}", ""]
    return lines


def run_eval(store: Store, s: Settings, llm: LLM, item_ids: list[str]) -> Path:
    rows = ensure_content(store, s, item_ids)
    out = [f"# Prompt değerlendirmesi — {datetime.now():%Y-%m-%d %H:%M}", "",
           "Eski taslak: veritabanındaki son sürüm (tabloda düzelttiysen o metin). "
           "Yeni taslak: güncel prompt, sözlük, örnekler ve kod kontrolleriyle.", ""]
    for row in rows:
        log.info("değerlendirme: %s", row["title"][:60])
        prev = store.latest_draft(row["id"])
        new_lines = evaluate_one(s, llm, row)
        out += new_lines[:3]
        if prev is not None:
            old_post = prev["final_text"] or prev["post"]
            old_errors = check_post(strip_link(old_post), row["content"], s.writing, title=prev["baslik"] or row["title"])
            out += [f"### Eski ({prev['model']})", "",
                    "Bugünkü kurallara göre: " + (" | ".join(old_errors) if old_errors else "geçiyor"), "",
                    "```text", old_post, "```", ""]
        out += new_lines[3:]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"degerlendirme-{datetime.now():%Y%m%d-%H%M}.md"
    path.write_text("\n".join(out), encoding="utf-8")
    return path
