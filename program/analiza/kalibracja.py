"""Wczytywanie kalibracji: profil akwizycji i mapa flat-field.

Układ katalogu kalibracji (zmienna ANALIZA_KALIBRACJA):
    <kalibracja>/profiles/<profile_id>.json
    <kalibracja>/flatfield/<flatfield_id>/flatfield.npz   (tablica "gain")
"""
from __future__ import annotations

import hashlib
import io
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from scipy import ndimage as ndi


class BladKalibracji(ValueError):
    """Brak lub niespójność kalibracji; komunikat po polsku."""


@dataclass(frozen=True)
class Kalibracja:
    profil: dict
    profil_sha256: str
    profile_id: str
    flatfield_id: str
    flatfield_sha256: str
    um_na_px: float
    wzmocnienie_male: np.ndarray  # float32 (H/8, W/8, 3)

    def mapa_wzmocnien(self, wysokosc: int, szerokosc: int, wycinek=None) -> np.ndarray:
        """Mapa wzmocnień w pełnej rozdzielczości (wysokosc, szerokosc, 3).

        wycinek=(y0, x0, y1, x1) zwraca ten fragment pełnego kadru.
        """
        g = self.wzmocnienie_male
        pelna = ndi.zoom(g, (wysokosc / g.shape[0], szerokosc / g.shape[1], 1), order=1)
        pelna = pelna[:wysokosc, :szerokosc].astype(np.float32, copy=False)
        if wycinek is None:
            return pelna
        y0, x0, y1, x1 = wycinek
        if not (0 <= y0 < y1 <= pelna.shape[0] and 0 <= x0 < x1 <= pelna.shape[1]):
            raise BladKalibracji(f"Wycinek {tuple(wycinek)} poza kadrem {wysokosc}x{szerokosc}")
        return pelna[y0:y1, x0:x1]

    def naloz_flatfield(self, obraz: np.ndarray, wycinek=None, rozmiar_kadru=None) -> np.ndarray:
        """Nakłada flat-field na obraz uint8 (H, W, 3): cały kadr albo wycinek.

        Rozmiar pełnego kadru (wysokość, szerokość) bierze z profilu
        (`resolution` = [szerokość, wysokość]) lub z `rozmiar_kadru`.
        """
        if wycinek is None:
            wysokosc, szerokosc = obraz.shape[:2]
            g = self.mapa_wzmocnien(wysokosc, szerokosc)
        else:
            if rozmiar_kadru is None:
                res = self.profil.get("resolution")
                if not res or len(res) != 2:
                    raise BladKalibracji(
                        f"Profil {self.profile_id} nie ma pola resolution, "
                        "a podano wycinek bez rozmiar_kadru"
                    )
                rozmiar_kadru = (int(res[1]), int(res[0]))
            g = self.mapa_wzmocnien(*rozmiar_kadru, wycinek=wycinek)
            if g.shape[:2] != obraz.shape[:2]:
                raise BladKalibracji(
                    f"Wycinek {tuple(wycinek)} ma rozmiar {g.shape[:2]}, "
                    f"a obraz {obraz.shape[:2]}"
                )
        return np.clip(obraz.astype(np.float32) * g, 0, 255).astype(np.uint8)


def wczytaj_kalibracje(katalog: Path, akwizycja: dict) -> Kalibracja:
    """Wybiera profil po `_profile_id` z metadanych akwizycji i wczytuje mapę flat-field."""
    katalog = Path(katalog)
    profile_id = (akwizycja or {}).get("_profile_id")
    if not profile_id or not isinstance(profile_id, str):
        raise BladKalibracji("W metadanych akwizycji brak _profile_id")
    if "/" in profile_id or "\\" in profile_id or profile_id.startswith("."):
        raise BladKalibracji(f"Niepoprawny _profile_id: {profile_id!r}")

    sciezka = katalog / "profiles" / f"{profile_id}.json"
    if not sciezka.is_file():
        raise BladKalibracji(f"Brak profilu {profile_id} w {katalog / 'profiles'}")
    surowe = sciezka.read_bytes()
    suma = hashlib.sha256(surowe).hexdigest()
    oczekiwana = akwizycja.get("_profile_sha256")
    if oczekiwana and oczekiwana != suma:
        raise BladKalibracji(
            f"Profil {profile_id} różni się między stacją a serwerem "
            f"(sha256 stacji {oczekiwana}, serwera {suma})"
        )
    try:
        profil = json.loads(surowe)
    except ValueError as e:
        raise BladKalibracji(f"Profil {profile_id} nie jest poprawnym JSON: {e}") from e

    kal = profil.get("calibration") or {}
    flatfield_id = kal.get("flatfield_id")
    if not flatfield_id:
        raise BladKalibracji(f"Profil {profile_id} nie ma calibration.flatfield_id")
    skala = kal.get("scale_um_per_px")
    if not isinstance(skala, (int, float)) or isinstance(skala, bool) or skala <= 0:
        raise BladKalibracji(f"Profil {profile_id} nie ma calibration.scale_um_per_px")
    if "/" in flatfield_id or "\\" in flatfield_id or flatfield_id.startswith("."):
        raise BladKalibracji(f"Niepoprawny flatfield_id: {flatfield_id!r}")

    mapa = katalog / "flatfield" / flatfield_id / "flatfield.npz"
    if not mapa.is_file():
        raise BladKalibracji(f"Brak mapy flat-field {flatfield_id} ({mapa})")
    try:
        surowa_mapa = mapa.read_bytes()
        with np.load(io.BytesIO(surowa_mapa)) as npz:
            gain = np.asarray(npz["gain"], dtype=np.float32)
    except (KeyError, ValueError, OSError) as e:
        raise BladKalibracji(f"Mapa flat-field {flatfield_id} jest nieczytelna: {e}") from e
    if gain.ndim != 3 or gain.shape[2] != 3:
        raise BladKalibracji(f"Mapa flat-field {flatfield_id} ma zły kształt {gain.shape}")
    suma_mapy = hashlib.sha256(surowa_mapa).hexdigest()

    return Kalibracja(
        profil=profil,
        profil_sha256=suma,
        profile_id=profile_id,
        flatfield_id=flatfield_id,
        flatfield_sha256=suma_mapy,
        um_na_px=float(skala),
        wzmocnienie_male=gain,
    )
