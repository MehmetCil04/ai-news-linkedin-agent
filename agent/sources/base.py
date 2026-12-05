"""Kaynak toplayıcıların ortak arayüzü."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

import httpx

from agent.config import SourceCfg
from agent.core.models import Item

USER_AGENT = "linkedin-agent/0.1 (haftalik yapay zeka haber taramasi)"


def http_client(timeout: float = 30) -> httpx.Client:
    return httpx.Client(timeout=timeout, follow_redirects=True, headers={"User-Agent": USER_AGENT})


class Source(Protocol):
    name: str

    def fetch(self, client: httpx.Client, cfg: SourceCfg, start: datetime, end: datetime) -> list[Item]:
        """[start, end) aralığında yayınlanan haberleri döner."""
        ...
