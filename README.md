# GrainControl: serwer analizy

Instalator serwera, który liczy ziarna na zdjęciach z kostki, zapisuje wyniki i pokazuje je w panelu.
Instalator sam buduje program na serwerze. Za pierwszym razem pobiera kilka GB (PyTorch, model cellpose).

## Wymagania

- Komputer z kartą NVIDIA (min. 8 GB pamięci karty) i aktualnym sterownikiem NVIDIA
- Windows 10 (2004 lub nowszy) / Windows 11 albo Ubuntu / Debian
- Ok. 30 GB wolnego miejsca i ok. 25 MB na każdy pomiar
- Internet podczas instalacji
- Kostka i serwer w tej samej sieci, która pozwala urządzeniom łączyć się ze sobą (sieci dla gości często to blokują)

## Windows

1. Kliknij prawym przyciskiem menu Start i wybierz **Terminal (administrator)** albo **Windows PowerShell (administrator)**.
   Zrób to na koncie, na którym serwer będzie działał.
2. Wklej i naciśnij Enter:

   ```powershell
   irm https://raw.githubusercontent.com/Tyfytyfy/graincontrol-serwer/main/instaluj.ps1 | iex
   ```

3. Jeśli skrypt poprosi o ponowne uruchomienie komputera, zrób to i wklej to samo polecenie jeszcze raz.

Serwer startuje po zalogowaniu się do Windowsa. Po restarcie komputera trzeba się więc zalogować.
Gdyby nie działał, kliknij na pulpicie ikonę **Uruchom GrainControl**: włączy go i otworzy panel.

## Linux

```bash
git clone https://github.com/Tyfytyfy/graincontrol-serwer.git
cd graincontrol-serwer
./instaluj.sh
```

Skrypt sam instaluje Dockera i obsługę karty, jeśli ich brakuje. Serwer startuje razem z komputerem.
Jeśli działa zapora, wpuść port 8010 z sieci, w której jest kostka.

## Podłączenie kostki

1. Na końcu instalacji skrypt wypisuje adres komputera, np. `192.168.1.50`.
2. Na kostce: koło zębate → **Serwer** → wpisz ten adres → **SPRAWDŹ I ZAPISZ**.

Poproś administratora sieci o stały adres dla serwera. Gdy adres się zmieni, trzeba wpisać na kostce nowy;
zdjęcia poczekają w kolejce.

## Panel z wynikami

Na komputerze z serwerem: <http://graindashboard.localhost:8000> (w Windowsie także ikona GrainDashboard na pulpicie).

## Aktualizacja

Windows: wklej jeszcze raz polecenie instalacji. Linux: `git pull && ./instaluj.sh`.
Wyniki, zdjęcia i ustawienia zostają.

## Bezpieczeństwo i dane

- Z sieci dostępny jest tylko port 8010: sprawdzenie, czy serwer działa, i wysłanie zdjęcia. Port nie ma hasła, więc
  nie wystawiaj go do internetu. Panel nie ma logowania i działa tylko na komputerze z serwerem.
- Zdjęcia i kopie bazy (codziennie, 14 ostatnich): Linux `~/graincontrol-archiwum`, Windows `\\wsl$\Ubuntu-24.04\opt\graincontrol-archiwum`.
  Kopiuj ten katalog na inny dysk.
- Nie usuwaj pliku `.env` z katalogu instalatora: jest w nim hasło do bazy.

## Gdy coś nie działa

Analiza trwa zwykle ok. minuty. Jeśli dużo dłużej, zamknij na serwerze inne programy używające karty graficznej
(gry, przeglądarki, programy 3D): brakuje jej pamięci.

Polecenia wykonuje się w katalogu instalatora. W Windowsie wejdź do niego tak:
`wsl -d Ubuntu-24.04 -u root --cd /opt/graincontrol-serwer`

```bash
docker compose ps                  # czy wszystko działa
docker compose logs --tail 50 analiza
docker compose restart analiza
```
