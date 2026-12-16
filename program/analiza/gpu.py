"""Raport o GPU do /health: brak karty to informacja, nie awaria.

Karty nie pytamy przez PyTorcha: `torch.cuda.*` w procesie serwera tworzy kontekst CUDA i trzyma
setki MB VRAM, a karta (8 GB) jest dzielona z podprocesem cellpose. Zamiast tego `nvidia-smi`,
a udany odczyt zapamiętujemy (karta się nie zmienia w trakcie życia kontenera).
"""
from __future__ import annotations

import shutil
import subprocess

LIMIT_CZASU_S = 5
_zapamietany: dict | None = None


def _odczytaj() -> dict | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        wynik = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=LIMIT_CZASU_S, check=False)
    except (subprocess.TimeoutExpired, OSError):
        return None
    wiersze = wynik.stdout.strip().splitlines()
    if wynik.returncode != 0 or not wiersze:
        return None
    nazwa, _, pamiec = wiersze[0].rpartition(",")
    nazwa = nazwa.strip()
    if not nazwa:                       # brak przecinka: sama nazwa
        nazwa, pamiec = pamiec.strip(), ""
    raport = {"dostepne": True, "nazwa": nazwa, "zrodlo": "nvidia-smi"}
    cyfry = pamiec.strip().split()
    if len(cyfry) == 2 and cyfry[0].isdigit() and cyfry[1] == "MiB":
        raport["pamiec_mib"] = int(cyfry[0])
    return raport


def raport_gpu() -> dict:
    global _zapamietany
    if _zapamietany is None:
        _zapamietany = _odczytaj()
    if _zapamietany is not None:
        return dict(_zapamietany)
    return {"dostepne": False, "nazwa": None, "zrodlo": None}
