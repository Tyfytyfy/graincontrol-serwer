"""Kamienie innej barwy niż sąsiedzi — bez etykiet i bez modelu.

Barwa ziarna to mediana L*a*b* jego środka (przy brzegu prześwituje niebieska płyta), porównana z medianą
`SASIEDZI` najbliższych ziaren, więc nierówne światło w kadrze się skraca. `wynik` mówi, ile razy odchylenie
jest większe od typowego na tym zdjęciu; próg wybiera użytkownik suwakiem w panelu, dlatego zapisywani są
wszyscy kandydaci od `PROG_MIN`. Osobno szukane są ciemne kamienie, których cellpose nie obrysował.

Wynik liczony jest raz z `zdjecie.png` i `maska.npz`, potem czytany z `inne_barwy.json` obok maski.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi
from scipy.spatial import cKDTree

from analiza.pomiar import _wczytaj_zdjecie, srgb_na_lab

log = logging.getLogger("analiza.inne_barwy")

WERSJA = 1
PLIK = "inne_barwy.json"
PROG_MIN = 3.0              # poniżej kandydatami są już zwykłe kamienie
SASIEDZI = 80
MIN_ZIAREN = 20             # mniej ziaren: nie ma z czym porównać
BRZEG_PX = 8                # ziarna ucięte brzegiem kadru
MIN_SRODEK_PX = 12
# Dolna granica typowego rozrzutu: na bardzo jednolitym zdjęciu szum nie może udawać innej barwy.
MIN_ROZRZUT = np.array([1.0, 0.3, 0.8])
# Bardzo ciemne, brązowe: jedyny rodzaj, którego było więcej w próbkach „brzydkich” (sesje z 13 i 21.08.2026).
CIEMNY_DL, CIEMNY_DA = -12.0, 0.9
# Ciemny kamień bez obrysu: nie niebieski jak płyta i wyraźnie ciemniejszy oraz cieplejszy od sąsiadów.
BEZ_OBRYSU_B, BEZ_OBRYSU_DL, BEZ_OBRYSU_DA, BEZ_OBRYSU_POLE = -9.0, -12.0, 1.0, 60

_blokada = threading.Lock()     # jedno liczenie naraz: kilka sekund i kilkaset MB na zdjęcie


def _srodki(m: np.ndarray) -> np.ndarray:
    """Etykiety tylko w środku ziaren (odległość od brzegu > 35% największej w ziarnie)."""
    wnetrze = (m > 0) & (ndi.minimum_filter(m, 3) == ndi.maximum_filter(m, 3))
    odl = ndi.distance_transform_edt(wnetrze)
    najw = np.zeros(int(m.max()) + 1)
    np.maximum.at(najw, m[wnetrze], odl[wnetrze])
    return np.where(wnetrze & (odl > 0.35 * najw[m]), m, 0)


def _mediany(wartosci: np.ndarray, grupy: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Mediana każdej kolumny w grupach: (numery grup, liczności, mediany)."""
    numery, odwrot, ile = np.unique(grupy, return_inverse=True, return_counts=True)
    start = np.concatenate([[0], np.cumsum(ile)[:-1]])
    wynik = np.empty((len(numery), wartosci.shape[1]), np.float32)
    for k in range(wartosci.shape[1]):
        w = wartosci[np.lexsort((wartosci[:, k], odwrot)), k]
        wynik[:, k] = (w[start + (ile - 1) // 2] + w[start + ile // 2]) / 2
    return numery, ile, wynik


def znajdz(obraz: np.ndarray, m: np.ndarray) -> dict:
    """obraz: RGB uint8 (H, W, 3), m: etykiety ziaren (H, W)."""
    if obraz.shape[:2] != m.shape:
        raise ValueError(f"Maska {m.shape} nie pasuje do zdjęcia {obraz.shape[:2]}")
    H, W = m.shape
    pusty = {"wersja": WERSJA, "szerokosc": W, "wysokosc": H, "ocenianych": 0, "prog_min": PROG_MIN, "kamienie": []}
    if m.max() == 0:
        return pusty
    s = _srodki(m)
    ids, ile, barwa = _mediany(srgb_na_lab(obraz[s > 0]), s[s > 0])
    pudla = ndi.find_objects(m)
    ok = ile >= MIN_SRODEK_PX
    for n, i in enumerate(ids):
        y, x = pudla[i - 1]
        ok[n] &= y.start >= BRZEG_PX and x.start >= BRZEG_PX and y.stop <= H - BRZEG_PX and x.stop <= W - BRZEG_PX
    ids, barwa = ids[ok], barwa[ok]
    if len(ids) < MIN_ZIAREN:
        return {**pusty, "ocenianych": int(len(ids))}
    srodki = np.array(ndi.center_of_mass(m > 0, m, ids))
    pole = np.bincount(m.ravel())[ids]
    drzewo = cKDTree(srodki)
    _, sasiedzi = drzewo.query(srodki, k=min(SASIEDZI + 1, len(ids)))
    d = barwa - np.median(barwa[sasiedzi[:, 1:]], axis=1)
    rozrzut = np.maximum(1.4826 * np.median(np.abs(d - np.median(d, axis=0)), axis=0), MIN_ROZRZUT)

    def kamien(id_, cy, cx, pole_px, dlab) -> dict | None:
        z = dlab / rozrzut
        wynik = max(float(np.hypot(max(z[1], 0), max(z[2], 0))), float(-z[0]))
        ciemny = bool(dlab[0] < CIEMNY_DL and dlab[1] > CIEMNY_DA)
        if wynik < PROG_MIN:
            return None
        return {"id": id_, "cx": round(float(cx), 1), "cy": round(float(cy), 1),
                "r": round(float(np.sqrt(pole_px / np.pi)), 1), "wynik": round(wynik, 2), "ciemny": ciemny,
                "dl": round(float(dlab[0]), 1), "da": round(float(dlab[1]), 1), "db": round(float(dlab[2]), 1)}

    kamienie = [kamien(int(ids[n]), *srodki[n], pole[n], d[n]) for n in range(len(ids))]

    # Ciemne kamienie bez obrysu (cellpose je pomija). Lab liczony tylko poza ziarnami.
    poza = m == 0
    lab = np.zeros((H, W, 3), np.float32)
    lab[poza] = srgb_na_lab(np.stack([ndi.gaussian_filter(obraz[..., k].astype(np.float32), 1.2)[poza]
                                      for k in range(3)], axis=-1))
    kolo = np.hypot(*np.mgrid[-2:3, -2:3]) <= 2.3
    plamy, n_plam = ndi.label(ndi.binary_opening(poza & (lab[..., 2] > BEZ_OBRYSU_B), kolo))
    if n_plam:
        numery, ile, barwy = _mediany(lab[plamy > 0], plamy[plamy > 0])
        pudla = ndi.find_objects(plamy)
        for n, i in enumerate(numery):
            y, x = pudla[i - 1]
            if ile[n] < BEZ_OBRYSU_POLE or y.start < BRZEG_PX or x.start < BRZEG_PX \
                    or y.stop > H - BRZEG_PX or x.stop > W - BRZEG_PX:
                continue
            yy, xx = np.nonzero(plamy[y, x] == i)
            cy, cx = yy.mean() + y.start, xx.mean() + x.start
            _, j = drzewo.query((cy, cx), k=min(SASIEDZI, len(ids)))
            dlab = barwy[n] - np.median(barwa[j], axis=0)
            if dlab[0] < BEZ_OBRYSU_DL and dlab[1] > BEZ_OBRYSU_DA:
                kamienie.append(kamien(None, cy, cx, ile[n], dlab))
    kamienie = sorted((k for k in kamienie if k), key=lambda k: -k["wynik"])
    return {**pusty, "ocenianych": int(len(ids)), "kamienie": kamienie}


def wczytaj_lub_policz(zdjecie: Path, katalog_analizy: Path) -> dict | None:
    """Wynik z pliku obok maski albo policzony teraz; None, gdy brak maski/zdjęcia lub pliki są uszkodzone."""
    plik, maska = katalog_analizy / PLIK, katalog_analizy / "maska.npz"

    def z_pliku():
        try:
            d = json.loads(plik.read_text(encoding="utf-8"))
            return d if d.get("wersja") == WERSJA else None
        except (OSError, ValueError, AttributeError):
            return None

    if (d := z_pliku()) is not None:
        return d
    if not maska.is_file() or not zdjecie.is_file():
        return None
    with _blokada:
        if (d := z_pliku()) is not None:      # policzył to ktoś, na kogo czekaliśmy
            return d
        try:
            with np.load(maska) as z:
                m = z["etykiety"].astype(np.int32)
            d = znajdz(_wczytaj_zdjecie(zdjecie), m)
        except Exception as exc:  # uszkodzony plik nie może zepsuć widoku pomiaru
            log.error("Nie policzono innych barw dla %s: %s", katalog_analizy, exc)
            return None
        tmp = katalog_analizy / f".{PLIK}.{os.getpid()}.tmp"
        try:
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, plik)
        except OSError as exc:                # archiwum tylko do odczytu: policzymy następnym razem
            log.warning("Nie zapisano %s: %s", plik, exc)
            tmp.unlink(missing_ok=True)
        return d
