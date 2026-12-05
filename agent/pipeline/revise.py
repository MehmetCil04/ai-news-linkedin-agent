"""Editör notuyla revize (Telegram'dan /revize): mevcut taslak + not → yeniden yazım,
kod kontrolleri (gerekirse bir düzeltme), doğrulama (gerekirse bir düzeltme).

Haftalık akıştan farkı: sonuç elenmez. Kalan sorunlar uyarı olarak editöre gösterilir; karar onun.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from dataclasses import dataclass, field

from agent.config import Settings
from agent.llm.client import LLM, AllModelsFailed
from agent.pipeline import prompts
from agent.pipeline.verify import Decision, decide, issues, rewrite_for_verify, summary, verify_post
from agent.pipeline.write import DraftOut, check_draft, clean_post, write_prompt

log = logging.getLogger(__name__)
MIN_REQUESTS = 4   # revize başına en az bu kadar ücretsiz istek kalmış olmalı


@dataclass
class Revision:
    title: str
    post: str
    model: str
    claims: list = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    verification: str = ""
    problems: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.errors and not self.problems


def revise(s: Settings, llm: LLM, row: sqlite3.Row, title: str, post: str, note: str) -> Revision:
    messages = [
        {"role": "user", "content": write_prompt(s, row)},
        {"role": "assistant", "content": json.dumps({"baslik": title, "post": post}, ensure_ascii=False)},
        {"role": "user", "content": prompts.render("revise", note=note)},
    ]
    res = llm.complete("write", messages, schema=DraftOut, temperature=0.4)
    draft, writer = res.data, res.model
    errors = check_draft(s, draft, row)
    if errors:
        log.info("revize kontrol: %s → %s", row["title"][:50], " | ".join(errors))
        fix = messages + [{"role": "assistant", "content": res.text},
                          {"role": "user", "content": prompts.render(
                              "fix", errors="\n".join(f"- {e}" for e in errors))}]
        try:
            res = llm.complete("write", fix, schema=DraftOut, temperature=0.4, only=writer)
            draft, errors = res.data, check_draft(s, res.data, row)
        except AllModelsFailed as e:
            log.warning("revize düzeltmesi başarısız: %s", e)

    out = Revision(draft.baslik.strip() or title, clean_post(draft.post), writer,
                   [c.model_dump() for c in draft.claims], errors)
    if errors:
        return out

    result, checker = verify_post(s, llm, row, out.post, writer)
    if decide(result) == Decision.FIX:
        new, writer = rewrite_for_verify(s, llm, row, out.post, writer, issues(result), out.title)
        new_errors = check_draft(s, new, row)
        if not new_errors:
            out = Revision(new.baslik.strip() or out.title, clean_post(new.post), writer,
                           [c.model_dump() for c in new.claims])
            result, checker = verify_post(s, llm, row, out.post, writer)
    out.verification = summary(result)
    out.problems = issues(result)
    log.info("revize: %s → %s (%s)", row["title"][:50], out.verification, writer)
    return out
