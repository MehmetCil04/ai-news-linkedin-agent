"""Model istemcisi: rol → sıralı modeller, yeniden deneme, yedek model,
JSON doğrulama, günlük kota ve çağrı kaydı.

İki arka uç var: "claude/" ile başlayan modeller kullanıcının kendi Claude Code
girişiyle (`claude -p`, Pro/Max aboneliği) çalışır; diğerleri OpenRouter'a gider."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import httpx
import openai
from pydantic import TypeAdapter, ValidationError
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential,
)

from agent.config import LLMCfg
from agent.core.store import Store, utc_day_start
from agent.llm.jsonparse import JSONExtractError, extract_json

log = logging.getLogger(__name__)
T = TypeVar("T")


class LLMError(RuntimeError):
    pass


class AllModelsFailed(LLMError):
    def __init__(self, role: str, errors: dict[str, str]):
        self.role, self.errors = role, errors
        detail = "; ".join(f"{m}: {e}" for m, e in errors.items())
        super().__init__(f"'{role}' rolündeki modellerin hiçbiri yanıt vermedi ({detail})")


class QuotaExceeded(LLMError):
    pass


class EmptyResponse(LLMError):
    """Model boş yanıt döndü (ücretsiz modellerde sık, genelde geçici)."""


class CallTooLong(LLMError):
    """Toplam süre sınırı aşıldı; aynı model tekrar denenmez, sıradakine geçilir."""


class ClaudeLimit(LLMError):
    """Claude aboneliğinin kullanım sınırı doldu; bu çalışmada Claude bir daha denenmez."""


CLAUDE_PREFIX = "claude/"   # ör. claude/sonnet → `claude -p --model sonnet`
CLAUDE_SYSTEM = ("Bir içerik hattında metin üreten modelsin. Araç kullanma, soru sorma, açıklama "
                 "ekleme; yalnızca istenen çıktıyı döndür (JSON istendiyse yalnızca JSON).")


def is_claude(model: str) -> bool:
    return model.startswith(CLAUDE_PREFIX)


DEADLINE_HEADER = "x-agent-deadline"


class _DeadlineStream(httpx.SyncByteStream):
    def __init__(self, inner: httpx.SyncByteStream, deadline: float):
        self.inner, self.deadline = inner, deadline

    def __iter__(self):
        for chunk in self.inner:
            if time.monotonic() > self.deadline:
                raise httpx.ReadTimeout("toplam süre sınırı aşıldı")
            yield chunk

    def close(self) -> None:
        self.inner.close()


class _DeadlineTransport(httpx.BaseTransport):
    """httpx'in timeout'u 'şu kadar süre hiç veri gelmezse' demektir. OpenRouter uzun
    isteklerde bağlantıyı canlı tutmak için ara ara boşluk gönderdiğinden bu sayaç hiç
    dolmaz; toplam süre sınırını burada uygularız. Çağrı kendi sınırını DEADLINE_HEADER
    ile verebilir (başlık OpenRouter'a gönderilmez)."""

    def __init__(self, seconds: float, inner: httpx.BaseTransport | None = None):
        self.inner, self.seconds = inner or httpx.HTTPTransport(), seconds

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        seconds = float(request.headers.pop(DEADLINE_HEADER, self.seconds))
        deadline = time.monotonic() + seconds
        resp = self.inner.handle_request(request)
        resp.stream = _DeadlineStream(resp.stream, deadline)
        return resp

    def close(self) -> None:
        self.inner.close()


@dataclass
class Result:
    data: Any
    text: str
    model: str


def _transient(exc: BaseException) -> bool:
    if isinstance(exc, (EmptyResponse, openai.RateLimitError, openai.APITimeoutError,
                        openai.APIConnectionError)):
        return True
    return isinstance(exc, openai.APIStatusError) and exc.status_code >= 500


class LLM:
    def __init__(self, cfg: LLMCfg, api_key: str, store: Store, run_id: int | None = None):
        if not api_key and uses_openrouter(cfg):
            raise LLMError("OPENROUTER_API_KEY tanımlı değil (.env)")
        self.cfg, self.store, self.run_id = cfg, store, run_id
        self.api_key = api_key
        self.client = openai.OpenAI(
            base_url=cfg.base_url, api_key=api_key or "-", timeout=cfg.timeout, max_retries=0,
            default_headers={"X-Title": "linkedin-agent"},
            http_client=httpx.Client(transport=_DeadlineTransport(cfg.max_call_seconds),
                                     timeout=cfg.timeout, follow_redirects=True),
        )
        self.unhealthy: set[str] = set()
        self._free_left: int | None = None   # OpenRouter'ın bildirdiği kalan ücretsiz istek
        self._free_checked = False

    # ---- kota ----
    def key_info(self) -> dict | None:
        """OpenRouter anahtar bilgisi (kalan ücretsiz istek, bitiş tarihi...); okunamazsa None."""
        if not self.api_key:
            return None
        try:
            resp = httpx.get(f"{self.cfg.base_url}/key", timeout=20,
                             headers={"Authorization": f"Bearer {self.api_key}"})
            resp.raise_for_status()
            return resp.json()["data"]
        except Exception as e:
            log.warning("OpenRouter anahtar bilgisi okunamadı: %s", _short(e))
            return None

    def prime_quota(self) -> int | None:
        """Kalan ücretsiz isteği şimdi okur (paralel çağrılardan önce)."""
        self._free_checked = False
        try:
            self._check_quota("x:free")
        except QuotaExceeded:
            pass
        return self._free_left

    def _check_quota(self, model: str) -> None:
        """Yalnızca ücretsiz modeller kotaya sayılır. Kalan sayı OpenRouter'dan bir kez
        okunur, sonra yerelde azaltılır; okunamazsa yerel sayaç (settings) kullanılır."""
        if not model.endswith(":free"):
            return
        if not self._free_checked:
            self._free_checked = True
            info = self.key_info() or {}
            remaining = (info.get("free_model_daily_requests") or {}).get("remaining")
            self._free_left = int(remaining) if remaining is not None else None
        if self._free_left is not None:
            if self._free_left <= 0:
                raise QuotaExceeded("OpenRouter günlük ücretsiz istek sınırı doldu")
            return
        used = self.store.llm_calls_since(utc_day_start(), ok_only=True, free_only=True)
        if used >= self.cfg.daily_request_limit:
            raise QuotaExceeded(f"günlük istek sınırı doldu ({used}/{self.cfg.daily_request_limit})")

    # ---- düşük seviye ----
    def _call(self, role: str, model: str, messages: list[dict], *, attempts: int | None = None,
              **kw) -> str:
        limit = self.cfg.max_call_seconds_by_role.get(role, self.cfg.max_call_seconds)
        if is_claude(model):
            return self._call_claude(role, model, messages, limit)

        @retry(
            retry=retry_if_exception(_transient),
            stop=stop_after_attempt(attempts or self.cfg.retries),
            wait=wait_exponential(multiplier=2, min=2, max=30),
            reraise=True,
        )
        def attempt() -> Any:
            self._check_quota(model)
            t0 = time.monotonic()
            try:
                resp = self.client.chat.completions.create(
                    model=model, messages=messages, extra_headers={DEADLINE_HEADER: str(limit)}, **kw)
            except Exception as e:
                latency = time.monotonic() - t0
                if isinstance(e, openai.APITimeoutError) and latency >= limit:
                    e = CallTooLong(f"{limit} sn içinde yanıt gelmedi")
                self.store.log_llm_call(run_id=self.run_id, role=role, model=model, ok=False,
                                        latency=latency, error=_short(e))
                raise e
            usage = resp.usage
            self.store.log_llm_call(
                run_id=self.run_id, role=role, model=model, ok=True, latency=time.monotonic() - t0,
                prompt_tokens=usage.prompt_tokens if usage else None,
                completion_tokens=usage.completion_tokens if usage else None,
            )
            if self._free_left is not None and model.endswith(":free"):
                self._free_left -= 1
            text = (resp.choices[0].message.content or "") if resp.choices else ""
            if not text.strip():
                raise EmptyResponse("boş yanıt")
            return text

        return attempt()

    def _call_claude(self, role: str, model: str, messages: list[dict], limit: float) -> str:
        """Tek deneme: Claude Code API hatalarını kendisi yeniden dener. Sıcaklık ayarı yok."""
        cmd = [claude_executable(self.cfg.claude_command), "-p", "--output-format", "json",
               "--model", model.removeprefix(CLAUDE_PREFIX), "--system-prompt", CLAUDE_SYSTEM,
               # araçsız, oturum/ayar/MCP/CLAUDE.md yüklemeden: yalnızca metin üretimi
               "--tools", "", "--no-session-persistence", "--setting-sources", "",
               "--strict-mcp-config", "--disable-slash-commands"]
        t0 = time.monotonic()
        try:
            proc = subprocess.run(cmd, input=_flatten(messages), capture_output=True, text=True, check=False,
                                  encoding="utf-8", timeout=limit, cwd=tempfile.gettempdir())
            out = _parse_claude(proc)
        except Exception as e:
            if isinstance(e, subprocess.TimeoutExpired):
                e = CallTooLong(f"{limit:.0f} sn içinde yanıt gelmedi")
            if isinstance(e, ClaudeLimit):
                self.unhealthy.add(model)
            self.store.log_llm_call(run_id=self.run_id, role=role, model=model, ok=False,
                                    latency=time.monotonic() - t0, error=_short(e))
            raise e
        usage = out.get("usage") or {}
        prompt_tokens = sum(usage.get(k) or 0 for k in (
            "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        self.store.log_llm_call(run_id=self.run_id, role=role, model=model, ok=True,
                                latency=time.monotonic() - t0, prompt_tokens=prompt_tokens or None,
                                completion_tokens=usage.get("output_tokens"))
        text = out.get("result") or ""
        if not text.strip():
            raise EmptyResponse("boş yanıt")
        return text

    # ---- ana arayüz ----
    def complete(self, role: str, messages: list[dict], *, schema: type[T] | Any = None,
                 temperature: float = 0.3, exclude: set[str] | None = None,
                 only: str | None = None) -> Result:
        """Rolün modellerini sırayla dener (only verilirse yalnızca o modeli). schema
        verilirse yanıt JSON olarak ayıklanıp doğrulanır; bozuksa aynı modelden bir
        kez düzeltme istenir."""
        candidates = [only] if only else self.models(role)
        models = [m for m in candidates if m not in self.unhealthy and m not in (exclude or set())]
        if not models:
            raise AllModelsFailed(role, {"-": "kullanılabilir model yok"})
        adapter = TypeAdapter(schema) if schema is not None else None
        errors: dict[str, str] = {}
        for model in models:
            try:
                text = self._call(role, model, messages, temperature=temperature)
                if adapter is None:
                    return Result(text, text, model)
                try:
                    return Result(_validate(adapter, text), text, model)
                except (JSONExtractError, ValidationError) as e:
                    log.warning("%s: bozuk JSON, düzeltme isteniyor (%s)", model, _short(e))
                    repair = messages + [
                        {"role": "assistant", "content": text},
                        {"role": "user", "content": (
                            "Yanıtın geçerli JSON değil ya da şemaya uymuyor. Hata: "
                            f"{_short(e, 400)}\nYalnızca düzeltilmiş JSON'u döndür, başka hiçbir şey yazma."
                        )},
                    ]
                    text = self._call(role, model, repair, temperature=0)
                    return Result(_validate(adapter, text), text, model)
            except QuotaExceeded:
                raise
            except Exception as e:  # sıradaki modele geç
                errors[model] = _short(e)
                log.warning("%s (%s) başarısız: %s", model, role, errors[model])
        raise AllModelsFailed(role, errors)

    def models(self, role: str) -> list[str]:
        try:
            return self.cfg.roles[role]
        except KeyError:
            raise LLMError(f"settings.yaml'da '{role}' rolü yok") from None

    def health_check(self, roles: list[str] | None = None, first_ok: bool = False) -> list[dict]:
        """Modellere kısa bir istek atar; yanıt vermeyenleri bu çalışmada devre dışı bırakır.
        first_ok: her rolde ilk yanıt veren modelde durur. Yedekler denenmez; gerekirse
        çağrı anında denenir (yavaş ücretsiz modeller kontrolü dakikalarca uzatıyordu)."""
        report, seen = [], {}
        for role in roles or list(self.cfg.roles):
            for model in self.models(role):
                if model not in seen:
                    t0 = time.monotonic()
                    try:
                        # Tek deneme: 429 alan model bu çalışmada atlanır, kota boşa gitmez.
                        self._call("health", model, [{"role": "user", "content": "Sadece OK yaz."}],
                                   attempts=1, temperature=0)
                        seen[model] = (True, time.monotonic() - t0, "")
                    except QuotaExceeded:
                        raise
                    except Exception as e:
                        seen[model] = (False, time.monotonic() - t0, _short(e))
                        self.unhealthy.add(model)
                ok, latency, err = seen[model]
                report.append({"role": role, "model": model, "ok": ok, "latency": latency, "error": err})
                if ok and first_ok:
                    break
        return report


def uses_openrouter(cfg: LLMCfg) -> bool:
    return any(not is_claude(m) for models in cfg.roles.values() for m in models)


def claude_executable(command: str = "claude") -> str:
    """PATH'te yoksa yerel kurulumun ve VS Code eklentisinin bilinen yerlerine bakar."""
    found = shutil.which(command)
    if found:
        return found
    home = Path.home()
    bundled = sorted(home.glob(".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude*"),
                     key=lambda p: p.stat().st_mtime, reverse=True)
    for p in [home / ".local/bin/claude", home / ".claude/local/claude", *bundled]:
        if p.is_file():
            return str(p)
    raise LLMError(f"Claude Code bulunamadı ('{command}'). Kur ve bir kez `claude` yazıp giriş yap; "
                   "ya da settings.yaml'da llm.claude_command'a tam yolunu yaz")


def _flatten(messages: list[dict]) -> str:
    """`claude -p` tek bir istem alır; çok mesajlı konuşmayı (düzeltme turları) metne döker."""
    if len(messages) == 1:
        return messages[0]["content"]
    names = {"user": "kullanici", "assistant": "asistan", "system": "sistem"}
    turns = "\n\n".join(f"<{names[m['role']]}>\n{m['content']}\n</{names[m['role']]}>" for m in messages)
    return ("Aşağıda önceki konuşma var. Konuşmayı sürdür: son <kullanici> mesajına yanıt ver, "
            "etiket yazma.\n\n" + turns)


def _parse_claude(proc: subprocess.CompletedProcess) -> dict:
    try:
        out = json.loads(proc.stdout)
    except ValueError:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise LLMError(f"claude çıkış kodu {proc.returncode}: {detail or 'çıktı yok'}") from None
    if out.get("is_error"):
        msg = str(out.get("result") or out.get("subtype") or "bilinmeyen hata")
        if "limit" in msg.lower():
            raise ClaudeLimit(msg)
        if "login" in msg.lower() or "log in" in msg.lower():
            raise LLMError(f"Claude Code'a giriş yapılmamış; terminalde `claude` yazıp giriş yap ({msg})")
        raise LLMError(msg)
    return out


def _validate(adapter: TypeAdapter, text: str) -> Any:
    data = extract_json(text)
    return adapter.validate_python(data)


def _short(e: BaseException | str, n: int = 160) -> str:
    s = " ".join(str(e).split())
    if isinstance(e, BaseException) and not isinstance(e, str):
        s = f"{type(e).__name__}: {s}"
    return s[:n]

