"""Haftalık çalışma: adımları sırayla yürütür, yarıda kalırsa kaldığı adımdan devam eder."""

from __future__ import annotations

import fcntl
import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Iterator
from zoneinfo import ZoneInfo

import httpx

from agent.config import DATA_DIR, OUT_DIR, Secrets, Settings
from agent.core.models import Status
from agent.core.store import Store, iso, now
from agent.integrations import telegram
from agent.integrations.sheets import GSheet, Sheet
from agent.llm.client import LLM, AllModelsFailed, QuotaExceeded
from agent.pipeline.collect import collect
from agent.pipeline.enrich import fill_summaries, run_enrich
from agent.pipeline.filter import run_filter
from agent.pipeline.score import run_score
from agent.pipeline.sheet_sync import run_push, run_sync, scoring_context
from agent.pipeline.verify import run_verify
from agent.pipeline.write import run_write

log = logging.getLogger(__name__)

LLM_ROLES = ["score", "write", "verify"]


class AlreadyRunning(RuntimeError):
    pass


@dataclass
class Ctx:
    store: Store
    settings: Settings
    secrets: Secrets
    run_id: int
    dry: bool
    stats: dict = field(default_factory=dict)
    _llm: LLM | None = None
    _sheet: Sheet | None = None

    @property
    def sheet(self) -> Sheet:
        if self._sheet is None:
            self._sheet = open_sheet(self.secrets)
        return self._sheet

    @property
    def today(self) -> date:
        return datetime.now(ZoneInfo(self.settings.schedule.timezone)).date()

    @property
    def week(self) -> str:
        return self.store.run(self.run_id)["week"]

    @property
    def llm(self) -> LLM:
        """İlk ihtiyaçta oluşturulur ve model sağlık kontrolü yapılır."""
        if self._llm is None:
            llm = LLM(self.settings.llm, self.secrets.openrouter_api_key, self.store, self.run_id)
            report = llm.health_check(LLM_ROLES, first_ok=True)
            down = [r["model"] for r in report if not r["ok"]]
            if down:
                log.warning("yanıt vermeyen modeller: %s", ", ".join(sorted(set(down))))
            for role in LLM_ROLES:
                if all(m in llm.unhealthy for m in llm.models(role)):
                    raise AllModelsFailed(role, {r["model"]: r["error"] for r in report if r["role"] == role})
            self.stats["saglik"] = {"yanit_vermeyen": sorted(set(down))}
            self._llm = llm
        return self._llm


def open_sheet(secrets: Secrets) -> Sheet:
    return GSheet(secrets.sheet_id, secrets.google_sa_file)


def online() -> bool:
    try:
        httpx.head("https://openrouter.ai", timeout=10)
        return True
    except httpx.HTTPError:
        return False


def step_sync(ctx: Ctx) -> dict:
    if ctx.dry:
        return {"atlandi": "kuru çalışma"}
    return run_sync(ctx.store, ctx.sheet, ctx.today)


def step_collect(ctx: Ctx) -> dict:
    return collect(ctx.store, ctx.settings)


def step_filter(ctx: Ctx) -> dict:
    return run_filter(ctx.store, ctx.settings, ctx.run_id)


def step_score(ctx: Ctx) -> dict:
    summaries = fill_summaries(ctx.store, ctx.settings, ctx.run_id)
    stats = run_score(ctx.store, ctx.settings, ctx.llm, ctx.run_id, context=scoring_context(ctx.store))
    return summaries | stats


def step_enrich(ctx: Ctx) -> dict:
    return run_enrich(ctx.store, ctx.settings, ctx.run_id)


def step_write(ctx: Ctx) -> dict:
    return run_write(ctx.store, ctx.settings, ctx.llm, ctx.run_id)


def step_verify(ctx: Ctx) -> dict:
    return run_verify(ctx.store, ctx.settings, ctx.llm, ctx.run_id)


def step_output(ctx: Ctx) -> dict:
    if ctx.dry:
        return {"dosya": str(write_markdown(ctx))}
    return run_push(ctx.store, ctx.settings, ctx.sheet, ctx.run_id, ctx.week, ctx.today)


def step_notify(ctx: Ctx) -> dict:
    if ctx.dry:
        return {"atlandi": "kuru çalışma"}
    from agent.bot import Bot

    sent = telegram.send(ctx.secrets.telegram_bot_token, ctx.secrets.telegram_chat_id,
                         summary_message(ctx))
    drafts = 0
    if sent and (ctx.stats.get("output") or {}).get("eklenen"):
        # Her taslak ayrı, düğmeli mesaj (✅ Onayla / ❌ Reddet); kararları `agent bot` işler.
        drafts = Bot(ctx.secrets, ctx.settings, ctx.store, lambda: ctx.sheet).send_pending(week=ctx.week)
    return {"gonderildi": bool(sent), "taslak_mesaji": drafts}


def summary_message(ctx: Ctx) -> str:
    st = ctx.stats
    fetched = sum((st.get("collect") or {}).get("fetched", {}).values())
    candidates = (st.get("filter") or {}).get("aday", 0)
    added = (st.get("output") or {}).get("eklenen", 0)
    lines = [f"Haftalık tarama bitti ({ctx.week}): {fetched} haber tarandı, {candidates} aday puanlandı, "
             f"{added} taslak hazır."]
    if added:
        lines.append(f"Son onay tarihi: {(st.get('output') or {}).get('son_tarih')}")
    else:
        reasons = ctx.store.db.execute(
            "SELECT reject_reason FROM items WHERE run_id=? AND status=? AND reject_reason IS NOT NULL"
            " AND (reject_reason LIKE 'kontrol%' OR reject_reason LIKE 'doğrulama%'"
            " OR reject_reason LIKE 'düzeltme%' OR reject_reason LIKE 'yetersiz%')",
            (ctx.run_id, Status.REJECTED)).fetchall()
        kinds = {}
        for r in reasons:
            k = r[0].split(":")[0].split(" (")[0]
            kinds[k] = kinds.get(k, 0) + 1
        lines.append("Bu hafta doğrulamadan geçen taslak çıkmadı."
                     + (" Sebepler: " + ", ".join(f"{n} {k}" for k, n in kinds.items()) if kinds else ""))
    errors = (st.get("collect") or {}).get("errors") or {}
    if errors:
        lines.append("Kaynak hatası: " + ", ".join(errors))
    down = (st.get("saglik") or {}).get("yanit_vermeyen") or []
    if down:
        lines.append("Yanıt vermeyen modeller: " + ", ".join(m.split("/")[-1] for m in down))
    lines.append(f"Tablo: https://docs.google.com/spreadsheets/d/{ctx.secrets.sheet_id}")
    warning = key_expiry_warning(ctx)
    if warning:
        lines.append(warning)
    return "\n".join(lines)


def key_expiry_warning(ctx: Ctx) -> str:
    info = ctx._llm.key_info() if ctx._llm else None
    expires = (info or {}).get("expires_at")
    if not expires:
        return ""
    left = (datetime.fromisoformat(expires.replace("Z", "+00:00")) - now()).days
    return f"⚠ OpenRouter API anahtarının süresi {left} gün sonra doluyor; yenisini .env'ye koy." if left < 30 else ""


STEPS: list[tuple[str, Callable[[Ctx], dict]]] = [
    ("sync", step_sync),
    ("collect", step_collect),
    ("filter", step_filter),
    ("score", step_score),
    ("enrich", step_enrich),
    ("write", step_write),
    ("verify", step_verify),
    ("output", step_output),
    ("notify", step_notify),
]
STEP_NAMES = [n for n, _ in STEPS]


def iso_week(dt: datetime | None = None) -> str:
    y, w, _ = (dt or datetime.now()).isocalendar()
    return f"{y}-W{w:02d}"


@contextmanager
def run_lock() -> Iterator[None]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(DATA_DIR / "agent.lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise AlreadyRunning("başka bir çalışma sürüyor") from None
        yield


def run(store: Store, s: Settings, secrets: Secrets, *, force: bool = False, dry: bool = False,
        until: str | None = None) -> int | None:
    """Çalışmayı yürütür; çalışma id'sini döner. Zamanı gelmediyse None döner.
    until verilirse o adımdan sonra durur (çalışma 'running' kalır, sonra devam edilir)."""
    with run_lock():
        if not online():
            log.warning("internet bağlantısı yok; çalışma bir sonraki tetiklemeye bırakıldı")
            return None
        unfinished = store.unfinished_run()
        if unfinished:
            run_id = unfinished["id"]
            first = STEP_NAMES.index(unfinished["step"]) if unfinished["step"] in STEP_NAMES else 0
            stats = json.loads(unfinished["stats"])
            store.update_run(run_id, status="running", dry=int(dry), error=None)
            log.info("yarım kalan çalışma #%d '%s' adımından devam ediyor", run_id, STEP_NAMES[first])
        else:
            # Haftada bir: bu ISO haftasında bitmiş bir çalışma varsa çık. (Gün saymak yerine
            # hafta: elle --force ile yapılan bir çalışma Pazartesi döngüsünü kaydırmaz.)
            last = store.last_done_run()
            if last and not force and last["week"] == iso_week():
                log.info("bu hafta (%s) zaten çalışıldı; sonraki çalışma gelecek hafta", iso_week())
                return None
            run_id, first, stats = store.start_run(iso_week(), dry), 0, {}
            log.info("çalışma #%d başladı (%s%s)", run_id, iso_week(), ", kuru" if dry else "")

        ctx = Ctx(store, s, secrets, run_id, dry, stats)
        try:
            for name, fn in STEPS[first:]:
                store.update_run(run_id, step=name)
                ctx.stats[name] = fn(ctx)
                store.update_run(run_id, stats=ctx.stats)
                if name == until:
                    nxt = STEP_NAMES.index(name) + 1
                    if nxt < len(STEP_NAMES):
                        store.update_run(run_id, step=STEP_NAMES[nxt])
                    return run_id
        except Exception as e:
            step = store.run(run_id)["step"]
            store.update_run(run_id, status="failed", stats=ctx.stats,
                             error=f"{type(e).__name__}: {e}"[:500])
            log.error("çalışma #%d '%s' adımında durdu: %s", run_id, step, e)
            if not dry:
                telegram.send(secrets.telegram_bot_token, secrets.telegram_chat_id, failure_message(step, e))
            raise
        store.update_run(run_id, status="done", finished_at=iso(now()), stats=ctx.stats)
        log.info("çalışma #%d bitti", run_id)
        return run_id


def failure_message(step: str, e: Exception) -> str:
    if isinstance(e, QuotaExceeded):
        why = "günlük ücretsiz model kotası doldu"
    elif isinstance(e, AllModelsFailed):
        why = f"'{e.role}' rolündeki modellerin hiçbiri yanıt vermedi"
    else:
        why = f"{type(e).__name__}: {str(e)[:200]}"
    return (f"Çalışma '{step}' adımında durdu: {why}.\n"
            "Bilgisayar bir sonraki açılışta ya da zamanlayıcı tekrar tetiklediğinde kaldığı yerden devam edecek.")


def _draft_block(store: Store, row, heading: str) -> list[str]:
    d = store.latest_draft(row["id"])
    detail = json.loads(row["score_detail"] or "{}")
    lines = [
        heading, "",
        f"- Kaynak: {row['url']} ({row['source']})",
        f"- Puan: {row['score']} — {detail.get('reason', '')}",
        f"- Yazım modeli: {d['model']}",
    ]
    verification = json.loads(row["verification"] or "{}")
    if verification:
        lines.append(f"- Doğrulama: {verification['summary']} → {verification['decision']}"
                     f" ({verification['model']})")
    if row["reject_reason"]:
        lines.append(f"- Elenme sebebi: {row['reject_reason']}")
    lines += ["", "```text", d["post"], "```", "", "<details><summary>İddialar</summary>", ""]
    for c in json.loads(d["claims"]):
        lines.append(f"- **{c['claim']}**  \n  > {c.get('evidence', '')}")
    return lines + ["", "</details>", ""]


def write_markdown(ctx: Ctx) -> Path:
    store, run_id = ctx.store, ctx.run_id
    r = store.run(run_id)
    passed = store.db.execute(
        "SELECT * FROM items WHERE run_id=? AND status=? ORDER BY score DESC",
        (run_id, Status.VERIFIED),
    ).fetchall()
    failed = store.db.execute(
        "SELECT * FROM items WHERE run_id=? AND status=? AND id IN (SELECT item_id FROM drafts)"
        " ORDER BY score DESC",
        (run_id, Status.REJECTED),
    ).fetchall()
    lines = [f"# Taslaklar — {r['week']} (çalışma #{run_id})", ""]
    if not passed:
        lines.append("Bu çalışmada kontrol ve doğrulamadan geçen taslak çıkmadı.")
    for n, row in enumerate(passed, 1):
        lines += _draft_block(store, row, f"## {n}. {row['title']}")
    if failed:
        lines += ["---", "", "# Elenen taslaklar", ""]
        for row in failed:
            lines += _draft_block(store, row, f"## ✗ {row['title']}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"{r['week']}-calisma{run_id}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
