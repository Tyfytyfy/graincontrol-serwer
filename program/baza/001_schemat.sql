-- Indeks archiwum na dysku (archiwum jest źródłem prawdy). Schemat ze SPEC.md, „Schemat bazy”.

CREATE TABLE pomiary (
    id_pomiaru      uuid PRIMARY KEY,
    testowy         boolean NOT NULL DEFAULT false,
    id_stacji       text NOT NULL,
    numer_probki    integer NOT NULL,
    kod_partii      text,
    reczny          boolean NOT NULL DEFAULT false,
    czas_zdjecia    timestamptz NOT NULL,
    czas_przyjecia  timestamptz NOT NULL,
    profil_id       text,
    profil_sha256   text,
    sciezka_zdjecia text NOT NULL,      -- względna od archiwum
    zdjecie_sha256  text NOT NULL,
    sciezka_raw     text,
    metadane        jsonb NOT NULL
);
CREATE INDEX pomiary_czas_przyjecia_idx ON pomiary (czas_przyjecia DESC);
CREATE INDEX pomiary_stacja_czas_idx ON pomiary (id_stacji, czas_przyjecia);

CREATE TABLE wyniki (
    id_pomiaru       uuid PRIMARY KEY REFERENCES pomiary (id_pomiaru),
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
    wynik            jsonb NOT NULL     -- pełny wynik.json
);

-- Bez FK: zdarzenie „przyjete” poprzedza wiersz pomiaru, a „analiza_blad” nigdy go nie ma.
CREATE TABLE zdarzenia (
    id          bigserial PRIMARY KEY,
    czas        timestamptz NOT NULL DEFAULT now(),
    id_pomiaru  uuid,
    typ         text NOT NULL,
    szczegoly   jsonb
);
CREATE INDEX zdarzenia_id_pomiaru_idx ON zdarzenia (id_pomiaru);

-- NFR-006: tylko do dopisywania, także dla właściciela tabeli.
CREATE FUNCTION zdarzenia_tylko_dopisywanie() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'tabela zdarzenia jest tylko do dopisywania (operacja %)', TG_OP;
END;
$$;

CREATE TRIGGER zdarzenia_bez_zmian BEFORE UPDATE OR DELETE ON zdarzenia
    FOR EACH ROW EXECUTE FUNCTION zdarzenia_tylko_dopisywanie();
CREATE TRIGGER zdarzenia_bez_truncate BEFORE TRUNCATE ON zdarzenia
    FOR EACH STATEMENT EXECUTE FUNCTION zdarzenia_tylko_dopisywanie();
