"""Telegram Bot API: mesaj gönderme, düğmeli mesajlar, mesaj güncelleme, güncellemeleri okuma.

Gönderim hatası çalışmayı durdurmaz; günlüğe yazılır. Hata metinlerine URL yazılmaz
(URL'de bot token'ı var).
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{method}"
MAX_TEXT = 4000


class TelegramError(RuntimeError):
    pass


def call(token: str, method: str, payload: dict | None = None, timeout: float = 20) -> Any:
    """Bot API çağrısı; başarısızsa TelegramError (token içermeyen açıklamayla)."""
    try:
        resp = httpx.post(API.format(token=token, method=method), json=payload or {}, timeout=timeout)
        data = resp.json()
    except (httpx.HTTPError, ValueError) as e:
        raise TelegramError(f"{method}: {type(e).__name__}") from None
    if not data.get("ok"):
        raise TelegramError(f"{method}: {data.get('error_code')} {data.get('description')}")
    return data["result"]


def send(token: str, chat_id: str, text: str, reply_markup: dict | None = None,
         reply_to: int | None = None) -> int | None:
    """Mesaj gönderir; mesaj id'sini, gönderemezse None döner."""
    if not token or not chat_id:
        log.info("Telegram ayarlı değil; mesaj gönderilmedi: %s", text.splitlines()[0])
        return None
    payload: dict = {"chat_id": chat_id, "text": text[:MAX_TEXT], "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    if reply_to:
        payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    try:
        return call(token, "sendMessage", payload)["message_id"]
    except TelegramError as e:
        log.warning("Telegram mesajı gönderilemedi (%s)", e)
        return None


def edit(token: str, chat_id: str, message_id: int, text: str, reply_markup: dict | None = None) -> bool:
    payload: dict = {"chat_id": chat_id, "message_id": message_id, "text": text[:MAX_TEXT],
                     "disable_web_page_preview": True,
                     "reply_markup": reply_markup or {"inline_keyboard": []}}
    try:
        call(token, "editMessageText", payload)
        return True
    except TelegramError as e:
        if "message is not modified" in str(e):
            return True
        log.warning("Telegram mesajı güncellenemedi (%s)", e)
        return False


def answer_callback(token: str, callback_id: str, text: str = "") -> None:
    try:
        call(token, "answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})
    except TelegramError as e:
        log.info("callback yanıtlanamadı (%s)", e)


def get_updates(token: str, offset: int, timeout: int = 50) -> list[dict]:
    return call(token, "getUpdates", {"offset": offset, "timeout": timeout,
                                      "allowed_updates": ["message", "callback_query"]},
                timeout=timeout + 20)
