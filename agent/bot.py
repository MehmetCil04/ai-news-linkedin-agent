"""Telegram onay botu.

Her taslak düğmeli bir mesaj olarak gelir: ✅ Onayla / ❌ Reddet (→ sebep seçimi) / ↩️ Geri al.
Taslak mesajına yanıt olarak yazılan metin, tablodaki post_metni'nin yerine geçer.
Yanıt "/revize <not>" ise model taslağı bu notla yeniden yazar (kontrol + doğrulama), yeni sürüm gelir.
Kararlar doğrudan Google Sheets'e yazılır; tablo ana kayıttır (Make oradan okur).

Bot uzun sorgulama (getUpdates) ile çalışır: dışarıya açık adres gerekmez. Telegram bekleyen
güncellemeleri 24 saat saklar; bilgisayar o süre içinde açılırsa basılan düğmeler işlenir.
Yalnızca TELEGRAM_CHAT_ID'den gelen istekler kabul edilir.
"""

from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

from agent.config import Secrets, Settings
from agent.core.store import Store
from agent.integrations import telegram
from agent.integrations.sheets import RED_REASONS, Sheet
from agent.pipeline.checks import check_post
from agent.pipeline.spelling import suspicious_words
from agent.pipeline.write import add_link, strip_link

log = logging.getLogger(__name__)

REASON_LABELS = {"ilgisiz": "İlgisiz", "cok_teknik": "Çok teknik", "zaten_paylasildi": "Zaten paylaşıldı",
                 "zayif_kaynak": "Zayıf kaynak", "kotu_turkce": "Kötü Türkçe"}
LOCKED = {"yayinlandi", "suresi_doldu"}
MIN_EDIT_CHARS = 100   # bundan kısa yanıtlar metin düzeltmesi sayılmaz ("tamam" gibi)

HELP = ("Taslaklar her Pazartesi düğmeli mesajlar olarak gelir.\n"
        "✅ Onayla / ❌ Reddet düğmeleriyle karar ver; ↩️ Geri al ile değiştir.\n"
        "Taslak mesajına YANIT olarak:\n"
        "• /revize <not> — model notuna göre yeniden yazar (ör. /revize kancayı soruyla aç, ikinci paragrafı kısalt)\n"
        "• düzeltilmiş metnin tamamı — metin olduğu gibi tabloya yazılır\n\n"
        "/taslaklar — bekleyen taslakları yeniden gönder")


# ---- mesaj biçimi ----

def status_line(row: dict) -> str:
    durum = row.get("durum", "")
    if durum == "onay":
        return "✅ ONAYLANDI"
    if durum == "red":
        reason = row.get("red_sebebi", "")
        return "❌ REDDEDİLDİ" + (f": {REASON_LABELS.get(reason, reason)}" if reason else "")
    if durum == "yayinlandi":
        return "📢 YAYINLANDI"
    if durum == "suresi_doldu":
        return "⌛ SÜRESİ DOLDU"
    return ""


def draft_text(row: dict, n: int | None = None, total: int | None = None) -> str:
    head = status_line(row)
    counter = f"📝 Taslak {n}/{total}" if n and total else "📝 Taslak"
    lines = ([head, ""] if head else []) + [
        f"{counter} · sıra {row.get('sira', '?')} · son tarih {row.get('son_tarih', '?')}",
        row.get("baslik", ""),
    ] + ([f"Kaynak: {row['kaynak_basligi']}"] if row.get("kaynak_basligi")
         and row["kaynak_basligi"] != row.get("baslik") else []) + [
        f"Puan: {row.get('puan', '')}",
        f"Doğrulama: {row.get('dogrulama', '')}",
        "",
        row.get("post_metni", ""),
    ]
    return "\n".join(lines)


def keyboard(row: dict, choosing_reason: bool = False) -> dict:
    item_id, durum = row["id"], row.get("durum", "")
    if durum in LOCKED:
        return {"inline_keyboard": []}
    if choosing_reason:
        reasons = [{"text": REASON_LABELS[r], "callback_data": f"rs:{item_id}:{r}"} for r in RED_REASONS]
        rows = [reasons[i:i + 2] for i in range(0, len(reasons), 2)]
        return {"inline_keyboard": rows + [[{"text": "↩️ Vazgeç", "callback_data": f"back:{item_id}"}]]}
    if durum in ("onay", "red"):
        return {"inline_keyboard": [[{"text": "↩️ Geri al", "callback_data": f"undo:{item_id}"}]]}
    return {"inline_keyboard": [[{"text": "✅ Onayla", "callback_data": f"ok:{item_id}"},
                                 {"text": "❌ Reddet", "callback_data": f"red:{item_id}"}]]}


# ---- bot ----

@dataclass
class Bot:
    secrets: Secrets
    settings: Settings
    store: Store
    sheet_factory: Callable[[], Sheet]
    llm_factory: Callable[[], Any] | None = None   # /revize için (yoksa revize kapalı)
    _sheet: Sheet | None = None

    @property
    def token(self) -> str:
        return self.secrets.telegram_bot_token

    @property
    def chat_id(self) -> str:
        return str(self.secrets.telegram_chat_id)

    @property
    def sheet(self) -> Sheet:
        if self._sheet is None:
            self._sheet = self.sheet_factory()
        return self._sheet

    def today(self) -> date:
        return datetime.now(ZoneInfo(self.settings.schedule.timezone)).date()

    def find(self, item_id: str) -> dict | None:
        return next((r for r in self.sheet.rows() if r.get("id") == item_id), None)

    # mesaj id ↔ taslak eşlemesi (yanıtla düzeltme ve yeniden çizim için)
    def remember(self, message_id: int, item_id: str, n: int | None, total: int | None) -> None:
        self.store.set_meta(f"tg_msg:{message_id}", json.dumps({"id": item_id, "n": n, "total": total}))

    def recall(self, message_id: int) -> dict | None:
        raw = self.store.get_meta(f"tg_msg:{message_id}")
        return json.loads(raw) if raw else None

    def send_draft(self, row: dict, n: int | None = None, total: int | None = None) -> int | None:
        message_id = telegram.send(self.token, self.chat_id, draft_text(row, n, total), keyboard(row))
        if message_id:
            self.remember(message_id, row["id"], n, total)
        return message_id

    def send_pending(self, week: str | None = None) -> int:
        """Süresi geçmemiş, yayınlanmamış taslakları gönderir (week verilirse yalnızca o hafta)."""
        today = self.today().isoformat()
        rows = [r for r in self.sheet.rows()
                if r.get("id") and r.get("durum") not in LOCKED and r.get("son_tarih", "") >= today
                and (week is None or r.get("hafta") == week)]
        rows.sort(key=lambda r: (r.get("hafta", ""), int(r["sira"]) if r.get("sira", "").isdigit() else 999))
        for n, row in enumerate(rows, 1):
            self.send_draft(row, n, len(rows))
        return len(rows)

    # ---- güncellemeler ----
    def handle(self, update: dict) -> None:
        if "callback_query" in update:
            self.on_callback(update["callback_query"])
        elif "message" in update:
            self.on_message(update["message"])

    def authorized(self, chat: dict) -> bool:
        ok = str(chat.get("id")) == self.chat_id
        if not ok:
            log.warning("yetkisiz sohbetten istek yok sayıldı: %s", chat.get("id"))
        return ok

    def on_callback(self, cq: dict) -> None:
        msg = cq.get("message") or {}
        if not self.authorized(msg.get("chat", {})):
            telegram.answer_callback(self.token, cq["id"], "Yetkiniz yok.")
            return
        action, _, rest = cq.get("data", "").partition(":")
        item_id, _, reason = rest.partition(":")
        row = self.find(item_id)
        if row is None:
            telegram.answer_callback(self.token, cq["id"], "Taslak tabloda bulunamadı.")
            return
        meta = self.recall(msg["message_id"]) or {}
        n, total = meta.get("n"), meta.get("total")

        if row.get("durum") in LOCKED:
            telegram.answer_callback(self.token, cq["id"], f"Bu taslak değiştirilemez: {status_line(row)}")
            telegram.edit(self.token, self.chat_id, msg["message_id"], draft_text(row, n, total), keyboard(row))
            return

        updates, note, choosing = [], "", False
        if action == "ok":
            updates = [("durum", "onay"), ("red_sebebi", "")]
            note = "Onaylandı ✅"
        elif action == "red":
            choosing, note = True, "Sebep seç"
        elif action == "rs" and reason in RED_REASONS:
            updates = [("durum", "red"), ("red_sebebi", reason)]
            note = f"Reddedildi: {REASON_LABELS[reason]}"
        elif action == "undo":
            updates = [("durum", "taslak"), ("red_sebebi", "")]
            note = "Geri alındı"
        elif action == "back":
            note = ""
        else:
            telegram.answer_callback(self.token, cq["id"], "Bilinmeyen işlem.")
            return

        if updates:
            self.sheet.set_cells([(row["_row"], col, val) for col, val in updates])
            row.update(dict(updates))
            log.info("Telegram kararı: %s → %s", item_id, dict(updates))
        telegram.answer_callback(self.token, cq["id"], note)
        telegram.edit(self.token, self.chat_id, msg["message_id"], draft_text(row, n, total),
                      keyboard(row, choosing_reason=choosing))

    def on_message(self, msg: dict) -> None:
        if not self.authorized(msg.get("chat", {})):
            return
        text = (msg.get("text") or "").strip()
        replied = msg.get("reply_to_message")
        revize = re.match(r"/revize(?:@\S+)?(?:\s+(.*))?$", text, re.S)
        if revize:
            note = (revize.group(1) or "").strip()
            if replied:
                self.on_revise(msg, replied, note)
            else:
                telegram.send(self.token, self.chat_id, "/revize'yi taslak mesajına YANIT olarak yaz: "
                              "mesaja basılı tut → Yanıtla → /revize <not>", reply_to=msg["message_id"])
        elif replied:
            self.on_edit_reply(msg, replied, text)
        elif text.startswith("/taslaklar"):
            if not self.send_pending():
                telegram.send(self.token, self.chat_id, "Bekleyen taslak yok.")
        else:
            telegram.send(self.token, self.chat_id, HELP)

    def on_edit_reply(self, msg: dict, replied: dict, text: str) -> None:
        meta = self.recall(replied.get("message_id"))
        if meta is None:
            telegram.send(self.token, self.chat_id, "Bu mesaj bir taslak değil; düzeltmeyi taslak mesajına yanıt olarak gönder.",
                          reply_to=msg["message_id"])
            return
        row = self.find(meta["id"])
        if row is None or row.get("durum") in LOCKED:
            telegram.send(self.token, self.chat_id, "Bu taslak artık değiştirilemez.", reply_to=msg["message_id"])
            return
        if len(text) < MIN_EDIT_CHARS:
            telegram.send(self.token, self.chat_id,
                          "Metni değiştirmek için düzeltilmiş metnin TAMAMINI yanıt olarak gönder "
                          f"(en az {MIN_EDIT_CHARS} karakter).", reply_to=msg["message_id"])
            return
        if (self.settings.writing.link_placement == "metin" and "Kaynak: " not in text
                and row.get("kaynak_linki")):
            text = add_link(text, row["kaynak_linki"])
        self.sheet.set_cells([(row["_row"], "post_metni", text)])
        row["post_metni"] = text
        log.info("Telegram'dan metin düzeltildi: %s", row["id"])

        item = self.store.item(row["id"])
        source = item["content"] if item and item["content"] else ""
        warnings = check_post(strip_link(text), source, self.settings.writing) if source else []
        typos = suspicious_words(text, source)
        if typos:
            warnings.append(f"Yazım şüphesi: {', '.join(typos)}")
        telegram.edit(self.token, self.chat_id, replied["message_id"],
                      draft_text(row, meta.get("n"), meta.get("total")), keyboard(row))
        reply = "✏️ Metin tabloda güncellendi."
        if warnings:
            reply += "\nKontrol uyarıları (kaydedildi, istersen tekrar düzelt):\n- " + "\n- ".join(warnings)
        telegram.send(self.token, self.chat_id, reply, reply_to=msg["message_id"])

    def on_revise(self, msg: dict, replied: dict, note: str) -> None:
        from agent.llm.client import LLMError
        from agent.pipeline.revise import MIN_REQUESTS, revise
        from agent.pipeline.write import attach_link

        reply_to = msg["message_id"]
        meta = self.recall(replied.get("message_id"))
        row = self.find(meta["id"]) if meta else None
        if row is None or row.get("durum") in LOCKED:
            telegram.send(self.token, self.chat_id, "Bu mesaj revize edilebilecek bir taslak değil.", reply_to=reply_to)
            return
        if not note:
            telegram.send(self.token, self.chat_id, "Ne değişsin? Örnek: /revize kancayı soruyla aç, "
                          "maddeleri kısalt", reply_to=reply_to)
            return
        item = self.store.item(row["id"])
        if self.llm_factory is None or item is None or not item["content"]:
            telegram.send(self.token, self.chat_id, "Revize yapılamıyor: model ya da kaynak metni yok.",
                          reply_to=reply_to)
            return
        llm = self.llm_factory()
        left = llm.prime_quota()
        if left is not None and left < MIN_REQUESTS:
            telegram.send(self.token, self.chat_id, f"Bugünkü ücretsiz model kotası bitmek üzere (kalan {left}). "
                          "Yarın tekrar dene ya da metni elle düzeltip yanıt olarak gönder.", reply_to=reply_to)
            return

        telegram.send(self.token, self.chat_id, "⏳ Revize ediliyor (1–5 dk)…", reply_to=reply_to)
        self.store.add_note(row["id"], note)
        current = strip_link(row.get("post_metni", ""))
        try:
            rev = revise(self.settings, llm, item, row.get("baslik", ""), current, note)
        except LLMError as e:
            log.warning("revize başarısız: %s", e)
            telegram.send(self.token, self.chat_id, f"Revize yapılamadı: {e}", reply_to=reply_to)
            return

        post = attach_link(self.settings, rev.post, row.get("kaynak_linki") or item["url"])
        typos = suspicious_words(rev.post, item["content"])
        dogrulama = rev.verification or "doğrulanmadı (kontrol hatası)"
        if not rev.clean:
            dogrulama = "⚠️ " + dogrulama
        if typos:
            dogrulama += f" · yazım şüphesi: {', '.join(typos)}"
        updates = [("post_metni", post), ("baslik", rev.title), ("dogrulama", dogrulama),
                   ("durum", "taslak"), ("red_sebebi", "")]
        self.sheet.set_cells([(row["_row"], c, v) for c, v in updates])
        self.store.add_draft(row["id"], item["run_id"] or 0, post, rev.claims, rev.model, title=rev.title)
        log.info("Telegram'dan revize: %s (%s)", row["id"], rev.model)

        old = dict(row)
        row.update(dict(updates))
        n, total = meta.get("n"), meta.get("total")
        telegram.edit(self.token, self.chat_id, replied["message_id"],
                      "🔁 ESKİ SÜRÜM — revize edildi, yenisi aşağıda\n\n" + draft_text(old, n, total))
        self.send_draft(row, n, total)
        report = f"✏️ Revize edildi ({rev.model}). Doğrulama: {dogrulama}"
        problems = rev.errors + rev.problems
        if problems:
            report += "\nKalan sorunlar (karar senin; tekrar /revize ya da elle düzelt):\n- " + "\n- ".join(problems)
        telegram.send(self.token, self.chat_id, report)

    # ---- döngü ----
    def poll_once(self, timeout: int = 50) -> int:
        offset = int(self.store.get_meta("tg_offset") or 0)
        updates = telegram.get_updates(self.token, offset, timeout=timeout)
        for u in updates:
            try:
                self.handle(u)
            except Exception:
                log.exception("Telegram güncellemesi işlenemedi")
                self._sheet = None   # bağlantı sorunu olabilir; bir sonrakinde yeniden aç
            self.store.set_meta("tg_offset", str(u["update_id"] + 1))
        return len(updates)

    def run_forever(self) -> None:
        log.info("Telegram botu başladı")
        while True:
            try:
                self.poll_once()
            except telegram.TelegramError as e:
                log.warning("Telegram'a ulaşılamadı (%s); 30 sn sonra tekrar", e)
                time.sleep(30)
