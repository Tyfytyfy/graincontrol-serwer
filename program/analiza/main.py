"""Serwis analizy: przyjmuje zdjęcie, zwraca wynik. Reszta spec-operacyjny §5.6 jest poza zakresem etapu."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import psycopg
from fastapi import APIRouter, Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ValidationError, field_validator

from . import baza, inne_barwy
from .analizator import AtrapaAnalizatora, BladAnalizy, PomiarZiaren
from .gpu import raport_gpu
from .historia import utworz_router

SYGNATURA_PNG = b"\x89PNG\r\n\x1a\n"
log = logging.getLogger("analiza")
KATALOG_PANELU = Path(__file__).resolve().parent / "panel"


@dataclass(frozen=True)
class Konfiguracja:
    dane: Path
    opoznienie_s: float = 10.0
    dev: bool = False
    analizator: str = "atrapa"          # atrapa | model
    kalibracja: Path = Path("/kalibracja")
    limit_s: float = 150.0
    baza_url: str | None = None         # None: serwer działa bez bazy
    interpreter: str | None = None      # python z cellpose dla podprocesu pomiaru (None: ten sam co serwer)


def wczytaj() -> Konfiguracja:
    return Konfiguracja(
        dane=Path(os.environ.get("ANALIZA_DANE", "/dane")),
        opoznienie_s=float(os.environ.get("ANALIZA_OPOZNIENIE_S", "10")),
        dev=os.environ.get("ANALIZA_DEV") == "1",
        analizator=os.environ.get("ANALIZA_ANALIZATOR", "atrapa"),
        kalibracja=Path(os.environ.get("ANALIZA_KALIBRACJA", "/kalibracja")),
        limit_s=float(os.environ.get("ANALIZA_LIMIT_S", "150")),
        baza_url=os.environ.get("ANALIZA_BAZA_URL") or None,
        interpreter=os.environ.get("ANALIZA_INTERPRETER") or None,
    )


# Jak na stacji (stacja/magazyn.py). Na początku nie „_”, bo „_brak” to w panelu pomiary bez partii.
NAZWA_PARTII = re.compile(r"[^\W_][\w .\-/]{0,39}")


class Metadane(BaseModel):
    id_pomiaru: str
    numer_probki: int
    kod_partii: str | None = None
    id_stacji: str
    czas_zdjecia: str
    reczny: bool = False        # zdjęcie z trybu ręcznego, poza prowadzonym procesem
    testowy: bool = False       # tryb testowy stacji: ukryty w panelu, nie trafia do klienta
    akwizycja: dict = {}

    @field_validator("id_pomiaru")
    @classmethod
    def _uuid(cls, wartosc: str) -> str:
        # Id staje się nazwą katalogu, więc nie może zawierać niczego poza kanonicznym UUID.
        if str(uuid.UUID(wartosc)) != wartosc:
            raise ValueError("id_pomiaru musi być UUID")
        return wartosc

    @field_validator("id_stacji")
    @classmethod
    def _niepuste(cls, wartosc: str) -> str:
        if not wartosc:
            raise ValueError("id_stacji jest wymagane")
        return wartosc


class Wymuszenie(BaseModel):
    werdykt: str | None = None
    status: int | None = None
    wynik: dict | None = None   # tylko dev: pola nadpisujące wynik (symulacja pełnego wyniku modelu)


def _utrwal(sciezka: Path) -> None:
    deskryptor = os.open(sciezka, os.O_RDONLY)
    try:
        os.fsync(deskryptor)
    finally:
        os.close(deskryptor)


def _zapisz_atomowo(cel: Path, tresc: str) -> None:
    tymczasowy = cel.with_name(cel.name + ".tmp")
    tymczasowy.write_text(tresc, encoding="utf-8")
    _utrwal(tymczasowy)
    os.replace(tymczasowy, cel)


def _wybierz_analizator(konfiguracja: Konfiguracja):
    if konfiguracja.analizator == "atrapa":
        return AtrapaAnalizatora(konfiguracja.opoznienie_s)
    if konfiguracja.analizator == "model":
        if konfiguracja.interpreter:
            # Inny interpreter (np. środowisko z cellpose na laptopie) musi znaleźć pakiet `analiza`.
            os.environ["PYTHONPATH"] = os.pathsep.join(
                filter(None, [str(Path(__file__).resolve().parent.parent), os.environ.get("PYTHONPATH")]))
            return PomiarZiaren(konfiguracja.kalibracja, konfiguracja.limit_s,
                                polecenie=[konfiguracja.interpreter, "-m", "analiza.pomiar"])
        return PomiarZiaren(konfiguracja.kalibracja, konfiguracja.limit_s)
    raise ValueError(f"ANALIZA_ANALIZATOR musi być 'atrapa' albo 'model', jest {konfiguracja.analizator!r}")


def _znajdz_wynik(pomiary: Path, id_pomiaru: str) -> Path | None:
    """Szuka zapisanego wyniku w archiwum pomiary/RRRR/MM/<id>/ niezależnie od miesiąca.

    Przeszukanie zamiast indeksu: nie ma drugiego stanu do utrzymania i przetrwa restart,
    a miesięcy jest tyle, ile miesięcy pracy serwisu.
    """
    for kandydat in pomiary.glob(f"[0-9][0-9][0-9][0-9]/[0-9][0-9]/{id_pomiaru}/wynik.json"):
        return kandydat
    return None


def _odloz_do_bledow(pomiary: Path, roboczy: Path, id_pomiaru: str) -> Path:
    bledy = pomiary / "bledy"
    bledy.mkdir(exist_ok=True)
    czas = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    cel = bledy / f"{id_pomiaru}-{czas}"
    os.replace(roboczy, cel)
    return cel


def _sha256(sciezka: Path) -> str:
    skrot = hashlib.sha256()
    with open(sciezka, "rb") as f:
        for kawalek in iter(lambda: f.read(1 << 20), b""):
            skrot.update(kawalek)
    return skrot.hexdigest()


def _indeksuj(url: str, dane_dir: Path, katalog: Path, metadane: dict, wynik: dict,
              czas_przyjecia: datetime, zdarzenie: str, testowy: bool = False) -> bool:
    """Wpisuje pomiar z archiwum (katalog) do bazy; ścieżki w bazie są względne od archiwum."""
    wzgledna = lambda sciezka: sciezka.relative_to(dane_dir).as_posix()  # noqa: E731
    istnieje = lambda nazwa: wzgledna(katalog / nazwa) if (katalog / nazwa).exists() else None  # noqa: E731
    return baza.zapisz_pomiar(
        url, metadane=metadane, wynik=wynik, czas_przyjecia=czas_przyjecia,
        sciezka_zdjecia=wzgledna(katalog / "zdjecie.png"), zdjecie_sha256=_sha256(katalog / "zdjecie.png"),
        sciezka_raw=istnieje("zdjecie.dng"), sciezka_ziaren=istnieje("ziarna.parquet"), zdarzenie=zdarzenie,
        testowy=testowy)


def _jawne(stan: dict) -> dict:
    return {k: v for k, v in stan.items() if not k.startswith("_")}


def zloz_wynik(id_pomiaru: str, analiza: dict, analizator, atrapa: bool = False) -> dict:
    """Wynik dla stacji i archiwum z odpowiedzi analizatora (wspólne dla API i skryptu danych testowych)."""
    return {
        "id_pomiaru": id_pomiaru,
        **analiza,
        # Syntetyczne zdjęcie nie może dać wyniku wyglądającego na prawdziwy pomiar.
        "zrodlo_wyniku": "atrapa" if atrapa else analizator.zrodlo,
        "wersja_analizatora": analizator.wersja,
    }


def create_app(konfiguracja: Konfiguracja | None = None, analizator=None) -> FastAPI:
    konfiguracja = konfiguracja or wczytaj()
    pomiary = konfiguracja.dane / "pomiary"
    pomiary.mkdir(parents=True, exist_ok=True)
    analizator = analizator or _wybierz_analizator(konfiguracja)
    wymuszenie = Wymuszenie()
    # Jedna analiza naraz: GPU i tak nie pomieści więcej, a ponowienie tego samego id musi poczekać.
    zamek = asyncio.Lock()
    app = FastAPI(title="GrainControl — serwis analizy")
    url = konfiguracja.baza_url
    zmigrowana = False

    def przygotuj_baze() -> None:
        """Migracje przy starcie; jeśli bazy jeszcze nie ma, ponawiane przy pierwszym użyciu."""
        nonlocal zmigrowana
        if url and not zmigrowana:
            baza.migruj(url)
            zmigrowana = True

    w_tle: set[asyncio.Task] = set()    # odwołania, inaczej zadanie mogłoby zniknąć przed końcem

    def policz_inne_barwy(zdjecie: Path, katalog: Path) -> None:
        """W tle po analizie, żeby stacja nie czekała, a panel miał wynik gotowy. Przerwane policzy panel."""
        if (katalog / "maska.npz").is_file():
            zadanie = asyncio.create_task(asyncio.to_thread(inne_barwy.wczytaj_lub_policz, zdjecie, katalog))
            w_tle.add(zadanie)
            zadanie.add_done_callback(w_tle.discard)

    async def w_bazie(funkcja, *argumenty):
        """Wywołanie bazy poza pętlą zdarzeń; baza niedostępna to 503 (stacja ponowi)."""
        def zadanie():
            przygotuj_baze()
            return funkcja(*argumenty)
        try:
            return await asyncio.to_thread(zadanie)
        except psycopg.Error as exc:
            log.error("Baza niedostępna: %s", exc)
            raise HTTPException(503, "Baza niedostępna") from None

    async def zdarzenie(typ: str, id_pomiaru: str, szczegoly: dict) -> None:
        """Wpis do dziennika, który nie może zablokować pomiaru: archiwum i tak jest źródłem prawdy."""
        if not url:
            return
        try:
            await asyncio.to_thread(lambda: (przygotuj_baze(), baza.zapisz_zdarzenie(url, typ, id_pomiaru, szczegoly)))
        except psycopg.Error as exc:
            log.error("Nie zapisano zdarzenia %s: %s", typ, exc)

    try:
        przygotuj_baze()
    except psycopg.Error as exc:
        log.error("Migracje bazy nie przeszły przy starcie, ponowię przy użyciu: %s", exc)

    @app.get("/health")
    def health() -> dict:
        stan = "wylaczona"
        if url:
            try:
                przygotuj_baze()
                baza.sprawdz(url)
                stan = "ok"
            except psycopg.Error as exc:
                stan = f"blad: {exc}".strip()
        return {"status": "ok", "analizator": analizator.wersja, "gpu": raport_gpu(), "baza": stan}

    @app.post("/api/v1/pomiary")
    async def pomiar(zdjecie: UploadFile = File(...), raw: UploadFile | None = File(None),
                     metadane: str = Form(...)) -> dict:
        try:
            dane = Metadane.model_validate(json.loads(metadane))
        except (ValidationError, json.JSONDecodeError, TypeError) as exc:
            raise HTTPException(400, f"Złe metadane: {exc}")
        if await zdjecie.read(len(SYGNATURA_PNG)) != SYGNATURA_PNG:
            raise HTTPException(400, "Zdjęcie nie jest plikiem PNG")
        await zdjecie.seek(0)

        async with zamek:
            istniejacy = _znajdz_wynik(pomiary, dane.id_pomiaru)
            if istniejacy is not None:
                wynik = json.loads(istniejacy.read_text(encoding="utf-8"))
                if url:
                    # 200 tylko gdy wynik jest i w archiwum, i w bazie: brakujące wiersze uzupełniamy.
                    katalog = istniejacy.parent
                    zapisane = json.loads((katalog / "metadane.json").read_text(encoding="utf-8"))
                    przyjecie = datetime.fromtimestamp(istniejacy.stat().st_mtime, timezone.utc)
                    await w_bazie(_indeksuj, url, konfiguracja.dane, katalog, zapisane, wynik, przyjecie,
                                  "uzupelnione_z_archiwum", bool(zapisane.get("testowy", False)))
                return wynik
            await zdarzenie("przyjete", dane.id_pomiaru,
                            {"id_stacji": dane.id_stacji, "numer_probki": dane.numer_probki})
            if wymuszenie.status:
                await zdarzenie("analiza_blad", dane.id_pomiaru,
                                {"kod": wymuszenie.status, "tresc": "Błąd wymuszony do testów"})
                raise HTTPException(wymuszenie.status, "Błąd wymuszony do testów")

            # Podproces dostaje zawsze świeży katalog roboczy, więc stary wynik.json się w nim nie znajdzie.
            roboczy = pomiary / f".{dane.id_pomiaru}.tmp"
            shutil.rmtree(roboczy, ignore_errors=True)
            roboczy.mkdir()
            with open(roboczy / "zdjecie.png", "wb") as cel:
                shutil.copyfileobj(zdjecie.file, cel)
            _utrwal(roboczy / "zdjecie.png")
            if raw is not None:
                with open(roboczy / "zdjecie.dng", "wb") as cel:
                    shutil.copyfileobj(raw.file, cel)
                _utrwal(roboczy / "zdjecie.dng")
            _zapisz_atomowo(roboczy / "metadane.json", dane.model_dump_json(indent=1))

            try:
                analiza = await analizator.analizuj(dane.id_pomiaru, roboczy)
            except BaseException as exc:
                # Zdjęcie nie przepada: katalog roboczy ląduje w pomiary/bledy/, ponowienie liczy od nowa.
                zachowany = _odloz_do_bledow(pomiary, roboczy, dane.id_pomiaru)
                kod, tresc = (exc.status, exc.tresc) if isinstance(exc, BladAnalizy) else (500, repr(exc))
                await zdarzenie("analiza_blad", dane.id_pomiaru, {
                    "kod": kod, "tresc": tresc, "sciezka": zachowany.relative_to(konfiguracja.dane).as_posix()})
                if isinstance(exc, BladAnalizy):
                    raise HTTPException(exc.status, exc.tresc)
                raise
            wynik = zloz_wynik(dane.id_pomiaru, analiza, analizator, bool(dane.akwizycja.get("_dummy")))
            # Tylko dla atrapy: wynik modelu nigdy nie jest akceptowalna/nieakceptowalna.
            if wymuszenie.werdykt and wynik["zrodlo_wyniku"] == "atrapa":
                wynik["werdykt"] = wymuszenie.werdykt
            if wymuszenie.wynik:
                wynik.update(wymuszenie.wynik)
            _zapisz_atomowo(roboczy / "wynik.json", json.dumps(wynik, ensure_ascii=False, indent=1))
            _utrwal(roboczy)
            # Katalog pojawia się pod właściwą nazwą dopiero z kompletem plików. Stacja kasuje
            # swoją kopię zaraz po odpowiedzi, więc wszystko musi być już fizycznie na dysku.
            teraz = datetime.now(timezone.utc)
            katalog = pomiary / f"{teraz.year:04d}" / f"{teraz.month:02d}" / dane.id_pomiaru
            katalog.parent.mkdir(parents=True, exist_ok=True)
            os.replace(roboczy, katalog)
            # Nowe RRRR i MM też muszą trafić na dysk, inaczej utrata zasilania po pierwszym
            # pomiarze miesiąca/roku zgubiłaby cały katalog po tym, jak stacja skasowała kopię.
            for poziom in (katalog.parent, katalog.parent.parent, pomiary):
                _utrwal(poziom)
            policz_inne_barwy(katalog / "zdjecie.png", katalog)
            if url:
                # Dopiero po archiwum: błąd bazy to 503, ponowienie znajdzie gotowy wynik i uzupełni wiersze.
                await w_bazie(_indeksuj, url, konfiguracja.dane, katalog, dane.model_dump(), wynik, teraz,
                              "analiza_ok", dane.testowy)
            return wynik

    # --- ponowna analiza -------------------------------------------------------- #
    # Stan zleceń w pamięci: po restarcie serwera historia jest w bazie, a niedokończone zlecenie
    # po prostu nie powstało (katalog roboczy .analiza-N.tmp zostaje nadpisany przy następnej próbie).
    zlecenia: dict[str, dict] = {}

    def _katalog_pomiaru(id_pomiaru: str) -> tuple[Path | None, dict]:
        with baza.polacz(url) as conn:
            w = conn.execute("SELECT sciezka_zdjecia, metadane FROM pomiary WHERE id_pomiaru = %s",
                             (id_pomiaru,)).fetchone()
        if not w:
            return None, {}
        katalog = (konfiguracja.dane / w[0]).parent.resolve()
        return (katalog if katalog.is_relative_to(pomiary.resolve()) else None), w[1] or {}

    @app.put("/api/v1/pomiary/{id_pomiaru}/partia")
    async def zmien_partie(id_pomiaru: str, partia: str | None = Body(None, embed=True)) -> dict:
        """Przenosi pomiar do innej partii albo (null) zostawia go bez partii. Zdjęcie i wynik bez zmian."""
        if not url:
            raise HTTPException(503, "Zmiana partii wymaga bazy danych")
        partia = " ".join((partia or "").split()) or None
        if partia and not NAZWA_PARTII.fullmatch(partia):
            raise HTTPException(422, "Nazwa partii: do 40 znaków, litery, cyfry, spacja oraz . - _ /, "
                                     "na początku litera lub cyfra")
        try:
            id_pomiaru = str(uuid.UUID(id_pomiaru))
        except ValueError:
            raise HTTPException(404, "Nie ma takiego pomiaru") from None
        katalog, _ = await w_bazie(_katalog_pomiaru, id_pomiaru)
        if katalog is None:
            raise HTTPException(404, "Nie ma takiego pomiaru")

        def zapisz_w_archiwum() -> None:
            # Archiwum jest źródłem prawdy: bez tego odtworzona baza miałaby starą partię.
            plik = katalog / "metadane.json"
            if plik.is_file():
                dane = json.loads(plik.read_text(encoding="utf-8"))
                _zapisz_atomowo(plik, json.dumps({**dane, "kod_partii": partia}, ensure_ascii=False, indent=1))

        await w_bazie(baza.zmien_partie, url, id_pomiaru, partia, zapisz_w_archiwum)
        return {"id_pomiaru": id_pomiaru, "kod_partii": partia}

    async def przelicz(id_pomiaru: str, powod: str | None) -> None:
        stan = zlecenia[id_pomiaru]
        try:
            async with zamek:       # razem z pomiarami ze stacji: GPU liczy jedną analizę naraz
                stan.update(stan="trwa", od=datetime.now(timezone.utc).isoformat())
                katalog, metadane = await w_bazie(_katalog_pomiaru, id_pomiaru)
                numer = await w_bazie(baza.nastepny_numer_analizy, url, id_pomiaru)
                if katalog is None or numer is None or not (katalog / "zdjecie.png").is_file():
                    raise BladAnalizy(404, "Brak zdjęcia tego pomiaru w archiwum")
                stan["numer"] = numer
                roboczy = katalog / f".analiza-{numer}.tmp"
                shutil.rmtree(roboczy, ignore_errors=True)
                roboczy.mkdir()
                os.link(katalog / "zdjecie.png", roboczy / "zdjecie.png")     # twarde dowiązanie: bez kopii 12 MP
                # Metadane z archiwum (źródło prawdy), a gdy pliku brak, ich kopia z bazy.
                if (katalog / "metadane.json").is_file():
                    os.link(katalog / "metadane.json", roboczy / "metadane.json")
                    metadane = json.loads((katalog / "metadane.json").read_text(encoding="utf-8"))
                else:
                    _zapisz_atomowo(roboczy / "metadane.json", json.dumps(metadane, ensure_ascii=False, indent=1))
                analiza = await analizator.analizuj(id_pomiaru, roboczy)
                wynik = zloz_wynik(id_pomiaru, analiza, analizator,
                                   bool((metadane.get("akwizycja") or {}).get("_dummy")))
                wynik["numer_analizy"] = numer
                _zapisz_atomowo(roboczy / "wynik.json", json.dumps(wynik, ensure_ascii=False, indent=1))
                for nazwa in ("zdjecie.png", "metadane.json"):
                    (roboczy / nazwa).unlink()
                _utrwal(roboczy)
                cel = katalog / f"analiza-{numer}"
                os.replace(roboczy, cel)
                _utrwal(katalog)
                policz_inne_barwy(katalog / "zdjecie.png", cel)
                wzgledna = lambda sc: sc.relative_to(konfiguracja.dane).as_posix()  # noqa: E731
                ziarna = cel / "ziarna.parquet"
                await w_bazie(lambda: baza.dodaj_analize(
                    url, id_pomiaru=id_pomiaru, numer=numer, wynik=wynik, katalog=wzgledna(cel),
                    sciezka_ziaren=wzgledna(ziarna) if ziarna.exists() else None, powod=powod))
            stan.update(stan="gotowe", do=datetime.now(timezone.utc).isoformat())
        except BaseException as exc:
            tresc = exc.tresc if isinstance(exc, BladAnalizy) else (
                exc.detail if isinstance(exc, HTTPException) else repr(exc))
            log.error("Ponowna analiza %s: %s", id_pomiaru, tresc)
            stan.update(stan="blad", blad=tresc, do=datetime.now(timezone.utc).isoformat())
            await zdarzenie("ponowna_analiza_blad", id_pomiaru, {"numer": stan.get("numer"), "tresc": tresc})
            if not isinstance(exc, Exception):
                raise

    @app.post("/api/v1/pomiary/{id_pomiaru}/przelicz", status_code=202)
    async def zlec_przeliczenie(id_pomiaru: str, powod: str | None = Body(None, embed=True, max_length=200)) -> dict:
        if not url:
            raise HTTPException(503, "Ponowna analiza wymaga bazy danych")
        try:
            id_pomiaru = str(uuid.UUID(id_pomiaru))
        except ValueError:
            raise HTTPException(404, "Nie ma takiego pomiaru") from None
        if zlecenia.get(id_pomiaru, {}).get("stan") in ("czeka", "trwa"):
            raise HTTPException(409, "Ten pomiar jest już w kolejce do przeliczenia")
        if await w_bazie(baza.nastepny_numer_analizy, url, id_pomiaru) is None:
            raise HTTPException(404, "Nie ma takiego pomiaru")
        zlecenia[id_pomiaru] = {"stan": "czeka", "zlecono": datetime.now(timezone.utc).isoformat()}
        zadanie = asyncio.create_task(przelicz(id_pomiaru, (powod or '').strip() or None))
        zlecenia[id_pomiaru]["_zadanie"] = zadanie     # referencja: zadanie nie zniknie przed końcem
        return _jawne(zlecenia[id_pomiaru])

    @app.get("/api/v1/pomiary/{id_pomiaru}/przelicz")
    def stan_przeliczenia(id_pomiaru: str) -> dict:
        return _jawne(zlecenia.get(id_pomiaru, {"stan": "brak"}))

    app.include_router(utworz_router(konfiguracja.dane, url, w_bazie))

    if konfiguracja.dev:
        dev = APIRouter(prefix="/api/dev")

        @dev.post("/wymus")
        def wymus(cialo: Wymuszenie) -> dict:
            wymuszenie.werdykt, wymuszenie.status, wymuszenie.wynik = cialo.werdykt, cialo.status, cialo.wynik
            return {"ok": True}

        app.include_router(dev)

    # Panel historii: statyczne pliki bez budowania; montowany na końcu, żeby nie przesłaniał API.
    @app.get("/", include_in_schema=False)
    def start() -> RedirectResponse:
        return RedirectResponse("/panel/")

    app.mount("/panel", StaticFiles(directory=KATALOG_PANELU, html=True), name="panel")

    return app
