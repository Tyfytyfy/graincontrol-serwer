"""Tor pomiaru ziaren (profil P4): flat-field → wyrownaj_tlo → foreground_map → cellpose →
odrzuc_tlo → uzupelnij → (karta wzorcowa) → średnice.

Przeniesione 1:1 z działającego skryptu z 12.11.2026
(`kalibracja_kostka2/2026-11-12_T177/pomiary/pomiar_P4.py`, `mapa_lokalna.py: wyrownaj_tlo`,
`benchmark_cellpose/benchmark.py: foreground_map, outline`) — ten sam wynik.

Podproces (wywołuje go API):
    python -m analiza.pomiar <katalog_pomiaru> [--kalibracja <dir>]
Czyta `<katalog>/zdjecie.png` i `<katalog>/metadane.json` (pole `akwizycja`), zapisuje atomowo
`ziarna.parquet`, `podglad.jpg`, `obrys.jpg`, `maska.npz` i na końcu `wynik.json`.
Kod wyjścia: 0 sukces, 2 błąd kalibracji, 1 inny błąd; przy błędzie na stderr jeden wiersz JSON
`{"blad": "..."}` (ostrzeżenia Pythona wyłączone; API i tak powinno czytać ostatni wiersz).

cellpose, torch, scikit-image, OpenCV, pyarrow i Pillow są importowane leniwie (są tylko w
obrazie gpu), więc `import analiza.pomiar` działa bez nich.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi

from analiza.kalibracja import BladKalibracji, Kalibracja, wczytaj_kalibracje

WERSJA_POTOKU = "tor-P4-2"   # 2: barwa ziaren (L*a*b*, ΔE) w ziarna.parquet; segmentacja bez zmian
MODEL = "cpsam"
SREDNICA_ZIARNA_MM = 1.42          # → D = 23 px przy 61,63 µm/px (P4)
ROZGRZEWKA_PX = 1024               # rozgrzewka modelu na wycinku seg[:1024, :1024], wynik pomijany
ODRZUC_TLO_KOLOR = 15
UZUPELNIJ_PROG = 10
UZUPELNIJ_POLE = (200, 2500)
UZUPELNIJ_ZWARTOSC = 0.85
MARGINES_KARTY_PX = 30             # ROI karty w profilu są wcięte o 30 px
TOLERANCJA_L_KARTY = 15            # |L* bieli − expected.white_patch_L| ≤ 15 → karta w kadrze
SZEROKOSC_PODGLADU = 1352
JAKOSC_JPG = 85

# sRGB D65 — macierz i punkt bieli wg IEC 61966-2-1 (jak acquisition/qc/imageStats.py)
_M_RGB_TO_XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                          [0.2126729, 0.7151522, 0.0721750],
                          [0.0193339, 0.1191920, 0.9503041]], dtype=np.float32)
_WHITE_D65 = np.array([0.95047, 1.00000, 1.08883], dtype=np.float32)


@dataclass
class Pomiar:
    wynik: dict              # pola wynik.json
    etykiety: np.ndarray     # int32 (H, W), 0 = tło; identyfikatory jak w `ziarna["id"]`
    ziarna: dict             # kolumny ziarna.parquet → tablice numpy
    obraz: np.ndarray        # zdjęcie po flat-field, uint8 (H, W, 3)


# --------------------------------------------------------------------------- #
# Funkcje toru — kopie 1:1 ze skryptów (nie zmieniać bez nowej WERSJA_POTOKU)
# --------------------------------------------------------------------------- #

def wyrownaj_tlo(im: np.ndarray, siatka: int = 16, sigma: float = 6.0) -> np.ndarray:
    """Prowizoryczny flat-field z samego zdjęcia: pole jasności tła z pikseli płyty (niebieskich),
    wygładzone splotem znormalizowanym; obraz dzielony przez to pole. (mapa_lokalna.py)"""
    a = im.astype(np.float32)
    tlo = (a[..., 2] - np.maximum(a[..., 0], a[..., 1])) > 20
    m = tlo[::siatka, ::siatka].astype(np.float32)
    pole = np.empty((m.shape[0], m.shape[1], 3), np.float32)
    for k in range(3):
        s = a[::siatka, ::siatka, k] * m
        pole[..., k] = ndi.gaussian_filter(s, sigma) / np.maximum(ndi.gaussian_filter(m, sigma), 1e-3)
    pole = ndi.zoom(pole, (a.shape[0] / pole.shape[0], a.shape[1] / pole.shape[1], 1), order=1)[: a.shape[0], : a.shape[1]]
    cel = np.median(pole.reshape(-1, 3), 0)
    return np.clip(a * (cel / np.maximum(pole, 1)), 0, 255).astype(np.uint8)


def foreground_map(im):
    """Mapa pierwszego planu (dystans od koloru tła) — kamienie jasne na czarnym. (benchmark.py)"""
    R, G, B = im[..., 0].astype(np.int16), im[..., 1].astype(np.int16), im[..., 2].astype(np.int16)
    stone = ~((B - np.maximum(R, G)) > 25)
    bg = np.median(im[~stone].reshape(-1, 3), 0)
    d = np.sqrt(((im.astype(np.float32) - bg) ** 2).sum(2))
    d = np.clip(d / max(d.max(), 1e-6) * 255, 0, 255).astype(np.uint8)
    return np.stack([d] * 3, -1)


def outline(img, lab, color=(0, 255, 0), thick=2):
    """Pełny, zamknięty obrys każdego ziarna (obie strony granicy), pogrubiony. (benchmark.py)"""
    import cv2
    edge = ((lab != np.roll(lab, 1, 0)) | (lab != np.roll(lab, -1, 0)) |
            (lab != np.roll(lab, 1, 1)) | (lab != np.roll(lab, -1, 1))) & (lab > 0)
    edge = cv2.dilate(edge.astype(np.uint8), np.ones((thick + 1, thick + 1), np.uint8)) > 0
    vis = img.copy()
    vis[edge] = color
    return vis


def uzupelnij(seg: np.ndarray, m: np.ndarray, prog: float = UZUPELNIJ_PROG, pole=UZUPELNIJ_POLE,
              zwartosc: float = UZUPELNIJ_ZWARTOSC) -> tuple[np.ndarray, int]:
    """Ziarna o słabym kontraście (blade, szare, rozmyte), których cellpose nie uznał. Ziarno odróżnia
    od płyty KOLOR, nie jasność (blade ziarno bywa ciemniejsze od płyty), więc kryterium to niebieskość
    (B - max(R, G)) niższa od tła o >= 2*prog, przy jasności nie niższej od tła o więcej niż prog
    (odrzuca szum w ciemnych rogach). Do tego: pole 200–2500 px (>= ok. 1 mm), zwartość >= 0,85,
    osobno od ziaren cellpose (inaczej to przerwy w skupiskach), nie ucięte krawędzią kadru."""
    from skimage.measure import regionprops
    s = seg.astype(np.float32); jas = s.mean(2); nieb = s[..., 2] - np.maximum(s[..., 0], s[..., 1])
    tj, tb = np.median(jas[m == 0]), np.median(nieb[m == 0])
    obok = ndi.binary_dilation(m > 0, iterations=4)
    ob = ndi.binary_opening((nieb < tb - 2 * prog) & (jas > tj - prog), iterations=2) & (m == 0)
    ob = ndi.binary_fill_holes(ob)
    cc, n = ndi.label(ob); nowy = m.max() + 1; dodane = 0
    for r in regionprops(cc):
        if pole[0] <= r.area <= pole[1] and r.solidity >= zwartosc:
            if obok[cc == r.label].mean() > 0.1:
                continue                                     # styka się z ziarnem — przerwa w skupisku
            y0, x0, y1, x1 = r.bbox
            if y0 == 0 or x0 == 0 or y1 == m.shape[0] or x1 == m.shape[1]:
                continue                                     # ucięte krawędzią kadru — nie mierzymy
            m[cc == r.label] = nowy; nowy += 1; dodane += 1
    return m, dodane


def odrzuc_tlo(seg: np.ndarray, m: np.ndarray, kolor: float = ODRZUC_TLO_KOLOR) -> tuple[np.ndarray, int]:
    """Usuwa segmenty, które kolorem nie różnią się od płyty: cellpose potrafi „wykryć” drobny żwirek
    w fakturze pustej płyty przy brzegach kadru (flat-field mocno je rozjaśnia). Kryterium to sam
    kolor (niebieskość), jasność nie rozdziela — artefakty bywają jaśniejsze od płyty."""
    s = seg.astype(np.float32); jas = s.mean(2); nieb = s[..., 2] - np.maximum(s[..., 0], s[..., 1])
    tj, tb = np.median(jas[m == 0]), np.median(nieb[m == 0])
    ids = np.unique(m[m > 0])
    if not len(ids):
        return m, 0
    kb = tb - ndi.mean(nieb, m, ids)
    zle = ids[kb < kolor]
    m[np.isin(m, zle)] = 0
    return m, len(zle)


# --------------------------------------------------------------------------- #
# Karta wzorcowa, statystyki
# --------------------------------------------------------------------------- #

def srednica_px(um_na_px: float) -> int:
    """Średnica ziarna dla cellpose w pikselach (z profilu, nie stała)."""
    return round(SREDNICA_ZIARNA_MM * 1000 / um_na_px)


def srgb_na_lab(rgb: np.ndarray) -> np.ndarray:
    """(..., 3) uint8 0–255 → (..., 3) float32 L*a*b* (kopia srgb_to_lab z imageStats.py)."""
    values = np.asarray(rgb, dtype=np.float32) / 255.0
    linear = np.where(values <= 0.04045, values / 12.92, ((values + 0.055) / 1.055) ** 2.4)
    xyz = linear @ _M_RGB_TO_XYZ.T / _WHITE_D65
    delta = 6.0 / 29.0
    f = np.where(xyz > delta ** 3, np.cbrt(xyz), xyz / (3 * delta * delta) + 4.0 / 29.0)
    return np.stack([116.0 * f[..., 1] - 16.0,
                     500.0 * (f[..., 0] - f[..., 1]),
                     200.0 * (f[..., 1] - f[..., 2])], axis=-1)


def _roi(profil: dict, nazwa: str):
    for p in profil.get("reference_patches") or []:
        if p.get("name") == nazwa and p.get("roi") and len(p["roi"]) == 4:
            return [int(v) for v in p["roi"]]
    return None


def obszar_karty(profil: dict):
    """Prostokąt (y0, x0, y1, x1) w pełnym kadrze obejmujący ROI white i grey (ROI = [x, y, w, h])
    powiększony o MARGINES_KARTY_PX z każdej strony; None, gdy profil nie ma tych ROI."""
    roi = [r for r in (_roi(profil, "white"), _roi(profil, "grey")) if r]
    if not roi:
        return None
    k = MARGINES_KARTY_PX
    return (min(r[1] for r in roi) - k, min(r[0] for r in roi) - k,
            max(r[1] + r[3] for r in roi) + k, max(r[0] + r[2] for r in roi) + k)


def karta_w_kadrze(surowe: np.ndarray, profil: dict, wycinek=None) -> bool:
    """Czy karta leży tam, gdzie mówi profil: mediana L* pola `white` na SUROWYM zdjęciu w granicach
    ±TOLERANCJA_L_KARTY od `expected.white_patch_L`. Pole bieli niecałe w obrazie → False."""
    roi = _roi(profil, "white")
    oczekiwane = (profil.get("expected") or {}).get("white_patch_L")
    if roi is None or not isinstance(oczekiwane, (int, float)):
        return False
    oy, ox = (wycinek[0], wycinek[1]) if wycinek is not None else (0, 0)
    x, y, w, h = roi
    y0, x0, y1, x1 = y - oy, x - ox, y + h - oy, x + w - ox
    if y0 < 0 or x0 < 0 or y1 > surowe.shape[0] or x1 > surowe.shape[1] or y0 >= y1 or x0 >= x1:
        return False
    l_bieli = float(np.median(srgb_na_lab(surowe[y0:y1, x0:x1])[..., 0]))
    return abs(l_bieli - oczekiwane) <= TOLERANCJA_L_KARTY


def pomin_na_karcie(m: np.ndarray, obszar) -> tuple[np.ndarray, int]:
    """Zeruje ziarna ze środkiem w obszarze (y0, x0, y1, x1) — granice włącznie, jak w skrypcie."""
    ids = np.unique(m[m > 0])
    if not len(ids) or obszar is None:
        return m, 0
    c = np.array(ndi.center_of_mass(np.ones_like(m), m, ids))
    y0, x0, y1, x1 = obszar
    na_karcie = ids[(c[:, 1] >= x0) & (c[:, 1] <= x1) & (c[:, 0] >= y0) & (c[:, 0] <= y1)]
    m[np.isin(m, na_karcie)] = 0
    return m, int(len(na_karcie))


def podsumuj(m: np.ndarray, um_na_px: float) -> dict:
    """Średnica koła o tym samym polu (mm): liczba, mediana, P10, P90; pole ziaren w mm²."""
    ids, area = np.unique(m[m > 0], return_counts=True)
    if not len(ids):
        return {"liczba_ziaren": 0, "mediana_mm": None, "p10_mm": None, "p90_mm": None,
                "pole_ziaren_mm2": 0.0}
    d_mm = np.sqrt(area * 4 / np.pi) * um_na_px / 1000
    return {
        "liczba_ziaren": int(len(ids)),
        "mediana_mm": round(float(np.median(d_mm)), 3),
        "p10_mm": round(float(np.percentile(d_mm, 10)), 3),
        "p90_mm": round(float(np.percentile(d_mm, 90)), 3),
        "pole_ziaren_mm2": round(float(area.sum()) * (um_na_px / 1000) ** 2, 1),
    }


def barwy_ziaren(obraz: np.ndarray, m: np.ndarray, ids: np.ndarray) -> dict:
    """Średni kolor ziarna w L*a*b* (z obrazu po flat-field) i ΔE76 od mediany ziaren tej próbki.

    Liczone tylko na pikselach ziaren, żeby nie przeliczać całego kadru na L*a*b*.
    """
    if not len(ids):
        pusta = np.zeros(0, np.float32)
        return {"l": pusta, "a": pusta, "b": pusta, "delta_e": pusta}
    maska = m > 0
    etykiety = m[maska]
    lab = srgb_na_lab(obraz[maska])
    ile = np.bincount(etykiety, minlength=int(ids.max()) + 1)[ids]
    srednie = [np.bincount(etykiety, weights=lab[:, k], minlength=int(ids.max()) + 1)[ids] / ile for k in range(3)]
    l, a, b = (np.asarray(x, np.float32) for x in srednie)
    mediana = np.array([np.median(l), np.median(a), np.median(b)], np.float32)
    delta_e = np.sqrt((l - mediana[0]) ** 2 + (a - mediana[1]) ** 2 + (b - mediana[2]) ** 2).astype(np.float32)
    return {"l": l, "a": a, "b": b, "delta_e": delta_e}


def _tabela_ziaren(seg: np.ndarray, m: np.ndarray, um_na_px: float, obraz: np.ndarray | None = None) -> dict:
    ids, area = np.unique(m[m > 0], return_counts=True)
    s = seg.astype(np.float32); jas = s.mean(2); nieb = s[..., 2] - np.maximum(s[..., 0], s[..., 1])
    if len(ids):
        c = np.array(ndi.center_of_mass(np.ones_like(m), m, ids))
        jasnosc, niebieskosc = ndi.mean(jas, m, ids), ndi.mean(nieb, m, ids)
    else:
        c = np.zeros((0, 2)); jasnosc = niebieskosc = np.zeros(0)
    return {
        "id": ids.astype(np.int32),
        "cy": c[:, 0].astype(np.float32),
        "cx": c[:, 1].astype(np.float32),
        "pole_px": area.astype(np.int32),
        "srednica_mm": (np.sqrt(area * 4 / np.pi) * um_na_px / 1000).astype(np.float32),
        "jasnosc": np.asarray(jasnosc, np.float32),
        "niebieskosc": np.asarray(niebieskosc, np.float32),
        # Barwa z obrazu po flat-field (bez wyrównania tła, które zmienia kolor).
        **barwy_ziaren(seg if obraz is None else obraz, m, ids),
    }


def _parametry(d: int) -> dict:
    return {
        "srednica_px": d,
        "srednica_ziarna_mm": SREDNICA_ZIARNA_MM,
        "cellprob_threshold": 0.0,          # domyślne wartości eval() cellpose 4.1.1
        "flow_threshold": 0.4,
        "min_size": 15,
        "rozgrzewka_px": ROZGRZEWKA_PX,
        "wyrownaj_tlo": {"siatka": 16, "sigma": 6.0, "prog_niebieskosci_tla": 20},
        "foreground_map_prog_tla": 25,
        "odrzuc_tlo_kolor": ODRZUC_TLO_KOLOR,
        "uzupelnij_prog": UZUPELNIJ_PROG,
        "uzupelnij_pole_px": list(UZUPELNIJ_POLE),
        "uzupelnij_zwartosc": UZUPELNIJ_ZWARTOSC,
        "margines_karty_px": MARGINES_KARTY_PX,
        "tolerancja_l_karty": TOLERANCJA_L_KARTY,
    }


# --------------------------------------------------------------------------- #
# Tor
# --------------------------------------------------------------------------- #

def wczytaj_model():
    """CellposeModel (cpsam) na GPU, gdy jest dostępne."""
    import torch
    from cellpose import models
    return models.CellposeModel(gpu=torch.cuda.is_available())


def wersja_cellpose() -> str | None:
    from importlib.metadata import PackageNotFoundError, version
    try:
        return version("cellpose")
    except PackageNotFoundError:
        return None


def zmierz(obraz: np.ndarray, kalibracja: Kalibracja, wycinek=None, model=None) -> Pomiar:
    """Pełny tor na surowym zdjęciu uint8 (H, W, 3).

    wycinek=(y0, x0, y1, x1): obraz jest tym fragmentem pełnego kadru z profilu (flat-field i karta
    liczone we współrzędnych pełnego kadru). Współrzędne w wyniku (`cy`, `cx`, etykiety) są
    względem `obraz`.
    """
    t0 = time.time()
    if obraz.ndim != 3 or obraz.shape[2] != 3 or obraz.dtype != np.uint8:
        raise ValueError(f"Oczekiwano obrazu uint8 (H, W, 3), jest {obraz.dtype} {obraz.shape}")
    im = kalibracja.naloz_flatfield(obraz, wycinek=wycinek)
    # Segmentacja potrzebuje równego koloru TŁA, flat-field wyrównuje OŚWIETLENIE.
    seg = wyrownaj_tlo(im)
    d = srednica_px(kalibracja.um_na_px)
    if model is None:
        model = wczytaj_model()
    model.eval(foreground_map(seg[:ROZGRZEWKA_PX, :ROZGRZEWKA_PX]), diameter=d)
    m = model.eval(foreground_map(seg), diameter=d)[0]
    m, odrzucone = odrzuc_tlo(seg, m)
    m, uzupelnione = uzupelnij(seg, m)
    karta = karta_w_kadrze(obraz, kalibracja.profil, wycinek=wycinek)
    pominiete = 0
    if karta:
        obszar = obszar_karty(kalibracja.profil)
        if obszar is not None and wycinek is not None:
            obszar = (obszar[0] - wycinek[0], obszar[1] - wycinek[1],
                      obszar[2] - wycinek[0], obszar[3] - wycinek[1])
        m, pominiete = pomin_na_karcie(m, obszar)
    m = m.astype(np.int32)
    wynik = podsumuj(m, kalibracja.um_na_px)
    wynik.update({
        "odrzucone_tlo": int(odrzucone),
        "uzupelnione": int(uzupelnione),
        "pominiete_na_karcie": int(pominiete),
        "karta_w_kadrze": bool(karta),
        "czas_analizy_s": round(time.time() - t0, 1),
        "profil_id": kalibracja.profile_id,
        "profil_sha256": kalibracja.profil_sha256,
        "flatfield_id": kalibracja.flatfield_id,
        "flatfield_sha256": kalibracja.flatfield_sha256,
        "um_na_px": kalibracja.um_na_px,
        "wersja_potoku": WERSJA_POTOKU,
        "wersja_cellpose": wersja_cellpose(),
        "model": MODEL,
        "parametry": _parametry(d),
    })
    return Pomiar(wynik=wynik, etykiety=m, ziarna=_tabela_ziaren(seg, m, kalibracja.um_na_px, obraz=im), obraz=im)


# --------------------------------------------------------------------------- #
# Zapis i podproces
# --------------------------------------------------------------------------- #

def _jpg(obraz: np.ndarray, szerokosc=None) -> bytes:
    from PIL import Image
    im = Image.fromarray(obraz)
    if szerokosc is not None:
        im = im.resize((szerokosc, max(1, round(im.height * szerokosc / im.width))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=JAKOSC_JPG)
    return buf.getvalue()


def _parquet(ziarna: dict) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq
    buf = io.BytesIO()
    pq.write_table(pa.table(ziarna), buf)
    return buf.getvalue()


def _npz(etykiety: np.ndarray) -> bytes:
    buf = io.BytesIO()
    np.savez_compressed(buf, etykiety=etykiety.astype(np.int32))
    return buf.getvalue()


def zapisz(katalog: Path, p: Pomiar) -> None:
    """Zapis atomowy: wszystkie pliki najpierw jako tymczasowe, potem os.replace; wynik.json ostatni."""
    katalog = Path(katalog)
    pliki = {
        "ziarna.parquet": _parquet(p.ziarna),
        "podglad.jpg": _jpg(p.obraz, SZEROKOSC_PODGLADU),
        "obrys.jpg": _jpg(outline(p.obraz, p.etykiety)),
        "maska.npz": _npz(p.etykiety),
        "wynik.json": json.dumps(p.wynik, indent=2, ensure_ascii=False).encode("utf-8"),
    }
    tymczasowe = {}
    try:
        for nazwa, dane in pliki.items():
            tmp = katalog / f".{nazwa}.{os.getpid()}.tmp"
            with open(tmp, "wb") as f:
                f.write(dane)
                f.flush()
                os.fsync(f.fileno())
            tymczasowe[nazwa] = tmp
        for nazwa, tmp in tymczasowe.items():   # kolejność słownika: wynik.json na końcu
            os.replace(tmp, katalog / nazwa)
    finally:
        for tmp in tymczasowe.values():
            if tmp.exists():
                tmp.unlink()


def _wczytaj_zdjecie(sciezka: Path) -> np.ndarray:
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = None
    with Image.open(sciezka) as im:
        return np.array(im.convert("RGB"))


def uruchom(katalog: Path, katalog_kalibracji) -> dict:
    katalog = Path(katalog)
    if not katalog_kalibracji:
        raise BladKalibracji("Nie podano katalogu kalibracji (--kalibracja ani ANALIZA_KALIBRACJA)")
    meta = json.loads((katalog / "metadane.json").read_text(encoding="utf-8"))
    kalibracja = wczytaj_kalibracje(Path(katalog_kalibracji), meta.get("akwizycja") or {})
    obraz = _wczytaj_zdjecie(katalog / "zdjecie.png")
    res = kalibracja.profil.get("resolution")
    if res and len(res) == 2 and (obraz.shape[1], obraz.shape[0]) != (int(res[0]), int(res[1])):
        raise BladKalibracji(
            f"Zdjęcie {obraz.shape[1]}×{obraz.shape[0]} nie pasuje do profilu "
            f"{kalibracja.profile_id}, który wymaga {int(res[0])}×{int(res[1])}"
        )
    p = zmierz(obraz, kalibracja)
    zapisz(katalog, p)
    return p.wynik


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m analiza.pomiar", description="Pomiar ziaren jednego zdjęcia")
    ap.add_argument("katalog", type=Path, help="katalog pomiaru z zdjecie.png i metadane.json")
    ap.add_argument("--kalibracja", default=os.environ.get("ANALIZA_KALIBRACJA"),
                    help="katalog kalibracji (domyślnie ANALIZA_KALIBRACJA)")
    a = ap.parse_args(argv)
    # Ostrzeżenia torch/cellpose (np. o rzadkich tensorach) zaśmiecałyby stderr, którego ostatni
    # wiersz czyta API.
    warnings.simplefilter("ignore")
    try:
        uruchom(a.katalog, a.kalibracja)
    except BladKalibracji as e:
        print(json.dumps({"blad": str(e)}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 2
    except Exception as e:  # noqa: BLE001 — każdy inny błąd to kod 1 z komunikatem dla API
        print(json.dumps({"blad": f"{type(e).__name__}: {e}"}, ensure_ascii=False), file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
