# GrainControl - instalacja i aktualizacja serwera analizy na Windows 10/11 z karta NVIDIA.
# PowerShell jako administrator, na koncie, na ktorym serwer bedzie dzialal:
#   irm https://raw.githubusercontent.com/Tyfytyfy/graincontrol-serwer/main/instaluj.ps1 | iex
# Mozna uruchomic ponownie: wyniki i zdjecia zostaja. (Tekst bez polskich liter: PowerShell 5.1 psuje je.)
& {
$ErrorActionPreference = 'Stop'
$repo = 'https://github.com/Tyfytyfy/graincontrol-serwer.git'
$distro = 'Ubuntu-24.04'
$port = 8010        # widoczny w sieci, dla kostki
$portWsl = 8011     # ten sam serwer po stronie WSL
$env:WSL_UTF8 = '1'
function Krok($t) { Write-Host "`n== $t" -ForegroundColor Cyan }
# W poleceniach bez cudzyslowow: PowerShell 5.1 gubi je przy wywolaniu programow.
function W-Ubuntu([string]$polecenie) { & wsl.exe -d $distro -u root -e bash -lc $polecenie }

$ja = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
if (-not $ja.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Uruchom PowerShell jako administrator (prawy przycisk na menu Start, Terminal (administrator)).'
}
if ([Environment]::OSVersion.Version.Build -lt 19041) { throw 'Potrzebny Windows 10 w wersji 2004 lub nowszy.' }

Krok 'Karta NVIDIA'
if (-not (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue)) {
    throw 'Brak sterownika NVIDIA. Zainstaluj go ze strony nvidia.com i uruchom skrypt ponownie.'
}
& nvidia-smi.exe --query-gpu=name,driver_version,memory.total --format=csv,noheader

Krok 'Linux w Windowsie (WSL, Ubuntu)'
$ErrorActionPreference = 'Continue'     # wsl.exe pisze ostrzezenia na stderr
W-Ubuntu 'true' *> $null
if ($LASTEXITCODE -ne 0) {
    & wsl.exe --install -d $distro --no-launch
    W-Ubuntu 'true' *> $null
    if ($LASTEXITCODE -ne 0) {
        Write-Host "`nUruchom komputer ponownie i wklej to samo polecenie jeszcze raz." -ForegroundColor Yellow
        Write-Host "Jesli to juz po restarcie: otworz raz '$distro' z menu Start, zaloz uzytkownika i powtorz." -ForegroundColor Yellow
        return
    }
}
if ((W-Ubuntu 'ps -p 1 -o comm=') -ne 'systemd') {
    W-Ubuntu 'grep -q ^systemd=true /etc/wsl.conf 2>/dev/null || { echo; echo [boot]; echo systemd=true; } >> /etc/wsl.conf'
    & wsl.exe --terminate $distro
    if ((W-Ubuntu 'ps -p 1 -o comm=') -ne 'systemd') { throw 'Nie udalo sie wlaczyc systemd w WSL. Wykonaj: wsl --update, potem powtorz.' }
}
Write-Host 'ok'

Krok 'Start razem z Windowsem'
# Bez dzialajacego programu Windows po chwili wylacza WSL razem z serwerem.
$akcja = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -Command `"wsl.exe -d $distro -u root -- sleep infinity`""
$start = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$opcje = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'GrainControl serwer' -Action $akcja -Trigger $start -Settings $opcje -Force | Out-Null
Start-ScheduledTask -TaskName 'GrainControl serwer'
Write-Host 'ok'

Krok 'Serwer'
W-Ubuntu "command -v git >/dev/null || (apt-get update && apt-get install -y git); if [ -d /opt/graincontrol-serwer/.git ]; then git -C /opt/graincontrol-serwer pull --ff-only; else git clone $repo /opt/graincontrol-serwer; fi"
if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie pobrac skryptow z GitHuba. Sprawdz internet.' }
W-Ubuntu "cd /opt/graincontrol-serwer && ARCHIWUM=/opt/graincontrol-archiwum STACJA_ADRES=127.0.0.1 STACJA_PORT=$portWsl ./instaluj.sh"
if ($LASTEXITCODE -ne 0) { throw 'Instalacja serwera nie powiodla sie, powod jest wyzej.' }

Krok 'Dostep dla kostki'
& netsh.exe interface portproxy set v4tov4 listenaddress=0.0.0.0 listenport=$port connectaddress=127.0.0.1 connectport=$portWsl | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Nie udalo sie otworzyc portu dla kostki.' }
Remove-NetFirewallRule -DisplayName 'GrainControl kostka' -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName 'GrainControl kostka' -Direction Inbound -Action Allow -Protocol TCP -LocalPort $port -RemoteAddress LocalSubnet | Out-Null
$pulpit = [Environment]::GetFolderPath('Desktop')
Set-Content -Path (Join-Path $pulpit 'GrainDashboard.url') -Value "[InternetShortcut]`r`nURL=http://graindashboard.localhost:8000" -Encoding ASCII

# Ikona do recznego wlaczenia serwera, np. gdy ktos zamknal WSL. Mozna klikac, gdy serwer juz dziala.
$uruchom = @'
@echo off
title GrainControl
echo Uruchamiam serwer GrainControl, to moze potrwac kilka minut...
powershell.exe -NoProfile -Command "Start-Process wsl.exe -ArgumentList '-d DISTRO -u root -- sleep infinity' -WindowStyle Hidden"
set /a proba=0
:start
wsl.exe -d DISTRO -u root --cd /opt/graincontrol-serwer -e docker compose up -d >nul 2>&1
if not errorlevel 1 goto czekaj
set /a proba+=1
if %proba% geq 12 goto blad
ping -n 6 127.0.0.1 >nul
goto start
:czekaj
set /a proba=0
:zdrowie
curl.exe -s -f -m 5 -o nul http://127.0.0.1:8000/health
if not errorlevel 1 goto gotowe
set /a proba+=1
if %proba% geq 60 goto blad
ping -n 4 127.0.0.1 >nul
goto zdrowie
:gotowe
echo Serwer dziala.
start "" http://graindashboard.localhost:8000
exit /b 0
:blad
echo.
echo Serwer sie nie uruchomil. Powod:
wsl.exe -d DISTRO -u root --cd /opt/graincontrol-serwer -e docker compose up -d
wsl.exe -d DISTRO -u root --cd /opt/graincontrol-serwer -e docker compose ps
echo.
echo Zrob zdjecie tego okna i wyslij do serwisu.
pause
'@
$katalog = Join-Path $env:LOCALAPPDATA 'GrainControl'
New-Item -ItemType Directory -Force -Path $katalog | Out-Null
$plik = Join-Path $katalog 'uruchom.cmd'
[IO.File]::WriteAllText($plik, (($uruchom -replace 'DISTRO', $distro) -replace "`r?`n", "`r`n"), [Text.Encoding]::ASCII)
$skrot = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $pulpit 'Uruchom GrainControl.lnk'))
$skrot.TargetPath = $plik
$skrot.IconLocation = "$env:SystemRoot\System32\shell32.dll,137"
$skrot.Save()

Write-Host "`nGotowe." -ForegroundColor Green
Write-Host 'Panel z wynikami: ikona GrainDashboard na pulpicie albo http://graindashboard.localhost:8000'
Write-Host 'Gdyby serwer nie dzialal: ikona Uruchom GrainControl na pulpicie.'
Write-Host 'Na kostce wpisz (kolo zebate > Serwer) adres tego komputera:'
Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } | ForEach-Object { Write-Host "  $($_.IPv4Address.IPAddress)   ($($_.InterfaceAlias))" }
}
