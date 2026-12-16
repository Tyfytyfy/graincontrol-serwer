#!/usr/bin/env bash
# Instalacja i aktualizacja serwera analizy GrainControl na Linuksie (Ubuntu/Debian, karta NVIDIA):
#   ./instaluj.sh
# Można uruchomić ponownie: hasło bazy, wyniki i zdjęcia zostają. W WSL woła go instaluj.ps1.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
krok() { echo; echo "== $*"; }
blad() { echo "BŁĄD: $*" >&2; exit 1; }

SUDO=sudo; [ "$(id -u)" = 0 ] && SUDO=
OBRAZ="${OBRAZ:-$(cat OBRAZ)}"

krok "Karta NVIDIA"
nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader \
  || blad "nie widać karty NVIDIA. Zainstaluj sterownik (Ubuntu: sudo ubuntu-drivers install), uruchom komputer ponownie i powtórz."

krok "Docker"
if ! command -v docker >/dev/null; then
  command -v apt-get >/dev/null || blad "automatyczna instalacja działa na Ubuntu i Debianie. Zainstaluj Dockera i NVIDIA Container Toolkit ręcznie, potem powtórz."
  curl -fsSL https://get.docker.com | $SUDO sh
fi
$SUDO systemctl enable --now docker 2>/dev/null || true
DOCKER=docker; docker info >/dev/null 2>&1 || DOCKER="$SUDO docker"
$DOCKER info >/dev/null 2>&1 || blad "Docker nie działa."
$DOCKER compose version >/dev/null 2>&1 || blad "brak 'docker compose' (pakiet docker-compose-plugin)."

krok "Obsługa karty w Dockerze"
karta_w_dockerze() { [[ "$($DOCKER info 2>/dev/null)" =~ Runtimes:[^$'\n']*nvidia ]]; }
if ! karta_w_dockerze; then
  command -v apt-get >/dev/null || blad "zainstaluj NVIDIA Container Toolkit ręcznie, potem powtórz."
  if ! command -v nvidia-ctk >/dev/null; then
    $SUDO apt-get update && $SUDO apt-get install -y curl gnupg
    curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
      | $SUDO gpg --dearmor --yes -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
    curl -fsSL https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
      | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
      | $SUDO tee /etc/apt/sources.list.d/nvidia-container-toolkit.list >/dev/null
    $SUDO apt-get update && $SUDO apt-get install -y nvidia-container-toolkit
  fi
  $SUDO nvidia-ctk runtime configure --runtime=docker
  $SUDO systemctl restart docker
  karta_w_dockerze || blad "Docker nie widzi karty."
fi
echo "ok"

krok "Program ($OBRAZ, ok. 4,5 GB, pobiera się raz)"
if $DOCKER image inspect "$OBRAZ" >/dev/null 2>&1; then
  echo "już pobrany"
elif ! $DOCKER pull "$OBRAZ"; then
  echo "Jeśli powyżej jest 'denied' lub 'unauthorized', potrzebny jest token od GrainControl."
  TOKEN="${GRAINCONTROL_TOKEN:-}"
  [ -n "$TOKEN" ] || read -rsp "Wklej token (nie będzie widoczny) i naciśnij Enter: " TOKEN; echo
  [ -n "$TOKEN" ] || blad "bez tokenu nie da się pobrać programu."
  printf '%s' "$TOKEN" | $DOCKER login ghcr.io -u graincontrol --password-stdin || blad "token jest nieprawidłowy albo wygasł."
  pobrano=0; $DOCKER pull "$OBRAZ" && pobrano=1
  $DOCKER logout ghcr.io >/dev/null      # token nie zostaje na tym komputerze
  [ "$pobrano" = 1 ] || blad "pobieranie nieudane. Sprawdź internet i uruchom ponownie; dokończy od pobranych części."
fi

krok "Ustawienia"
ustaw() { if grep -q "^$1=" .env; then sed -i "s|^$1=.*|$1=$2|" .env; else echo "$1=$2" >> .env; fi; }
if [ ! -f .env ]; then
  (umask 077; printf 'COMPOSE_PROJECT_NAME=%s\nPOSTGRES_PASSWORD=%s\nARCHIWUM=%s\nPANEL_PORT=%s\nSTACJA_ADRES=%s\nSTACJA_PORT=%s\n' \
    "${PROJEKT:-graincontrol}" "$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')" "${ARCHIWUM:-$HOME/graincontrol-archiwum}" \
    "${PANEL_PORT:-8000}" "${STACJA_ADRES:-0.0.0.0}" "${STACJA_PORT:-8010}" > .env)
  echo "utworzono .env z losowym hasłem bazy"
else
  echo ".env istnieje, zostawiam"
fi
ustaw ANALIZA_OBRAZ "$OBRAZ"
wart() { sed -n "s/^$1=//p" .env; }
ARCHIWUM="$(wart ARCHIWUM)"; PANEL_PORT="$(wart PANEL_PORT)"; STACJA_PORT="$(wart STACJA_PORT)"
mkdir -p "$ARCHIWUM"
# Kontenery piszą jako użytkownik 1000.
[ "$(stat -c %u "$ARCHIWUM")" = 1000 ] || $SUDO chown 1000:1000 "$ARCHIWUM"

krok "Uruchamiam"
$DOCKER compose up -d
for _ in $(seq 90); do
  ZDROWIE="$(curl -sf "http://127.0.0.1:$STACJA_PORT/health" || true)"
  [ -n "$ZDROWIE" ] && break; sleep 2
done
[ -n "${ZDROWIE:-}" ] || blad "serwer nie odpowiada. Logi: docker compose logs analiza"
grep -q '"baza":"ok"' <<<"$ZDROWIE" || blad "serwer działa, ale baza nie: $ZDROWIE"
grep -q '"dostepne":true' <<<"$ZDROWIE" || blad "serwer nie widzi karty: $ZDROWIE"

echo
echo "Gotowe."
echo "Panel z wynikami (na tym komputerze): http://graindashboard.localhost:$PANEL_PORT"
if [ "$(wart STACJA_ADRES)" = 0.0.0.0 ]; then
  echo "Na kostce wpisz (koło zębate > Serwer) jeden z adresów tego komputera:"
  for ip in $(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p') ; do
    [ "$STACJA_PORT" = 8010 ] && echo "  $ip" || echo "  $ip:$STACJA_PORT"
  done
fi
