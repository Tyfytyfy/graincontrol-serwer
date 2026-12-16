"""Analizatory: atrapa (testy, mock) i prawdziwy pomiar ziaren w podprocesie."""
from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Protocol

from .pomiar import WERSJA_POTOKU


class BladAnalizy(Exception):
    """Błąd analizy z kodem HTTP dla stacji: 400 (kalibracja), 500 (awaria), 503 (limit czasu)."""

    def __init__(self, status: int, tresc: str):
        super().__init__(tresc)
        self.status = status
        self.tresc = tresc


class Analizator(Protocol):
    wersja: str
    zrodlo: str

    async def analizuj(self, id_pomiaru: str, katalog: Path) -> dict:
        """katalog: świeży katalog roboczy z zdjecie.png i metadane.json; analizator może w nim pisać."""
        ...


class AtrapaAnalizatora:
    """Wynik powtarzalny, wyliczony z id, bez patrzenia na zdjęcie. Nie mówi nic o materiale."""

    wersja = "atrapa-1"
    zrodlo = "atrapa"
    PROG_PROC = 5.0

    def __init__(self, opoznienie_s: float = 0.0):
        self.opoznienie_s = opoznienie_s

    async def analizuj(self, id_pomiaru: str, katalog: Path) -> dict:
        await asyncio.sleep(self.opoznienie_s)
        skrot = hashlib.sha256(id_pomiaru.encode()).digest()
        kamienie = 800 + int.from_bytes(skrot[:2], "big") % 1000
        wtracenia = int(kamienie * (skrot[2] % 100) / 1000)     # 0–10 %
        udzial = round(100 * wtracenia / kamienie, 2)
        return {
            "werdykt": "akceptowalna" if udzial <= self.PROG_PROC else "nieakceptowalna",
            "liczba_kamieni": kamienie,
            "liczba_wtracen": wtracenia,
            "udzial_wtracen_proc": udzial,
        }


class PomiarZiaren:
    """Tor pomiaru ziaren (`analiza.pomiar`) uruchamiany w osobnym procesie.

    Podproces, bo cellpose w jednym procesie zbiera pamięć GPU przy kolejnych eval() i drastycznie
    zwalnia (benchmark: 29 s -> 691 s). Werdykt jest zawsze „nieoceniony”: ocena wtrąceń to osobny etap.
    """

    wersja = WERSJA_POTOKU
    zrodlo = "model"

    def __init__(self, kalibracja: Path, limit_s: float = 150.0, polecenie: list[str] | None = None):
        self.kalibracja = Path(kalibracja)
        self.limit_s = limit_s
        self.polecenie = polecenie or [sys.executable, "-m", "analiza.pomiar"]

    async def analizuj(self, id_pomiaru: str, katalog: Path) -> dict:
        proces = await asyncio.create_subprocess_exec(
            *self.polecenie, str(katalog), "--kalibracja", str(self.kalibracja),
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, stderr = await asyncio.wait_for(proces.communicate(), self.limit_s)
        except BaseException as exc:  # także anulowanie żądania: proces nie może zostać sierotą
            if proces.returncode is None:
                proces.kill()
                await proces.wait()
            if isinstance(exc, asyncio.TimeoutError):
                raise BladAnalizy(503, f"Analiza przekroczyła limit {self.limit_s:g} s") from None
            raise
        if proces.returncode != 0:
            tresc = _tresc_bledu(stderr)
            raise BladAnalizy(400 if proces.returncode == 2 else 500, tresc)
        wynik = json.loads((katalog / "wynik.json").read_text(encoding="utf-8"))
        wynik.update({
            "werdykt": "nieoceniony",
            "liczba_kamieni": wynik["liczba_ziaren"],
            "liczba_wtracen": None,
            "udzial_wtracen_proc": None,
        })
        return wynik


def _tresc_bledu(stderr: bytes) -> str:
    """Ostatni wiersz stderr to `{"blad": "..."}`; gdy go brak, ostatni niepusty wiersz."""
    wiersze = [w for w in stderr.decode("utf-8", "replace").splitlines() if w.strip()]
    if not wiersze:
        return "Analiza zakończyła się błędem bez komunikatu"
    try:
        return str(json.loads(wiersze[-1])["blad"])
    except (ValueError, KeyError, TypeError):
        return wiersze[-1]
