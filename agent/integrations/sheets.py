"""Google Sheets: taslak ve onay tablosu (PLAN.md 5).

Sütun sırası sabittir; Make senaryosu sütun harflerine bağlıdır (C=sira, D=son_tarih, J=durum).
Agent yalnızca satır ekler ve 'durum' sütununa 'suresi_doldu' yazar; eşleştirme id ile yapılır.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)

WORKSHEET = "taslaklar"
HEADER = ["id", "hafta", "sira", "son_tarih", "baslik", "kaynak_linki", "puan", "post_metni",
          "dogrulama", "durum", "red_sebebi", "yayin_tarihi", "yayin_linki", "kaynak_basligi"]
# Sonradan eklenen sütunlar (yalnızca sona eklenir, harfler kaymaz): setup eski tabloyu tamamlar.
LEGACY_HEADER = HEADER[:13]
STATUSES = ["taslak", "onay", "red", "yayinlandi", "suresi_doldu"]
RED_REASONS = ["ilgisiz", "cok_teknik", "zaten_paylasildi", "zayif_kaynak", "kotu_turkce"]


def col(name: str) -> str:
    """Sütun adı → harf (id → A)."""
    return chr(ord("A") + HEADER.index(name))


class Sheet(Protocol):
    def rows(self) -> list[dict]:
        """Veri satırları; her biri sütun adı → değer ve '_row' (tablodaki satır numarası)."""
        ...

    def append(self, rows: list[list]) -> None: ...

    def set_cells(self, updates: list[tuple[int, str, str]]) -> None:
        """(satır numarası, sütun adı, değer) listesi."""
        ...


class GSheet:
    def __init__(self, sheet_id: str, sa_file: str):
        import gspread

        path = Path(sa_file).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"servis hesabı anahtarı bulunamadı: {path}")
        gc = gspread.service_account(filename=path,
                                     scopes=["https://www.googleapis.com/auth/spreadsheets"])
        self.book = gc.open_by_key(sheet_id)
        try:
            self.ws = self.book.worksheet(WORKSHEET)
        except gspread.WorksheetNotFound:
            self.ws = self.book.add_worksheet(WORKSHEET, rows=500, cols=len(HEADER))

    @property
    def url(self) -> str:
        return self.book.url

    def setup(self) -> None:
        """Başlık satırı, açılır listeler ve son_tarih için metin biçimi (bir kez çalıştırılır)."""
        from gspread.utils import ValidationConditionType

        first = self.ws.row_values(1)
        if first == LEGACY_HEADER:
            self._add_source_title_column()
        elif first and first != HEADER:
            raise RuntimeError(f"'{WORKSHEET}' sayfasının başlığı beklenenden farklı: {first}")
        if not first:
            self.ws.update([HEADER], "A1", value_input_option="RAW")
        self.ws.freeze(rows=1)
        self.ws.format("1:1", {"textFormat": {"bold": True}})
        self.ws.format(f"{col('son_tarih')}:{col('son_tarih')}", {"numberFormat": {"type": "TEXT"}})
        self.ws.format(f"{col('post_metni')}:{col('post_metni')}", {"wrapStrategy": "WRAP"})
        self.ws.add_validation(f"{col('durum')}2:{col('durum')}", ValidationConditionType.one_of_list,
                               STATUSES, strict=True, showCustomUi=True)
        self.ws.add_validation(f"{col('red_sebebi')}2:{col('red_sebebi')}",
                               ValidationConditionType.one_of_list, RED_REASONS,
                               strict=False, showCustomUi=True,
                               inputMessage="Listeden seç ya da kendi sebebini yaz")

    def _add_source_title_column(self) -> None:
        """13 sütunlu eski tablo: N=kaynak_basligi eklenir; eski satırlarda E zaten kaynak başlığıdır."""
        if self.ws.col_count < len(HEADER):
            self.ws.add_cols(len(HEADER) - self.ws.col_count)
        values = self.ws.get_all_values()
        n = col("kaynak_basligi")
        self.ws.update([["kaynak_basligi"]] + [[r[HEADER.index("baslik")]] for r in values[1:]],
                       f"{n}1", value_input_option="RAW")
        log.info("tabloya kaynak_basligi sütunu eklendi (%d satır)", len(values) - 1)

    def rows(self) -> list[dict]:
        values = self.ws.get_all_values()
        if not values:
            return []
        header = values[0]
        out = []
        for n, raw in enumerate(values[1:], start=2):
            row = {h: (raw[i] if i < len(raw) else "") for i, h in enumerate(header)}
            row["_row"] = n
            out.append(row)
        return out

    def append(self, rows: list[list]) -> None:
        if rows:
            self.ws.append_rows(rows, value_input_option="RAW", table_range="A1")

    def set_cells(self, updates: list[tuple[int, str, str]]) -> None:
        if updates:
            self.ws.batch_update([{"range": f"{col(c)}{r}", "values": [[v]]} for r, c, v in updates],
                                 value_input_option="RAW")


class FakeSheet:
    """Testler ve kuru denemeler için bellek içi tablo."""

    def __init__(self) -> None:
        self.data: list[list] = [list(HEADER)]
        self.url = "https://docs.google.com/spreadsheets/d/fake"

    def rows(self) -> list[dict]:
        return [dict(zip(HEADER, map(str, r)), _row=n) for n, r in enumerate(self.data[1:], start=2)]

    def append(self, rows: list[list]) -> None:
        self.data += [list(r) + [""] * (len(HEADER) - len(r)) for r in rows]

    def set_cells(self, updates: list[tuple[int, str, str]]) -> None:
        for r, c, v in updates:
            self.data[r - 1][HEADER.index(c)] = v
