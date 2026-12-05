"""Telegram onay botu: sahte Telegram + sahte tablo (ağ yok)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from agent import bot as botmod
from agent.config import Secrets, get_settings
from agent.core.models import Item
from agent.core.store import Store
from agent.integrations.sheets import FakeSheet

CHAT = "111"
FUTURE = (date.today() + timedelta(days=7)).isoformat()
LONG_POST = " ".join(["Görüntü işleme ile kalite kontrolü üretimde yaygınlaşıyor."] * 20)


class FakeTG:
    def __init__(self):
        self.sent, self.edits, self.answers, self.queue = [], [], [], []
        self.next_id = 100

    def send(self, token, chat_id, text, reply_markup=None, reply_to=None):
        self.next_id += 1
        self.sent.append({"id": self.next_id, "text": text, "markup": reply_markup, "reply_to": reply_to})
        return self.next_id

    def edit(self, token, chat_id, message_id, text, reply_markup=None):
        self.edits.append({"id": message_id, "text": text, "markup": reply_markup})
        return True

    def answer_callback(self, token, callback_id, text=""):
        self.answers.append(text)

    def get_updates(self, token, offset, timeout=50):
        out, self.queue = [u for u in self.queue if u["update_id"] >= offset], []
        return out


@pytest.fixture
def env(monkeypatch):
    tg = FakeTG()
    for name in ("send", "edit", "answer_callback", "get_updates"):
        monkeypatch.setattr(botmod.telegram, name, getattr(tg, name))
    sheet, store = FakeSheet(), Store(":memory:")
    for n, item_id in enumerate(["aaa", "bbb"], 1):
        sheet.append([[item_id, "2026-W42", n, FUTURE, f"Başlık {n}", f"https://x.com/{n}", "7.5 — iyi",
                       f"Metin {n}\n\nKaynak: https://x.com/{n}\n\n#YapayZeka", "3 iddia, 3 destekli", "taslak"]])
    # 'aaa' taslağının kaynak metni veritabanında (düzeltme uyarıları buna göre)
    store.add_items([Item(id="aaa", source="rss", url="https://x.com/1", title="Başlık 1",
                          published_at=datetime.now(UTC))])
    store.update_item("aaa", content="kaynak metni " * 50)
    b = botmod.Bot(Secrets(telegram_bot_token="t", telegram_chat_id=CHAT), get_settings(), store, lambda: sheet)
    return b, tg, sheet


def press(b, tg, data, message_id, chat=CHAT):
    b.handle({"update_id": 1, "callback_query": {"id": "cb", "data": data,
              "message": {"message_id": message_id, "chat": {"id": int(chat)}}}})


def row(sheet, item_id):
    return next(r for r in sheet.rows() if r["id"] == item_id)


def test_send_pending_sends_each_draft_with_buttons(env):
    b, tg, sheet = env
    assert b.send_pending() == 2
    assert [m["text"].splitlines()[0] for m in tg.sent] == ["📝 Taslak 1/2 · sıra 1 · son tarih " + FUTURE,
                                                            "📝 Taslak 2/2 · sıra 2 · son tarih " + FUTURE]
    buttons = [btn["callback_data"] for btn in tg.sent[0]["markup"]["inline_keyboard"][0]]
    assert buttons == ["ok:aaa", "red:aaa"]
    assert "Metin 1" in tg.sent[0]["text"]


def test_approve_then_undo(env):
    b, tg, sheet = env
    b.send_pending()
    mid = tg.sent[0]["id"]
    press(b, tg, "ok:aaa", mid)
    assert row(sheet, "aaa")["durum"] == "onay"
    assert tg.edits[-1]["text"].startswith("✅ ONAYLANDI")
    assert tg.edits[-1]["markup"]["inline_keyboard"][0][0]["callback_data"] == "undo:aaa"
    press(b, tg, "undo:aaa", mid)
    assert row(sheet, "aaa")["durum"] == "taslak"
    assert tg.edits[-1]["markup"]["inline_keyboard"][0][0]["callback_data"] == "ok:aaa"


def test_reject_asks_reason_then_records_it(env):
    b, tg, sheet = env
    b.send_pending()
    mid = tg.sent[1]["id"]
    press(b, tg, "red:bbb", mid)
    assert row(sheet, "bbb")["durum"] == "taslak"          # sebep seçilene kadar değişmez
    reasons = [btn["callback_data"] for line in tg.edits[-1]["markup"]["inline_keyboard"] for btn in line]
    assert "rs:bbb:cok_teknik" in reasons and "back:bbb" in reasons
    press(b, tg, "rs:bbb:cok_teknik", mid)
    assert (row(sheet, "bbb")["durum"], row(sheet, "bbb")["red_sebebi"]) == ("red", "cok_teknik")
    assert tg.edits[-1]["text"].startswith("❌ REDDEDİLDİ: Çok teknik")


def test_published_draft_is_locked(env):
    b, tg, sheet = env
    b.send_pending()
    sheet.set_cells([(row(sheet, "aaa")["_row"], "durum", "yayinlandi")])
    press(b, tg, "undo:aaa", tg.sent[0]["id"])
    assert row(sheet, "aaa")["durum"] == "yayinlandi"
    assert "değiştirilemez" in tg.answers[-1]


def test_other_chats_are_ignored(env):
    b, tg, sheet = env
    b.send_pending()
    press(b, tg, "ok:aaa", tg.sent[0]["id"], chat="999")
    assert row(sheet, "aaa")["durum"] == "taslak"
    b.handle({"update_id": 2, "message": {"message_id": 5, "chat": {"id": 999}, "text": "/taslaklar"}})
    assert len(tg.sent) == 2   # yetkisiz sohbete hiçbir şey gönderilmedi


def test_reply_replaces_post_text(env):
    b, tg, sheet = env
    b.send_pending()
    mid = tg.sent[0]["id"]
    b.handle({"update_id": 3, "message": {"message_id": 50, "chat": {"id": int(CHAT)},
              "text": LONG_POST + " %77 başarı", "reply_to_message": {"message_id": mid}}})
    new = row(sheet, "aaa")["post_metni"]
    assert new.startswith("Görüntü işleme") and "Kaynak: https://x.com/1" in new   # link geri eklendi
    assert "✏️ Metin tabloda güncellendi" in tg.sent[-1]["text"]
    assert "77" in tg.sent[-1]["text"]   # kaynakta olmayan sayı uyarısı
    assert tg.edits[-1]["id"] == mid and "Görüntü işleme" in tg.edits[-1]["text"]


def test_short_reply_does_not_overwrite(env):
    b, tg, sheet = env
    b.send_pending()
    b.handle({"update_id": 4, "message": {"message_id": 51, "chat": {"id": int(CHAT)}, "text": "tamam",
              "reply_to_message": {"message_id": tg.sent[0]["id"]}}})
    assert row(sheet, "aaa")["post_metni"].startswith("Metin 1")
    assert "TAMAMINI" in tg.sent[-1]["text"]


def test_poll_once_processes_and_advances_offset(env):
    b, tg, sheet = env
    b.send_pending()
    tg.queue = [{"update_id": 41, "callback_query": {"id": "c", "data": "ok:bbb",
                 "message": {"message_id": tg.sent[1]["id"], "chat": {"id": int(CHAT)}}}}]
    assert b.poll_once() == 1
    assert row(sheet, "bbb")["durum"] == "onay"
    assert b.store.get_meta("tg_offset") == "42"


# ---- /revize ----

def revize_env(env, monkeypatch, revision):
    from types import SimpleNamespace
    from agent.pipeline import revise as revmod
    b, tg, sheet = env
    calls = []

    def fake_revise(s, llm, item, title, post, note):
        calls.append({"title": title, "post": post, "note": note})
        return revision
    monkeypatch.setattr(revmod, "revise", fake_revise)
    b.llm_factory = lambda: SimpleNamespace(prime_quota=lambda: 40)
    b.send_pending()
    return b, tg, sheet, calls


def reply(b, mid, text, message_id=60):
    b.handle({"update_id": 7, "message": {"message_id": message_id, "chat": {"id": int(CHAT)}, "text": text,
              "reply_to_message": {"message_id": mid}}})


def test_revise_rewrites_with_note(env, monkeypatch):
    from agent.pipeline.revise import Revision
    rev = Revision("Yeni başlık", "Yeni metin\n\n#AI #Robotics #EdgeAI", "b/y:free", verification="3 iddia, 3 destekli")
    b, tg, sheet, calls = revize_env(env, monkeypatch, rev)
    sheet.set_cells([(row(sheet, "aaa")["_row"], "durum", "onay")])
    mid = tg.sent[0]["id"]
    reply(b, mid, "/revize kancayı soruyla aç\nve kısalt")
    assert calls == [{"title": "Başlık 1", "post": "Metin 1\n\n#YapayZeka", "note": "kancayı soruyla aç\nve kısalt"}]
    r = row(sheet, "aaa")
    assert r["post_metni"] == "Yeni metin\n\nKaynak: https://x.com/1\n\n#AI #Robotics #EdgeAI"
    assert (r["baslik"], r["durum"], r["dogrulama"]) == ("Yeni başlık", "taslak", "3 iddia, 3 destekli")
    assert tg.edits[-1]["id"] == mid and tg.edits[-1]["text"].startswith("🔁 ESKİ SÜRÜM")
    new_msg = next(m for m in tg.sent if "Yeni metin" in m["text"])
    assert new_msg["markup"]["inline_keyboard"][0][0]["callback_data"] == "ok:aaa"
    assert b.recall(new_msg["id"])["id"] == "aaa"            # yeni mesaja da yanıtla düzeltme yapılabilir
    assert "✏️ Revize edildi" in tg.sent[-1]["text"]
    assert [n["note"] for n in b.store.notes()] == ["kancayı soruyla aç\nve kısalt"]
    assert b.store.latest_draft("aaa")["baslik"] == "Yeni başlık"


def test_revise_with_remaining_problems_warns(env, monkeypatch):
    from agent.pipeline.revise import Revision
    rev = Revision("Başlık", "Metin", "b/y:free", verification="2 iddia, 1 destekli, 1 sorunlu",
                   problems=['Kaynakta yok: "x"'])
    b, tg, sheet, _ = revize_env(env, monkeypatch, rev)
    reply(b, tg.sent[0]["id"], "/revize daha kısa")
    assert row(sheet, "aaa")["dogrulama"].startswith("⚠️")
    assert "Kalan sorunlar" in tg.sent[-1]["text"] and "Kaynakta yok" in tg.sent[-1]["text"]


def test_revise_guards(env, monkeypatch):
    from types import SimpleNamespace
    from agent.pipeline.revise import Revision
    b, tg, sheet, calls = revize_env(env, monkeypatch, Revision("t", "p", "m"))
    mid = tg.sent[0]["id"]
    reply(b, mid, "/revize")                                   # not yok
    assert "Ne değişsin" in tg.sent[-1]["text"]
    b.handle({"update_id": 8, "message": {"message_id": 61, "chat": {"id": int(CHAT)}, "text": "/revize kısalt"}})
    assert "YANIT" in tg.sent[-1]["text"]                      # yanıt değil
    reply(b, tg.sent[1]["id"], "/revize kısalt")               # 'bbb'nin kaynak metni yok
    assert "kaynak metni yok" in tg.sent[-1]["text"]
    b.llm_factory = lambda: SimpleNamespace(prime_quota=lambda: 2)
    reply(b, mid, "/revize kısalt")
    assert "kota" in tg.sent[-1]["text"]
    assert calls == []
