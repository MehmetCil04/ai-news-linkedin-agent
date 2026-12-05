"""settings.yaml + .env yükleme."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal
from pathlib import Path

import yaml
from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "settings.yaml"
GLOSSARY_PATH = ROOT / "config" / "glossary.yaml"
PROMPTS_DIR = ROOT / "prompts"
# Durum (SQLite) klasörü. GitHub Actions'ta AGENT_DATA_DIR ile değiştirilir; durum çalışmalar
# arasında şifreli olarak agent-state dalında saklanır (deploy/actions-state.sh).
DATA_DIR = Path(os.environ.get("AGENT_DATA_DIR") or ROOT / "data")
LOGS_DIR = ROOT / "logs"
OUT_DIR = ROOT / "out"


class Secrets(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    openrouter_api_key: str = ""
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    sheet_id: str = ""
    google_sa_file: str = ""


class Company(BaseModel):
    name: str
    domain: str


class Schedule(BaseModel):
    timezone: str = "Europe/Istanbul"
    reminder_weekday: int = 1            # 0=Pazartesi; 1=Salı: onay hatırlatması
    publish_weekdays: list[int] = [1, 3]  # Make'in yayın günleri (0=Pzt): Salı, Perşembe
    first_run_window_days: int = 7
    window_buffer_days: int = 1
    max_window_days: int = 14


class FeedCfg(BaseModel):
    name: str
    url: str
    reliability: int | None = None
    ai_keyword_gerekli: bool = False   # genel beslemelerde yapay zekâ kelimesi aranır
    enabled: bool = True


class SourceCfg(BaseModel):
    enabled: bool = True
    reliability: int = 5
    min_points: int = 100                 # hackernews
    categories: list[str] = []            # arxiv
    keywords: list[str] = []              # arxiv: özette aranan ifadeler
    feeds: list[FeedCfg] = []             # rss


class FilterCfg(BaseModel):
    ai_keywords: list[str]
    domain_keywords: list[str]
    title_similarity: int = 88
    dedupe_days: int = 60
    max_candidates: int = 50
    max_per_source: dict[str, int] = {}


class ScoringCfg(BaseModel):
    batch_size: int = 10
    passes: int = 2                      # her aday kaç kez puanlanır (ortalama alınır)
    top_n: int = 5
    max_per_source_selected: int = 3
    weights: dict[str, float]


class EnrichCfg(BaseModel):
    timeout: int = 30
    max_chars: int = 12000
    min_chars: dict[str, int] = {"default": 1500}


class WritingCfg(BaseModel):
    min_words: int = 150
    max_words: int = 250
    min_hashtags: int = 3
    max_hashtags: int = 4
    banned_words: list[str] = []
    max_title_chars: int = 90
    max_first_line_chars: int = 140
    list_items: tuple[int, int] = (3, 6)
    max_paragraph_sentences: int = 3
    max_hedges_in_comment: int = 1
    link_placement: Literal["metin", "yorum"] = "metin"
    hashtags: list[str] = []
    # config/glossary.yaml'dan doldurulur
    terms: dict[str, str] = {}
    calques: dict[str, str] = {}


class LLMCfg(BaseModel):
    base_url: str
    timeout: int = 120                 # bu kadar süre hiç veri gelmezse kes
    max_call_seconds: int = 600        # tek çağrının toplam süresi (en yavaş yazım ~320 sn)
    max_call_seconds_by_role: dict[str, int] = {}   # rol bazında üstüne yazar (ör. score: 240)
    retries: int = 3
    daily_request_limit: int = 45
    claude_command: str = "claude"     # "claude/..." modelleri için Claude Code komutu ya da tam yolu
    roles: dict[str, list[str]]


class Settings(BaseModel):
    company: Company
    schedule: Schedule
    sources: dict[str, SourceCfg]
    filter: FilterCfg
    scoring: ScoringCfg
    enrich: EnrichCfg
    writing: WritingCfg
    llm: LLMCfg


@lru_cache
def get_settings() -> Settings:
    data = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
    if GLOSSARY_PATH.is_file():
        glossary = yaml.safe_load(GLOSSARY_PATH.read_text(encoding="utf-8")) or {}
        data["writing"]["terms"] = glossary.get("terimler") or {}
        data["writing"]["calques"] = glossary.get("yasakli_kaliplar") or {}
    return Settings.model_validate(data)


@lru_cache
def get_secrets() -> Secrets:
    return Secrets()
