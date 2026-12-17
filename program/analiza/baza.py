"""PostgreSQL: migracje, zapis pomiaru i wyniku, dziennik zdarzeń (tylko do dopisywania).

Połączenia są synchroniczne i krótkie (jedna analiza naraz, pula zbędna); serwer woła je przez
`asyncio.to_thread`. Każda funkcja dostaje adres bazy i sama otwiera połączenie, więc API historii
(S8) może użyć `polacz(url)` bez żadnego stanu współdzielonego. Archiwum na dysku jest źródłem
prawdy; baza jest indeksem, który można uzupełnić z archiwum (`zapisz_pomiar` jest idempotentne).
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

KATALOG_MIGRACJI = Path(os.environ.get("ANALIZA_MIGRACJE", Path(__file__).resolve().parent.parent / "baza"))
BLOKADA_MIGRACJI = 7_060_001        # klucz pg_advisory_xact_lock
CZAS_POLACZENIA_S = 5


# Kolumny wyniku wspólne dla `wyniki` (analiza bieżąca) i `analizy` (historia).
KOLUMNY_WYNIKU = ("werdykt", "zrodlo_wyniku", "liczba_ziaren", "mediana_mm", "p10_mm", "p90_mm", "pole_ziaren_mm2",
                  "odrzucone_tlo", "uzupelnione", "czas_analizy_s", "wersja_potoku", "wersja_cellpose", "model",
                  "parametry", "sciezka_ziaren", "wynik", "flatfield_sha256")


def _wartosci_wyniku(wynik: dict, sciezka_ziaren: str | None) -> tuple:
    parametry = wynik.get("parametry")
    return (wynik["werdykt"], wynik["zrodlo_wyniku"], wynik.get("liczba_ziaren"), wynik.get("mediana_mm"),
            wynik.get("p10_mm"), wynik.get("p90_mm"), wynik.get("pole_ziaren_mm2"), wynik.get("odrzucone_tlo"),
            wynik.get("uzupelnione"), wynik.get("czas_analizy_s"), wynik.get("wersja_potoku"),
            wynik.get("wersja_cellpose"), wynik.get("model"), Jsonb(parametry) if parametry is not None else None,
            sciezka_ziaren, Jsonb(wynik), wynik.get("flatfield_sha256"))


def polacz(url: str) -> psycopg.Connection:
    """Nowe połączenie (autocommit wyłączony: `with conn:` zatwierdza albo cofa transakcję)."""
    return psycopg.connect(url, connect_timeout=CZAS_POLACZENIA_S)


def migruj(url: str, katalog: Path | None = None) -> list[str]:
    """Stosuje brakujące `NNN_*.sql` w kolejności nazw; zwraca nazwy zastosowanych.

    Każda migracja to osobna transakcja z blokadą doradczą: dwa jednoczesne starty nie zastosują
    jej dwa razy (drugi czeka na blokadzie, potem widzi wpis w `schemat_wersje`).
    """
    zastosowane = []
    with polacz(url) as conn:
        for plik in sorted((katalog or KATALOG_MIGRACJI).glob("[0-9][0-9][0-9]_*.sql")):
            with conn.transaction():
                conn.execute("SELECT pg_advisory_xact_lock(%s)", (BLOKADA_MIGRACJI,))
                conn.execute("CREATE TABLE IF NOT EXISTS schemat_wersje "
                             "(nazwa text PRIMARY KEY, czas timestamptz NOT NULL DEFAULT now())")
                if conn.execute("SELECT 1 FROM schemat_wersje WHERE nazwa = %s", (plik.name,)).fetchone():
                    continue
                conn.execute(plik.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schemat_wersje (nazwa) VALUES (%s)", (plik.name,))
                zastosowane.append(plik.name)
    return zastosowane


def sprawdz(url: str) -> None:
    with polacz(url) as conn:
        conn.execute("SELECT 1")


def _zdarzenie(conn: psycopg.Connection, typ: str, id_pomiaru: str | None, szczegoly: dict | None) -> None:
    conn.execute("INSERT INTO zdarzenia (id_pomiaru, typ, szczegoly) VALUES (%s, %s, %s)",
                 (id_pomiaru, typ, Jsonb(szczegoly) if szczegoly is not None else None))


def zapisz_zdarzenie(url: str, typ: str, id_pomiaru: str | None = None, szczegoly: dict | None = None) -> None:
    with polacz(url) as conn:
        _zdarzenie(conn, typ, id_pomiaru, szczegoly)


def zapisz_pomiar(url: str, *, metadane: dict, wynik: dict, czas_przyjecia: datetime, sciezka_zdjecia: str,
                  zdjecie_sha256: str, sciezka_raw: str | None, sciezka_ziaren: str | None,
                  zdarzenie: str = "analiza_ok", testowy: bool = False) -> bool:
    """Pomiar, wynik i zdarzenie w jednej transakcji; `ON CONFLICT DO NOTHING` uzupełnia tylko braki.

    `testowy` ustawia skrypt danych testowych albo stacja w trybie testowym (pole `testowy` w metadanych).
    Zdarzenie powstaje tylko wtedy, gdy coś rzeczywiście dopisano; zwraca, czy tak było.
    """
    id_pomiaru = metadane["id_pomiaru"]
    with polacz(url) as conn:
        dopisano_pomiar = conn.execute(
            """INSERT INTO pomiary (id_pomiaru, testowy, id_stacji, numer_probki, kod_partii, reczny,
                   czas_zdjecia, czas_przyjecia, profil_id, profil_sha256, sciezka_zdjecia,
                   zdjecie_sha256, sciezka_raw, metadane)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT DO NOTHING""",
            (id_pomiaru, testowy, metadane["id_stacji"], metadane["numer_probki"], metadane.get("kod_partii"),
             metadane.get("reczny", False), metadane["czas_zdjecia"], czas_przyjecia,
             wynik.get("profil_id"), wynik.get("profil_sha256"), sciezka_zdjecia, zdjecie_sha256,
             sciezka_raw, Jsonb(metadane))).rowcount
        parametry = wynik.get("parametry")
        dopisano_wynik = conn.execute(
            """INSERT INTO wyniki (id_pomiaru, werdykt, zrodlo_wyniku, liczba_ziaren, mediana_mm, p10_mm,
                   p90_mm, pole_ziaren_mm2, odrzucone_tlo, uzupelnione, czas_analizy_s, wersja_potoku,
                   wersja_cellpose, model, parametry, sciezka_ziaren, wynik, flatfield_sha256)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               ON CONFLICT DO NOTHING""",
            (id_pomiaru, wynik["werdykt"], wynik["zrodlo_wyniku"], wynik.get("liczba_ziaren"),
             wynik.get("mediana_mm"), wynik.get("p10_mm"), wynik.get("p90_mm"), wynik.get("pole_ziaren_mm2"),
             wynik.get("odrzucone_tlo"), wynik.get("uzupelnione"), wynik.get("czas_analizy_s"),
             wynik.get("wersja_potoku"), wynik.get("wersja_cellpose"), wynik.get("model"),
             Jsonb(parametry) if parametry is not None else None, sciezka_ziaren, Jsonb(wynik),
             wynik.get("flatfield_sha256"))).rowcount
        # Pierwsza analiza do historii; jej pliki leżą w katalogu pomiaru obok zdjęcia.
        conn.execute(
            f"""INSERT INTO analizy (id_pomiaru, numer, czas, katalog, {', '.join(KOLUMNY_WYNIKU)})
                SELECT w.id_pomiaru, 1, %s, %s, {', '.join('w.' + k for k in KOLUMNY_WYNIKU)}
                  FROM wyniki w WHERE w.id_pomiaru = %s ON CONFLICT DO NOTHING""",
            (czas_przyjecia, sciezka_zdjecia.rsplit("/", 1)[0], id_pomiaru))
        dopisano = bool(dopisano_pomiar or dopisano_wynik)
        if dopisano:
            _zdarzenie(conn, zdarzenie, id_pomiaru, {"werdykt": wynik["werdykt"],
                                                    "zrodlo_wyniku": wynik["zrodlo_wyniku"]})
        return dopisano


def zmien_partie(url: str, id_pomiaru: str, partia: str | None, zapisz_w_archiwum) -> None:
    """Nowa partia pomiaru (None: bez partii) i zdarzenie z poprzednią nazwą.

    `zapisz_w_archiwum` działa przed zatwierdzeniem: jego błąd cofa zmianę w bazie.
    """
    with polacz(url) as conn:
        w = conn.execute("SELECT kod_partii FROM pomiary WHERE id_pomiaru = %s FOR UPDATE", (id_pomiaru,)).fetchone()
        if w is None or w[0] == partia:
            return
        conn.execute("UPDATE pomiary SET kod_partii = %s, metadane = metadane || %s WHERE id_pomiaru = %s",
                     (partia, Jsonb({"kod_partii": partia}), id_pomiaru))
        _zdarzenie(conn, "zmiana_partii", id_pomiaru, {"z": w[0], "na": partia})
        zapisz_w_archiwum()


def nastepny_numer_analizy(url: str, id_pomiaru: str) -> int | None:
    """None, gdy pomiaru nie ma w bazie."""
    with polacz(url) as conn:
        if not conn.execute("SELECT 1 FROM pomiary WHERE id_pomiaru = %s", (id_pomiaru,)).fetchone():
            return None
        # Także gdy historia jest niepełna (wiersz wyniku bez analizy): numer nigdy nie wraca do już użytego.
        return conn.execute(
            "SELECT greatest((SELECT max(numer) FROM analizy WHERE id_pomiaru = %s),"
            " (SELECT numer_analizy FROM wyniki WHERE id_pomiaru = %s), 0) + 1",
            (id_pomiaru, id_pomiaru)).fetchone()[0]


def dodaj_analize(url: str, *, id_pomiaru: str, numer: int, wynik: dict, katalog: str,
                  sciezka_ziaren: str | None, powod: str | None = None) -> None:
    """Nowa analiza do historii i jako bieżąca w `wyniki`, ze zdarzeniem, w jednej transakcji."""
    wartosci = _wartosci_wyniku(wynik, sciezka_ziaren)
    with polacz(url) as conn:
        conn.execute(
            f"INSERT INTO analizy (id_pomiaru, numer, katalog, powod, {', '.join(KOLUMNY_WYNIKU)}) "
            f"VALUES (%s, %s, %s, %s, {', '.join(['%s'] * len(KOLUMNY_WYNIKU))})",
            (id_pomiaru, numer, katalog, powod, *wartosci))
        conn.execute(
            f"UPDATE wyniki SET numer_analizy = %s, {', '.join(k + ' = %s' for k in KOLUMNY_WYNIKU)} "
            "WHERE id_pomiaru = %s", (numer, *wartosci, id_pomiaru))
        _zdarzenie(conn, "ponowna_analiza", id_pomiaru, {"numer": numer, "powod": powod,
                                                       "liczba_ziaren": wynik.get("liczba_ziaren"),
                                                       "mediana_mm": wynik.get("mediana_mm"),
                                                       "wersja_potoku": wynik.get("wersja_potoku")})
