-- Historia analiz pomiaru: każde przeliczenie to nowy wiersz, stare zostają (wynik pokazany na stacji
-- da się zawsze odtworzyć). `wyniki` trzyma analizę bieżącą (najnowszą), `numer_analizy` wskazuje którą.
CREATE TABLE analizy (
    id_pomiaru       uuid NOT NULL REFERENCES pomiary (id_pomiaru),
    numer            integer NOT NULL CHECK (numer >= 1),
    czas             timestamptz NOT NULL DEFAULT now(),
    katalog          text NOT NULL,     -- względny od archiwum: pliki tej analizy (podgląd, obrys, ziarna, wynik)
    powod            text,
    werdykt          text NOT NULL,
    zrodlo_wyniku    text NOT NULL,
    liczba_ziaren    integer,
    mediana_mm       double precision,
    p10_mm           double precision,
    p90_mm           double precision,
    pole_ziaren_mm2  double precision,
    odrzucone_tlo    integer,
    uzupelnione      integer,
    czas_analizy_s   double precision,
    wersja_potoku    text,
    wersja_cellpose  text,
    model            text,
    parametry        jsonb,
    sciezka_ziaren   text,
    wynik            jsonb NOT NULL,
    flatfield_sha256 text,
    PRIMARY KEY (id_pomiaru, numer)
);

ALTER TABLE wyniki ADD COLUMN numer_analizy integer NOT NULL DEFAULT 1;

-- Istniejące wyniki to analiza nr 1; ich pliki leżą w katalogu pomiaru obok zdjęcia.
INSERT INTO analizy (id_pomiaru, numer, czas, katalog, werdykt, zrodlo_wyniku, liczba_ziaren, mediana_mm, p10_mm,
                     p90_mm, pole_ziaren_mm2, odrzucone_tlo, uzupelnione, czas_analizy_s, wersja_potoku,
                     wersja_cellpose, model, parametry, sciezka_ziaren, wynik, flatfield_sha256)
SELECT w.id_pomiaru, 1, p.czas_przyjecia, regexp_replace(p.sciezka_zdjecia, '/[^/]*$', ''), w.werdykt,
       w.zrodlo_wyniku, w.liczba_ziaren, w.mediana_mm, w.p10_mm, w.p90_mm, w.pole_ziaren_mm2, w.odrzucone_tlo,
       w.uzupelnione, w.czas_analizy_s, w.wersja_potoku, w.wersja_cellpose, w.model, w.parametry,
       w.sciezka_ziaren, w.wynik, w.flatfield_sha256
  FROM wyniki w JOIN pomiary p USING (id_pomiaru);
