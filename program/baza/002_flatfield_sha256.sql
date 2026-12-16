-- Suma sha256 pliku flatfield.npz użytego do wyniku (NFR-011); null dla wierszy sprzed tej migracji.
ALTER TABLE wyniki ADD COLUMN flatfield_sha256 text;
