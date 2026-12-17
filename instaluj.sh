#!/usr/bin/env bash
# Instalacja i aktualizacja serwera analizy GrainControl na Linuksie (Ubuntu/Debian, karta NVIDIA):
#   ./instaluj.sh
# Można uruchomić ponownie: hasło bazy, wyniki i zdjęcia zostają. W WSL woła go instaluj.ps1.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
krok() { echo; echo "== $*"; }
blad() { echo "BŁĄD: $*" >&2; exit 1; }

SUDO=sudo; [ "$(id -u)" = 0 ] && SUDO=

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

krok "Ustawienia"
if [ ! -f .env ]; then
  (umask 077; printf 'COMPOSE_PROJECT_NAME=%s\nPOSTGRES_PASSWORD=%s\nARCHIWUM=%s\nPANEL_PORT=%s\nSTACJA_ADRES=%s\nSTACJA_PORT=%s\n' \
    "${PROJEKT:-graincontrol}" "$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')" "${ARCHIWUM:-$HOME/graincontrol-archiwum}" \
    "${PANEL_PORT:-8000}" "${STACJA_ADRES:-0.0.0.0}" "${STACJA_PORT:-8010}" > .env)
  echo "utworzono .env z losowym hasłem bazy"
else
  echo ".env istnieje, zostawiam"
fi
wart() { sed -n "s/^$1=//p" .env; }
ARCHIWUM="$(wart ARCHIWUM)"; PANEL_PORT="$(wart PANEL_PORT)"; STACJA_PORT="$(wart STACJA_PORT)"
mkdir -p "$ARCHIWUM"
# Kontenery piszą jako użytkownik 1000.
[ "$(stat -c %u "$ARCHIWUM")" = 1000 ] || $SUDO chown 1000:1000 "$ARCHIWUM"

krok "Buduję program (za pierwszym razem pobiera kilka GB, trwa to dłużej)"
$DOCKER compose build || blad "budowanie nieudane. Sprawdź internet i miejsce na dysku, potem uruchom ponownie; dokończy od miejsca, w którym przerwało."

krok "Uruchamiam"
$DOCKER compose up -d || blad "nie udało się uruchomić, powód jest wyżej."
for _ in $(seq 90); do
  ZDROWIE="$(curl -sf "http://127.0.0.1:$STACJA_PORT/health" || true)"
  [ -n "$ZDROWIE" ] && break; sleep 2
done
[ -n "${ZDROWIE:-}" ] || blad "serwer nie odpowiada. Logi: docker compose logs analiza"
grep -q '"baza":"ok"' <<<"$ZDROWIE" || blad "serwer działa, ale baza nie: $ZDROWIE"
grep -q '"dostepne":true' <<<"$ZDROWIE" || blad "serwer nie widzi karty: $ZDROWIE"

krok "Próbne liczenie na karcie"
# /health mówi tylko, że karta jest. Zbyt nowa karta bywa widoczna, a PyTorch nie umie na niej liczyć.
$DOCKER compose exec -T analiza python -c "
import torch
x = torch.rand(1, 3, 64, 64, device='cuda')
torch.nn.Conv2d(3, 8, 3).cuda()(x).sum().item()
print(torch.cuda.get_device_name(0), '- ok, PyTorch', torch.__version__)" \
  || blad "karta jest widoczna, ale nie da się na niej liczyć. Wyślij ten tekst do serwisu."

echo
echo "Gotowe."
echo "Panel z wynikami (na tym komputerze): http://graindashboard.localhost:$PANEL_PORT"
if [ "$(wart STACJA_ADRES)" = 0.0.0.0 ]; then
  echo "Na kostce wpisz (koło zębate > Serwer) jeden z adresów tego komputera:"
  for ip in $(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p') ; do
    [ "$STACJA_PORT" = 8010 ] && echo "  $ip" || echo "  $ip:$STACJA_PORT"
  done
fi
