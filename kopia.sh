#!/bin/sh
# Kopie zapasowe bazy: pg_dump -Fc raz na dobę do /archiwum/kopie/, 14 ostatnich.
# Użycie: kopia.sh            tryb ciągły (kopia przy starcie, jeśli brak świeżej, potem codziennie o KOPIA_GODZINA)
#         kopia.sh --teraz    jedna kopia i wyjście (kod 0 = kopia poprawna)
# Połączenie: PGHOST, PGUSER, PGPASSWORD, PGDATABASE. Katalog: KOPIA_KATALOG (domyślnie /archiwum/kopie).
KATALOG="${KOPIA_KATALOG:-/archiwum/kopie}"
ZACHOWAJ="${KOPIA_ZACHOWAJ:-14}"
GODZINA="${KOPIA_GODZINA:-02:00}"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') kopia: $*"; }

# zdarzenie TYP PLIK ROZMIAR CZAS ETAP KOMUNIKAT: błąd zapisu nie zmienia wyniku kopii (tylko log).
zdarzenie() {
    psql -X -q -v ON_ERROR_STOP=1 -v typ="$1" -v plik="$2" -v rozmiar="${3:-0}" -v czas="${4:-0}" \
        -v etap="$5" -v komunikat="$6" >/dev/null 2>&1 <<'SQL' || log "UWAGA: nie zapisano zdarzenia $1 w bazie"
INSERT INTO zdarzenia (typ, szczegoly) VALUES (:'typ',
  CASE WHEN :'typ' = 'kopia_ok'
    THEN jsonb_build_object('plik', :'plik', 'rozmiar_b', :'rozmiar'::bigint, 'czas_s', :'czas'::bigint)
    ELSE jsonb_build_object('etap', :'etap', 'komunikat', :'komunikat') END);
SQL
}

blad() { # ETAP KOMUNIKAT
    log "BŁĄD ($1): $2"
    zdarzenie kopia_blad "" 0 0 "$1" "$2"
    return 1
}

retencja() {
    ls -1 "$KATALOG" | grep -E '^baza-[0-9]{8}-[0-9]{6}\.dump$' | sort -r | tail -n +"$((ZACHOWAJ + 1))" |
    while read -r stary; do
        rm -f "$KATALOG/$stary" && log "retencja: usunięto $stary"
    done
}

kopia() {
    start=$(date +%s)
    mkdir -p "$KATALOG" 2>/dev/null || { blad katalog "nie można utworzyć $KATALOG"; return 1; }
    tmp="$KATALOG/.baza-$$.tmp"
    nazwa="baza-$(date +%Y%m%d-%H%M%S).dump"
    if ! komunikat=$(pg_dump -Fc -f "$tmp" 2>&1); then
        rm -f "$tmp"; blad pg_dump "$komunikat"; return 1
    fi
    if ! komunikat=$(pg_restore --list "$tmp" 2>&1 >/dev/null); then
        rm -f "$tmp"; blad pg_restore_list "$komunikat"; return 1
    fi
    if ! mv "$tmp" "$KATALOG/$nazwa"; then
        rm -f "$tmp"; blad zmiana_nazwy "nie można utworzyć $nazwa"; return 1
    fi
    rozmiar=$(wc -c < "$KATALOG/$nazwa" | tr -d ' ')
    czas=$(($(date +%s) - start))
    log "OK $nazwa ($rozmiar B, ${czas} s)"
    zdarzenie kopia_ok "$nazwa" "$rozmiar" "$czas" "" ""
    retencja
    return 0
}

# Sekundy do najbliższej GODZINA (HH:MM) czasu kontenera.
sekundy_do_godziny() {
    gg=${GODZINA%%:*}; mm=${GODZINA##*:}
    cel=$(( $(echo "$gg" | sed 's/^0*//; s/^$/0/') * 3600 + $(echo "$mm" | sed 's/^0*//; s/^$/0/') * 60 ))
    h=$(date +%H | sed 's/^0*//; s/^$/0/'); m=$(date +%M | sed 's/^0*//; s/^$/0/'); s=$(date +%S | sed 's/^0*//; s/^$/0/')
    teraz=$((h * 3600 + m * 60 + s))
    r=$(( (cel - teraz + 86400) % 86400 ))
    [ "$r" -eq 0 ] && r=86400
    echo "$r"
}

if [ "$1" = "--teraz" ]; then
    kopia; exit $?
fi

if [ -z "$(find "$KATALOG" -maxdepth 1 -name 'baza-*.dump' -mmin -1440 2>/dev/null)" ]; then
    log "brak kopii młodszej niż 24 h, robię od razu"
    kopia
fi
while true; do
    s=$(sekundy_do_godziny)
    log "następna kopia za ${s} s (o $GODZINA)"
    sleep "$s"
    kopia
done
