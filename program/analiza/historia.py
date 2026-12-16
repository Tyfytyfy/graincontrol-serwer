"""API historii pomiarów (tylko odczyt): lista, filtry, szczegóły, CSV, trend, pliki z archiwum.

Źródłem są tabele z S6; pliki podglądu serwowane są wyłącznie z archiwum `<dane>/pomiary`.
"""
from __future__ import annotations

import asyncio
import csv
import io
import logging
import math
import uuid
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from psycopg.rows import dict_row

from . import baza, inne_barwy

log = logging.getLogger("analiza.historia")

NA_STRONIE = 50
LIMIT_TRENDU = 2000
STREFA = ZoneInfo("Europe/Warsaw")
BRAK_BAZY = "Historia wymaga bazy danych"
PLIKI = {"zdjecie.png": "image/png", "podglad.jpg": "image/jpeg", "obrys.jpg": "image/jpeg"}
KOSZYK_MM = 0.1
# Wartość filtra „partia” dla pomiarów bez kodu partii (kod to 10 liter lub cyfr, więc nie koliduje).
BEZ_PARTII = "_brak"
LIMIT_GRUP = 500
# Grupowania w menu panelu: klucz grupy w SQL. Dni liczone po czasie przyjęcia (jak filtr dat), czas polski.
GRUPY = {
    "partie": "p.kod_partii",
    "stacje": "p.id_stacji",
    "dni": "(p.czas_przyjecia AT TIME ZONE 'Europe/Warsaw')::date",
}

# Kolumny listy i CSV: (klucz, nagłówek CSV).
KOLUMNY = [
    ("id_pomiaru", "Identyfikator pomiaru"), ("czas_przyjecia", "Czas przyjęcia"), ("czas_zdjecia", "Czas zdjęcia"),
    ("id_stacji", "Stacja"), ("numer_probki", "Numer próbki"), ("kod_partii", "Kod partii"),
    ("reczny", "Ręczny"), ("testowy", "Testowy"), ("werdykt", "Werdykt"), ("zrodlo_wyniku", "Źródło wyniku"),
    ("liczba_ziaren", "Liczba ziaren"), ("mediana_mm", "Mediana [mm]"), ("p10_mm", "P10 [mm]"),
    ("p90_mm", "P90 [mm]"), ("profil_id", "Profil"),
]
SELECT_LISTY = """
    SELECT p.id_pomiaru::text AS id_pomiaru, p.czas_przyjecia, p.czas_zdjecia, p.id_stacji, p.numer_probki,
           p.kod_partii, p.reczny, p.testowy, w.werdykt, w.zrodlo_wyniku, w.liczba_ziaren, w.mediana_mm,
           w.p10_mm, w.p90_mm, p.profil_id
      FROM pomiary p LEFT JOIN wyniki w USING (id_pomiaru)"""


def _bool(nazwa: str, wartosc: str | None) -> bool | None:
    if wartosc is None:
        return None
    if wartosc.lower() in ("true", "1"):
        return True
    if wartosc.lower() in ("false", "0"):
        return False
    raise HTTPException(400, f"Parametr „{nazwa}” musi mieć wartość true albo false")


def _data(nazwa: str, wartosc: str | None) -> date | None:
    if wartosc is None:
        return None
    try:
        return date.fromisoformat(wartosc)
    except ValueError:
        raise HTTPException(400, f"Parametr „{nazwa}” musi być datą RRRR-MM-DD") from None


def _filtry(od, do, stacja, reczny, zrodlo, testowe, partia=None, tylko_model: bool = False,
            wymus_bez_testowych: bool = False) -> tuple[str, list]:
    """WHERE z parametrami; błędne wartości to 400 po polsku."""
    warunki, par = [], []
    d = _data("od", od)
    if d:
        warunki.append("p.czas_przyjecia >= (%s::date)::timestamp AT TIME ZONE 'Europe/Warsaw'")
        par.append(d)
    d = _data("do", do)
    if d:   # włącznie z całym dniem: do początku następnego dnia (czasu polskiego)
        warunki.append("p.czas_przyjecia < ((%s::date) + 1)::timestamp AT TIME ZONE 'Europe/Warsaw'")
        par.append(d)
    if stacja:
        warunki.append("p.id_stacji = %s")
        par.append(stacja)
    if partia == BEZ_PARTII:
        warunki.append("p.kod_partii IS NULL")
    elif partia:
        warunki.append("p.kod_partii = %s")
        par.append(partia)
    r = _bool("reczny", reczny)
    if r is not None:
        warunki.append("p.reczny = %s")
        par.append(r)
    if zrodlo is not None:
        if zrodlo not in ("model", "atrapa"):
            raise HTTPException(400, "Parametr „zrodlo” musi mieć wartość model albo atrapa")
        warunki.append("w.zrodlo_wyniku = %s")
        par.append(zrodlo)
    if tylko_model:
        warunki.append("w.zrodlo_wyniku = 'model'")
    if wymus_bez_testowych:
        _bool("testowe", testowe)       # składnię i tak sprawdzamy
        warunki.append("NOT p.testowy")
    elif not _bool("testowe", testowe):
        warunki.append("NOT p.testowy")
    return (" WHERE " + " AND ".join(warunki)) if warunki else "", par


def _id(id_pomiaru: str) -> str:
    try:
        return str(uuid.UUID(id_pomiaru))
    except ValueError:
        raise HTTPException(404, "Nie ma takiego pomiaru") from None


def _histogram(sciezka: Path) -> list[dict] | None:
    """Średnice z ziarna.parquet w koszykach co 0,1 mm; tylko niepuste, od min do max."""
    if not sciezka.is_file():
        return None
    try:
        import pyarrow.parquet as pq
        s = pq.read_table(sciezka, columns=["srednica_mm"]).column("srednica_mm").to_numpy()
    except Exception as exc:  # uszkodzony plik nie może zepsuć szczegółów pomiaru
        log.error("Nie odczytano %s: %s", sciezka, exc)
        return None
    return _koszyki_srednic(s)


def _koszyki_srednic(s: np.ndarray) -> list[dict]:
    s = s[np.isfinite(s)]
    if not len(s):
        return []
    numery, liczby = np.unique(np.floor(np.round(s / KOSZYK_MM, 6)).astype(int), return_counts=True)
    return [{"od": round(int(n) * KOSZYK_MM, 1), "do": round((int(n) + 1) * KOSZYK_MM, 1), "liczba": int(c)}
            for n, c in zip(numery, liczby)]


# Histogramy barw ziaren: stałe zakresy, żeby partie i próbki dało się porównywać na oko.
# Wartości spoza zakresu trafiają do skrajnych koszyków.
BARWY = {"l": (0.0, 100.0, 2.0), "a": (-15.0, 35.0, 1.0), "b": (-15.0, 55.0, 1.0), "delta_e": (0.0, 40.0, 1.0)}
LIMIT_POMIAROW_BARW = 300
# Pierwsze liczenie innych barw trwa ok. 10 s na zdjęcie, dlatego partia bierze tylko najnowsze pomiary.
LIMIT_POMIAROW_INNYCH = 20


def _czytaj_barwy(sciezka: Path) -> dict | None:
    """Kolumny barw z ziarna.parquet; None, gdy analiza jest sprzed zapisu barw albo pliku brak."""
    if not sciezka.is_file():
        return None
    try:
        import pyarrow.parquet as pq
        tabela = pq.read_table(sciezka)
        if not set(BARWY) <= set(tabela.column_names):
            return None
        return {k: tabela.column(k).to_numpy(zero_copy_only=False) for k in BARWY}
    except Exception as exc:  # uszkodzony plik nie może zepsuć widoku
        log.error("Nie odczytano barw z %s: %s", sciezka, exc)
        return None


def _czytaj_srednice(sciezka: Path) -> np.ndarray | None:
    try:
        import pyarrow.parquet as pq
        return pq.read_table(sciezka, columns=["srednica_mm"]).column("srednica_mm").to_numpy()
    except Exception as exc:  # brak pliku albo kolumny: pomiar pominięty w zestawieniu
        log.error("Nie odczytano średnic z %s: %s", sciezka, exc)
        return None


def _zestawienie_srednic(srednice: list[np.ndarray]) -> dict:
    """Średnice ziaren wielu pomiarów razem: histogram jak dla jednego pomiaru i percentyle."""
    s = np.concatenate(srednice) if srednice else np.zeros(0)
    s = s[np.isfinite(s)]
    p10, med, p90 = (np.percentile(s, [10, 50, 90]) if len(s) else (None, None, None))
    r = lambda v: None if v is None else round(float(v), 3)
    return {"liczba": int(len(s)), "pomiary": len(srednice), "histogram": _koszyki_srednic(s),
            "mediana_mm": r(med), "p10_mm": r(p10), "p90_mm": r(p90)}


def _histogramy_barw(kolumny: list[dict]) -> dict:
    wynik = {}
    for k, (od, do, krok) in BARWY.items():
        n = int(round((do - od) / krok))
        liczby = np.zeros(n, np.int64)
        for c in kolumny:
            v = c[k][np.isfinite(c[k])]
            liczby += np.bincount(np.clip(((v - od) // krok).astype(int), 0, n - 1), minlength=n)
        wynik[k] = [{"od": round(od + i * krok, 2), "do": round(od + (i + 1) * krok, 2), "liczba": int(x)}
                    for i, x in enumerate(liczby)]
    wszystkie = {k: np.concatenate([c[k] for c in kolumny]) if kolumny else np.zeros(0) for k in BARWY}
    wynik["mediany"] = {k: (round(float(np.median(v)), 2) if len(v) else None) for k, v in wszystkie.items()}
    wynik["liczba_ziaren"] = int(sum(len(c["l"]) for c in kolumny))
    return wynik


TEKSTOWE_CSV = {"id_pomiaru", "id_stacji", "kod_partii", "werdykt", "zrodlo_wyniku", "profil_id"}


def _tekst_csv(wartosc) -> str:
    """Tekst do CSV; początek `= + - @`, tabulator lub CR dostaje apostrof (Excel nie wykona formuły)."""
    tekst = _liczba_csv(wartosc)
    return "'" + tekst if tekst[:1] in ("=", "+", "-", "@", "\t", "\r") else tekst


def _liczba_csv(wartosc) -> str:
    if wartosc is None:
        return ""
    if isinstance(wartosc, bool):
        return "tak" if wartosc else "nie"
    if isinstance(wartosc, datetime):
        return wartosc.astimezone(STREFA).strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(wartosc, float) and math.isfinite(wartosc):
        return repr(wartosc)            # zawsze kropka, niezależnie od ustawień regionalnych
    return str(wartosc)


def utworz_router(dane: Path, url: str | None, w_bazie) -> APIRouter:
    """`w_bazie(funkcja, *argumenty)` uruchamia funkcję bazodanową poza pętlą zdarzeń (jak w main)."""
    router = APIRouter(prefix="/api/v1")
    archiwum = (dane / "pomiary").resolve()

    async def baza_albo_503(funkcja, *argumenty):
        if not url:
            raise HTTPException(503, BRAK_BAZY)
        return await w_bazie(funkcja, *argumenty)

    def filtry_zapytania(od: str | None = Query(None), do: str | None = Query(None),
                         stacja: str | None = Query(None), reczny: str | None = Query(None),
                         zrodlo: str | None = Query(None), testowe: str | None = Query(None),
                         partia: str | None = Query(None)) -> tuple:
        return od, do, stacja, reczny, zrodlo, testowe, partia

    def _lista(f: tuple, strona: int) -> dict:
        gdzie, par = _filtry(*f)
        with baza.polacz(url) as conn, conn.cursor(row_factory=dict_row) as cur:
            lacznie = cur.execute("SELECT count(*) AS n FROM pomiary p LEFT JOIN wyniki w USING (id_pomiaru)"
                                  + gdzie, par).fetchone()["n"]
            wiersze = cur.execute(SELECT_LISTY + gdzie + " ORDER BY p.czas_przyjecia DESC, p.id_pomiaru "
                                  "LIMIT %s OFFSET %s", [*par, NA_STRONIE, (strona - 1) * NA_STRONIE]).fetchall()
        return {"pomiary": wiersze, "strona": strona, "na_stronie": NA_STRONIE, "lacznie": lacznie}

    @router.get("/historia")
    async def lista(f: tuple = Depends(filtry_zapytania), strona: str = "1") -> dict:
        try:
            numer = int(strona)
        except ValueError:
            numer = 0
        if numer < 1:
            raise HTTPException(400, "Parametr „strona” musi być liczbą całkowitą od 1")
        _filtry(*f)         # 400 przed ewentualnym 503, żeby błędy zapytania były spójne
        return await baza_albo_503(_lista, f, numer)

    @router.get("/historia/stacje")
    async def stacje(testowe: str | None = Query(None)) -> list[str]:
        z_testowymi = _bool("testowe", testowe)

        def czytaj():
            with baza.polacz(url) as conn:
                return [w[0] for w in conn.execute(
                    "SELECT DISTINCT id_stacji FROM pomiary" + ("" if z_testowymi else " WHERE NOT testowy")
                    + " ORDER BY 1")]
        return await baza_albo_503(czytaj)

    def _grupy(rodzaj: str, f: tuple) -> list[dict]:
        klucz = GRUPY[rodzaj]
        gdzie, par = _filtry(*f)
        with baza.polacz(url) as conn, conn.cursor(row_factory=dict_row) as cur:
            return cur.execute(
                f"SELECT {klucz} AS klucz, count(*) AS liczba, min(p.czas_przyjecia) AS pierwszy, "
                "max(p.czas_przyjecia) AS ostatni, count(*) FILTER (WHERE w.zrodlo_wyniku = 'model') AS z_modelu, "
                "avg(w.mediana_mm) FILTER (WHERE w.zrodlo_wyniku = 'model') AS mediana_srednia, "
                "sum(w.liczba_ziaren) FILTER (WHERE w.zrodlo_wyniku = 'model') AS ziaren, "
                "count(DISTINCT p.id_stacji) AS stacji, count(DISTINCT p.kod_partii) AS partii "
                "FROM pomiary p LEFT JOIN wyniki w USING (id_pomiaru)" + gdzie +
                f" GROUP BY 1 ORDER BY {'1 DESC' if rodzaj == 'dni' else 'max(p.czas_przyjecia) DESC'} LIMIT %s",
                [*par, LIMIT_GRUP]).fetchall()

    @router.get("/historia/grupy/{rodzaj}")
    async def grupy(rodzaj: str, f: tuple = Depends(filtry_zapytania)) -> list[dict]:
        if rodzaj not in GRUPY:
            raise HTTPException(404, "Nieznane grupowanie (partie, stacje albo dni)")
        _filtry(*f)
        return await baza_albo_503(_grupy, rodzaj, f)

    def _pulpit(f: tuple) -> dict:
        gdzie, par = _filtry(*f)
        z = "FROM pomiary p LEFT JOIN wyniki w USING (id_pomiaru)" + gdzie
        with baza.polacz(url) as conn, conn.cursor(row_factory=dict_row) as cur:
            liczby = cur.execute(
                "SELECT count(*) AS pomiary, "
                "count(*) FILTER (WHERE w.zrodlo_wyniku = 'model') AS z_modelu, "
                "count(*) FILTER (WHERE w.zrodlo_wyniku = 'atrapa') AS atrapa, "
                "count(*) FILTER (WHERE w.id_pomiaru IS NULL) AS bez_wyniku, "
                "count(*) FILTER (WHERE p.reczny) AS reczne, "
                "count(*) FILTER (WHERE p.testowy) AS testowe, "
                "count(DISTINCT p.kod_partii) AS partie, "
                "count(*) FILTER (WHERE p.kod_partii IS NULL) AS bez_partii, "
                "count(DISTINCT p.id_stacji) AS stacje, "
                "count(*) FILTER (WHERE (p.czas_przyjecia AT TIME ZONE 'Europe/Warsaw')::date = "
                "(now() AT TIME ZONE 'Europe/Warsaw')::date) AS dzis, "
                "count(*) FILTER (WHERE p.czas_przyjecia >= now() - interval '7 days') AS tydzien, "
                "sum(w.liczba_ziaren) FILTER (WHERE w.zrodlo_wyniku = 'model') AS ziaren, "
                "avg(w.mediana_mm) FILTER (WHERE w.zrodlo_wyniku = 'model') AS mediana_srednia, "
                "min(p.czas_przyjecia) AS pierwszy, max(p.czas_przyjecia) AS ostatni " + z, par).fetchone()
            werdykty = {w["werdykt"]: w["liczba"] for w in cur.execute(
                "SELECT coalesce(w.werdykt, 'brak') AS werdykt, count(*) AS liczba " + z + " GROUP BY 1", par)}
            dziennie = cur.execute(
                "SELECT (p.czas_przyjecia AT TIME ZONE 'Europe/Warsaw')::date AS dzien, count(*) AS liczba " + z +
                (" AND " if gdzie else " WHERE ") + "p.czas_przyjecia >= now() - interval '30 days' "
                "GROUP BY 1 ORDER BY 1", par).fetchall()
            ostatnie = cur.execute(SELECT_LISTY + gdzie + " ORDER BY p.czas_przyjecia DESC, p.id_pomiaru LIMIT 8",
                                   par).fetchall()
            # Błędy analizy nie mają wiersza w pomiarach (zostają tylko w zdarzeniach), więc bez filtrów.
            bledy = cur.execute("SELECT count(*) AS n FROM zdarzenia WHERE typ = 'analiza_blad' "
                                "AND czas >= now() - interval '30 days'").fetchone()["n"]
        return {**liczby, "werdykty": werdykty, "dziennie": dziennie, "ostatnie": ostatnie,
                "bledy_analizy_30_dni": bledy}

    @router.get("/pulpit")
    async def pulpit(f: tuple = Depends(filtry_zapytania)) -> dict:
        _filtry(*f)
        return await baza_albo_503(_pulpit, f)

    def _szczegoly(id_pomiaru: str, numer: int | None = None) -> dict | None:
        """Pomiar z analizą bieżącą albo wskazaną (`numer`); `False`, gdy takiej analizy nie ma."""
        with baza.polacz(url) as conn, conn.cursor(row_factory=dict_row) as cur:
            p = cur.execute("SELECT p.*, p.id_pomiaru::text AS id FROM pomiary p WHERE id_pomiaru = %s",
                            (id_pomiaru,)).fetchone()
            if p is None:
                return None
            p["id_pomiaru"] = p.pop("id")
            w = cur.execute("SELECT * FROM wyniki WHERE id_pomiaru = %s", (id_pomiaru,)).fetchone() or {}
            w.pop("id_pomiaru", None)
            analizy = cur.execute(
                "SELECT numer, czas, powod, zrodlo_wyniku, liczba_ziaren, mediana_mm, wersja_potoku "
                "FROM analizy WHERE id_pomiaru = %s ORDER BY numer DESC", (id_pomiaru,)).fetchall()
            biezaca = w.get("numer_analizy")
            if numer is not None and numer != biezaca:
                a = cur.execute("SELECT * FROM analizy WHERE id_pomiaru = %s AND numer = %s",
                                (id_pomiaru, numer)).fetchone()
                if a is None:
                    return False
                w.update({k: a[k] for k in baza.KOLUMNY_WYNIKU})
                w["numer_analizy"] = numer
            w["analizy"] = analizy
            w["analiza_biezaca"] = biezaca
            zdarzenia = cur.execute("SELECT id, czas, typ, szczegoly FROM zdarzenia WHERE id_pomiaru = %s "
                                    "ORDER BY id", (id_pomiaru,)).fetchall()
        sc = w.get("sciezka_ziaren")
        histogram = None
        if sc:
            parquet = (dane / sc).resolve()
            if parquet.is_relative_to(archiwum):
                histogram = _histogram(parquet)
        return {**p, **w, "zdarzenia": zdarzenia, "histogram": histogram}

    def _sciezki_ziaren(f: tuple) -> tuple[list[str | None], int]:
        gdzie, par = _filtry(*f)
        with baza.polacz(url) as conn:
            lacznie = conn.execute("SELECT count(*) FROM pomiary p LEFT JOIN wyniki w USING (id_pomiaru)" + gdzie,
                                   par).fetchone()[0]
            sciezki = [w[0] for w in conn.execute(
                "SELECT w.sciezka_ziaren FROM pomiary p LEFT JOIN wyniki w USING (id_pomiaru)" + gdzie +
                " ORDER BY p.czas_przyjecia DESC LIMIT %s", [*par, LIMIT_POMIAROW_BARW])]
        return sciezki, lacznie

    def _barwy_z_plikow(sciezki: list[str | None]) -> tuple[list[dict], int, list[np.ndarray]]:
        kolumny, bez, srednice = [], 0, []
        for sc in sciezki:
            c = None
            if sc:
                plik = (dane / sc).resolve()
                if plik.is_relative_to(archiwum) and plik.is_file():
                    c = _czytaj_barwy(plik)
                    s = _czytaj_srednice(plik)
                    if s is not None:
                        srednice.append(s)
            if c is None:
                bez += 1
            else:
                kolumny.append(c)
        return kolumny, bez, srednice

    @router.get("/historia/barwy")
    async def barwy_zbiorcze(f: tuple = Depends(filtry_zapytania)) -> dict:
        """Barwy ziaren wszystkich pomiarów z filtrów (np. jednej partii), z analiz bieżących."""
        _filtry(*f)
        sciezki, lacznie = await baza_albo_503(_sciezki_ziaren, f)
        kolumny, bez, srednice = await asyncio.to_thread(_barwy_z_plikow, sciezki)
        return {**_histogramy_barw(kolumny), "pomiary": len(kolumny), "bez_barw": bez,
                "srednice": _zestawienie_srednic(srednice),
                "pominiete": max(0, lacznie - len(sciezki))}

    def _inne_z_katalogow(sciezka_zdjecia: str | None, sciezka_ziaren: str | None) -> dict | None:
        """Inne barwy jednej analizy; pliki tylko z archiwum. Maska leży obok ziarna.parquet."""
        if not sciezka_zdjecia or not sciezka_ziaren:
            return None
        zdjecie, katalog = (dane / sciezka_zdjecia).resolve(), (dane / sciezka_ziaren).resolve().parent
        if not zdjecie.is_relative_to(archiwum) or not katalog.is_relative_to(archiwum):
            return None
        return inne_barwy.wczytaj_lub_policz(zdjecie, katalog)

    def _inne_zbiorczo(f: tuple) -> dict:
        gdzie, par = _filtry(*f)
        with baza.polacz(url) as conn:
            wiersze = conn.execute(
                "SELECT p.sciezka_zdjecia, w.sciezka_ziaren, count(*) OVER () FROM pomiary p "
                "LEFT JOIN wyniki w USING (id_pomiaru)" + gdzie + " ORDER BY p.czas_przyjecia DESC LIMIT %s",
                [*par, LIMIT_POMIAROW_INNYCH]).fetchall()
        wyniki = [w for w in (_inne_z_katalogow(z, s) for z, s, _ in wiersze) if w and w["ocenianych"]]
        return {"pomiary": len(wyniki), "bez_danych": len(wiersze) - len(wyniki),
                "pominiete": wiersze[0][2] - len(wiersze) if wiersze else 0,
                "ocenianych": sum(w["ocenianych"] for w in wyniki), "prog_min": inne_barwy.PROG_MIN,
                "kamienie": [{"wynik": k["wynik"], "ciemny": k["ciemny"]} for w in wyniki for k in w["kamienie"]]}

    @router.get("/historia/inne-barwy")
    async def inne_barwy_zbiorcze(f: tuple = Depends(filtry_zapytania)) -> dict:
        """Kamienie innej barwy razem z najnowszych pomiarów z filtrów (np. jednej partii)."""
        _filtry(*f)
        return await baza_albo_503(_inne_zbiorczo, f)

    @router.get("/historia/{id_pomiaru}/inne-barwy")
    async def inne_barwy_pomiaru(id_pomiaru: str, analiza: int | None = Query(None, ge=1)) -> dict:
        if not url:
            raise HTTPException(503, BRAK_BAZY)
        d = await w_bazie(_szczegoly, _id(id_pomiaru), analiza)
        if d is None:
            raise HTTPException(404, "Nie ma takiego pomiaru")
        if d is False:
            raise HTTPException(404, "Ten pomiar nie ma takiej analizy")
        wynik = await asyncio.to_thread(_inne_z_katalogow, d.get("sciezka_zdjecia"), d.get("sciezka_ziaren"))
        return {**(wynik or {"brak": True}), "numer_analizy": d.get("numer_analizy")}

    @router.get("/historia/{id_pomiaru}/barwy")
    async def barwy_pomiaru(id_pomiaru: str, analiza: int | None = Query(None, ge=1)) -> dict:
        if not url:
            raise HTTPException(503, BRAK_BAZY)
        d = await w_bazie(_szczegoly, _id(id_pomiaru), analiza)
        if d is None:
            raise HTTPException(404, "Nie ma takiego pomiaru")
        if d is False:
            raise HTTPException(404, "Ten pomiar nie ma takiej analizy")
        kolumny, _, _ = await asyncio.to_thread(_barwy_z_plikow, [d.get("sciezka_ziaren")])
        if not kolumny:
            return {"brak": True, "numer_analizy": d.get("numer_analizy")}
        return {**_histogramy_barw(kolumny), "numer_analizy": d.get("numer_analizy")}

    @router.get("/historia/{id_pomiaru}")
    async def szczegoly(id_pomiaru: str, analiza: int | None = Query(None, ge=1)) -> dict:
        if not url:
            raise HTTPException(503, BRAK_BAZY)
        wynik = await w_bazie(_szczegoly, _id(id_pomiaru), analiza)
        if wynik is None:
            raise HTTPException(404, "Nie ma takiego pomiaru")
        if wynik is False:
            raise HTTPException(404, "Ten pomiar nie ma takiej analizy")
        return wynik

    def _csv(f: tuple) -> bytes:
        gdzie, par = _filtry(*f, wymus_bez_testowych=True)
        with baza.polacz(url) as conn, conn.cursor(row_factory=dict_row) as cur:
            wiersze = cur.execute(SELECT_LISTY + gdzie + " ORDER BY p.czas_przyjecia DESC, p.id_pomiaru",
                                  par).fetchall()
        bufor = io.StringIO()
        pisarz = csv.writer(bufor, delimiter=";", lineterminator="\r\n")
        pisarz.writerow([naglowek for _, naglowek in KOLUMNY])
        for w in wiersze:
            pisarz.writerow([(_tekst_csv if klucz in TEKSTOWE_CSV else _liczba_csv)(w[klucz])
                             for klucz, _ in KOLUMNY])
        return b"\xef\xbb\xbf" + bufor.getvalue().encode("utf-8")

    @router.get("/historia.csv")
    async def eksport(f: tuple = Depends(filtry_zapytania)) -> Response:
        _filtry(*f)
        tresc = await baza_albo_503(_csv, f)
        nazwa = f"historia_{datetime.now(STREFA):%Y%m%d}.csv"
        return Response(tresc, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="{nazwa}"'})

    def _trend(f: tuple) -> list[dict]:
        gdzie, par = _filtry(*f, tylko_model=True)
        with baza.polacz(url) as conn, conn.cursor(row_factory=dict_row) as cur:
            wiersze = cur.execute(
                "SELECT czas_przyjecia, mediana_mm, liczba_ziaren FROM (SELECT p.czas_przyjecia, w.mediana_mm, "
                "w.liczba_ziaren FROM pomiary p LEFT JOIN wyniki w USING (id_pomiaru)" + gdzie +
                " ORDER BY p.czas_przyjecia DESC LIMIT %s) t ORDER BY czas_przyjecia", [*par, LIMIT_TRENDU]
            ).fetchall()
        return wiersze

    @router.get("/trend")
    async def trend(f: tuple = Depends(filtry_zapytania)) -> list[dict]:
        _filtry(*f)
        return await baza_albo_503(_trend, f)

    def _biezaca(id_pomiaru: str) -> int | None:
        with baza.polacz(url) as conn:
            w = conn.execute("SELECT numer_analizy FROM wyniki WHERE id_pomiaru = %s", (id_pomiaru,)).fetchone()
        return w[0] if w else None

    def _katalog(id_pomiaru: str, numer: int | None) -> str | None:
        """Względny katalog z plikami: pomiaru (zdjęcie, analiza 1) albo wskazanej analizy."""
        with baza.polacz(url) as conn:
            if numer is not None:
                w = conn.execute("SELECT katalog FROM analizy WHERE id_pomiaru = %s AND numer = %s",
                                 (id_pomiaru, numer)).fetchone()
                if w:
                    return w[0]
                if numer != 1:
                    return None
            w = conn.execute("SELECT sciezka_zdjecia FROM pomiary WHERE id_pomiaru = %s", (id_pomiaru,)).fetchone()
        return w[0].rsplit("/", 1)[0] if w else None

    @router.get("/pomiary/{id_pomiaru}/plik/{nazwa}")
    async def plik(id_pomiaru: str, nazwa: str, analiza: int | None = Query(None, ge=1)) -> FileResponse:
        if not url:
            raise HTTPException(503, BRAK_BAZY)
        if nazwa not in PLIKI:
            raise HTTPException(404, "Nie ma takiego pliku")
        # Zdjęcie jest jedno; podgląd i obrys należą do analizy (bez numeru: bieżącej).
        if analiza is None and nazwa != "zdjecie.png":
            analiza = await w_bazie(_biezaca, _id(id_pomiaru))
        sciezka = await w_bazie(_katalog, _id(id_pomiaru), None if nazwa == "zdjecie.png" else analiza)
        if sciezka is None:
            raise HTTPException(404, "Nie ma takiego pomiaru")
        cel = (dane / sciezka).joinpath(nazwa).resolve()
        # resolve() rozwiązuje „..” i dowiązania: poza archiwum nic nie wychodzi.
        if not cel.is_relative_to(archiwum) or not cel.is_file():
            raise HTTPException(404, "Nie ma takiego pliku")
        return FileResponse(cel, media_type=PLIKI[nazwa])

    return router
