"""Toplama: her kaynak için son toplamadan bu yana olan pencereyi çeker."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from agent.config import Settings
from agent.core.store import Store, iso, now, parse_dt
from agent.sources import ALL
from agent.sources.base import http_client

log = logging.getLogger(__name__)


def window_for(store: Store, s: Settings, source: str, end: datetime) -> tuple[datetime, datetime]:
    """Pencere: son başarılı toplama − pay → şimdi; en fazla max_window_days."""
    sch = s.schedule
    last = store.get_meta(f"last_collect_end:{source}")
    if last:
        start = parse_dt(last) - timedelta(days=sch.window_buffer_days)
    else:
        start = end - timedelta(days=sch.first_run_window_days)
    return max(start, end - timedelta(days=sch.max_window_days)), end


def collect(store: Store, s: Settings) -> dict:
    """Etkin kaynakları çalıştırır. Hata veren kaynak atlanır ve raporlanır."""
    end = now()
    stats: dict = {"fetched": {}, "new": {}, "errors": {}}
    with http_client() as client:
        for name, cfg in s.sources.items():
            if not cfg.enabled:
                continue
            source = ALL.get(name)
            if source is None:
                stats["errors"][name] = "tanımsız kaynak"
                continue
            start, _ = window_for(store, s, name, end)
            if name == "rss":
                # Beslemeler yalnızca son kayıtları gösterir; bir hafta hata veren beslemenin
                # kayıtları kaybolmasın diye her zaman en geniş pencere. Tekrarları DB atlar.
                start = end - timedelta(days=s.schedule.max_window_days)
            try:
                items = source.fetch(client, cfg, start, end)
            except Exception as e:
                log.exception("%s toplanamadı", name)
                stats["errors"][name] = f"{type(e).__name__}: {e}"[:200]
                continue
            for feed, err in getattr(source, "feed_errors", {}).items():
                stats["errors"][f"{name}:{feed}"] = err
            stats["fetched"][name] = len(items)
            stats["new"][name] = store.add_items(items)
            store.set_meta(f"last_collect_end:{name}", iso(end))
            log.info("%s: %d haber (%d yeni), pencere %s → %s",
                     name, len(items), stats["new"][name], start.date(), end.date())
    return stats
