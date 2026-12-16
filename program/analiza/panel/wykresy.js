// Wykresy SVG rysowane własnym kodem, w skali, z opisanymi osiami i podpowiedzią przy najechaniu.
import { calkowita, czas, dzien, dzienGodzina, el, liczba } from './format.js'

const NS = 'http://www.w3.org/2000/svg'
const svg = (nazwa, atrybuty = {}, ...dzieci) => {
  const e = document.createElementNS(NS, nazwa)
  for (const [k, v] of Object.entries(atrybuty)) e.setAttribute(k, v)
  for (const d of dzieci.flat()) if (d !== null && d !== undefined) e.append(d)
  return e
}
const tekst = (x, y, napis, klasa, extra = {}) => {
  const t = svg('text', { x, y, class: klasa, ...extra })
  t.textContent = napis
  return t
}

/** Ładne wartości na osi: krok 1, 2, 5 × 10^n, obejmujące [min, max]. */
export function podzialka(min, max, ile = 5) {
  if (max === min) { min -= 1; max += 1 }
  const surowy = (max - min) / ile
  const rzad = 10 ** Math.floor(Math.log10(surowy))
  const krok = [1, 2, 5, 10].map((m) => m * rzad).find((k) => k >= surowy)
  const od = Math.floor(min / krok) * krok
  const wartosci = []
  for (let v = od; v <= max + krok * 1e-9; v += krok) wartosci.push(+v.toFixed(10))
  if (wartosci[wartosci.length - 1] < max) wartosci.push(+(wartosci[wartosci.length - 1] + krok).toFixed(10))
  return wartosci
}

/** Wspólna rama: osie, siatka, etykiety. Zwraca {gora, x, y, wnetrze}. */
function rama(szer, wys, xTiki, yTiki, opis) {
  const m = { l: 54, r: 14, t: 12, b: 44 }
  const w = szer - m.l - m.r
  const h = wys - m.t - m.b
  const kor = svg('svg', { class: opis.klasa, width: szer, height: wys, viewBox: `0 0 ${szer} ${wys}`, role: 'img', 'aria-label': opis.tytul })
  kor.append(svg('title', {}, opis.tytul))
  const px = (v) => m.l + ((v - xTiki.min) / (xTiki.max - xTiki.min)) * w
  const py = (v) => m.t + h - ((v - yTiki.min) / (yTiki.max - yTiki.min)) * h
  for (const v of yTiki.wartosci) {
    kor.append(svg('line', { x1: m.l, x2: m.l + w, y1: py(v), y2: py(v), class: 'siatka' }))
    kor.append(tekst(m.l - 8, py(v) + 4, opis.formatY(v), 'etykieta', { 'text-anchor': 'end' }))
  }
  kor.append(svg('line', { x1: m.l, x2: m.l + w, y1: m.t + h, y2: m.t + h, class: 'os' }))
  for (const v of xTiki.wartosci) {
    kor.append(svg('line', { x1: px(v), x2: px(v), y1: m.t + h, y2: m.t + h + 4, class: 'os' }))
    kor.append(tekst(px(v), m.t + h + 17, opis.formatX(v), 'etykieta', { 'text-anchor': 'middle' }))
  }
  kor.append(tekst(m.l + w / 2, wys - 5, opis.osX, 'nazwa-osi', { 'text-anchor': 'middle' }))
  const oy = tekst(0, 0, opis.osY, 'nazwa-osi', { 'text-anchor': 'middle', transform: `translate(13 ${m.t + h / 2}) rotate(-90)` })
  kor.append(oy)
  return { kor, px, py, m, w, h }
}

/** Opakowanie z podpowiedzią (jeden element na wykres, pozycjonowany względem opakowania). */
function opakowanie(szer) {
  const pole = el('div', { class: 'wykres-pole' })
  const podp = el('div', { class: 'podpowiedz', role: 'status', hidden: true })
  pole.append(podp)
  const pokaz = (x, y, linie) => {
    podp.replaceChildren(...linie.map((l, i) => el(i ? 'span' : 'strong', {}, l)))
    podp.hidden = false
    const s = podp.offsetWidth
    podp.style.left = `${Math.max(4, Math.min(x - s / 2, szer - s - 4))}px`
    podp.style.top = `${Math.max(0, y - podp.offsetHeight - 10)}px`
  }
  return { pole, pokaz, ukryj: () => { podp.hidden = true } }
}

/** Histogram: słupki z koszyków (`od`, `do`, `liczba`); domyślnie średnice w mm, oś Y liczba ziaren. */
export function histogram(koszyki, szer, opis = {}) {
  const { tytul = 'Histogram średnic ziaren', osX = 'Średnica [mm]', jednostka = 'mm', miejsca = 1, wys = 300, klasa = 'histogram' } = opis
  const { pole, pokaz, ukryj } = opakowanie(szer)
  const od = koszyki[0].od
  const do_ = koszyki[koszyki.length - 1].do
  const maks = Math.max(...koszyki.map((k) => k.liczba))
  const yT = { wartosci: podzialka(0, maks, 5) }
  yT.min = 0
  yT.max = yT.wartosci[yT.wartosci.length - 1]
  const xW = podzialka(od, do_, Math.max(3, Math.min(10, Math.floor(szer / 70))))
  const xT = { wartosci: xW.filter((v) => v >= od - 1e-9 && v <= do_ + 1e-9), min: od, max: do_ }
  const r = rama(szer, wys, xT, yT, { klasa, tytul, osX, osY: 'Liczba ziaren', formatX: (v) => liczba(v, miejsca), formatY: calkowita })
  for (const k of koszyki) {
    const x = r.px(k.od)
    const szerSlupka = Math.max(1, r.px(k.do) - x - 1)
    const y = r.py(k.liczba)
    const s = svg('rect', { class: 'slupek', x, y, width: szerSlupka, height: r.m.t + r.h - y, tabindex: 0 })
    const pokazSlupek = () => pokaz(x + szerSlupka / 2, y, [`${liczba(k.od, miejsca)}–${liczba(k.do, miejsca)}${jednostka ? ' ' + jednostka : ''}`, `${calkowita(k.liczba)} ziaren`])
    s.addEventListener('mouseenter', pokazSlupek)
    s.addEventListener('focus', pokazSlupek)
    s.addEventListener('mouseleave', ukryj)
    s.addEventListener('blur', ukryj)
    r.kor.append(s)
  }
  pole.prepend(r.kor)
  return pole
}

/** Wykres liniowy w czasie: punkty {t (ms), v}. Najechanie wybiera najbliższy punkt w poziomie. */
export function liniowy(punkty, szer, { klasa, tytul, osY, jednostka, miejsca, kolor }) {
  const { pole, pokaz, ukryj } = opakowanie(szer)
  const t0 = punkty[0].t
  const t1 = punkty[punkty.length - 1].t === t0 ? t0 + 3_600_000 : punkty[punkty.length - 1].t
  const wartosci = punkty.map((p) => p.v)
  const yW = podzialka(Math.min(...wartosci), Math.max(...wartosci), 4)
  const yT = { wartosci: yW, min: yW[0], max: yW[yW.length - 1] }
  const liczbaTikow = Math.max(2, Math.min(7, Math.floor(szer / 90)))
  const xW = Array.from({ length: liczbaTikow }, (_, i) => t0 + ((t1 - t0) * i) / (liczbaTikow - 1))
  const krotki = t1 - t0 < 3 * 86_400_000
  const r = rama(szer, 240, { wartosci: xW, min: t0, max: t1 }, yT, {
    klasa: `wykres ${klasa}`, tytul, osX: 'Czas przyjęcia (czas polski)', osY, formatX: krotki ? dzienGodzina : dzien,
    formatY: (v) => liczba(v, miejsca),
  })
  const sciezka = punkty.map((p, i) => `${i ? 'L' : 'M'}${r.px(p.t).toFixed(1)} ${r.py(p.v).toFixed(1)}`).join(' ')
  r.kor.append(svg('path', { d: sciezka, class: `linia ${kolor}` }))
  const kola = punkty.map((p) => {
    const k = svg('circle', { class: `punkt ${kolor}`, cx: r.px(p.t), cy: r.py(p.v), r: 3.5 })
    r.kor.append(k)
    return k
  })
  let aktywny = -1
  const wybierz = (i) => {
    if (i === aktywny) return
    kola[aktywny]?.classList.remove('aktywny')
    aktywny = i
    kola[i].classList.add('aktywny')
    pokaz(r.px(punkty[i].t), r.py(punkty[i].v), [czas(new Date(punkty[i].t).toISOString()), `${liczba(punkty[i].v, miejsca)} ${jednostka}`])
  }
  r.kor.addEventListener('pointermove', (e) => {
    const x = e.clientX - r.kor.getBoundingClientRect().left
    let najlepszy = 0
    punkty.forEach((p, i) => { if (Math.abs(r.px(p.t) - x) < Math.abs(r.px(punkty[najlepszy].t) - x)) najlepszy = i })
    wybierz(najlepszy)
  })
  r.kor.addEventListener('pointerleave', () => { kola[aktywny]?.classList.remove('aktywny'); aktywny = -1; ukryj() })
  pole.prepend(r.kor)
  return pole
}

/** Słupki dzienne za ostatnie `dni` dni (puste dni jako zera): `wpisy` = [{dzien: 'RRRR-MM-DD', liczba}]. */
export function slupkiDzienne(wpisy, szer, dni = 30) {
  const { pole, pokaz, ukryj } = opakowanie(szer)
  const liczby = new Map(wpisy.map((w) => [w.dzien, w.liczba]))
  const dzisiaj = new Date()
  const kolejne = Array.from({ length: dni }, (_, i) => {
    const d = new Date(dzisiaj.getFullYear(), dzisiaj.getMonth(), dzisiaj.getDate() - (dni - 1 - i))
    const klucz = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
    return { klucz, etykieta: `${klucz.slice(8)}.${klucz.slice(5, 7)}`, liczba: liczby.get(klucz) ?? 0 }
  })
  const yW = podzialka(0, Math.max(4, ...kolejne.map((k) => k.liczba)), 4)
  const yT = { wartosci: yW, min: 0, max: yW[yW.length - 1] }
  const co = Math.max(1, Math.ceil(dni / Math.max(2, Math.floor(szer / 70))))
  const xT = { wartosci: kolejne.map((_, i) => i + 0.5).filter((_, i) => (dni - 1 - i) % co === 0), min: 0, max: dni }
  const r = rama(szer, 220, xT, yT, {
    klasa: 'wykres dziennie', tytul: 'Próbki dziennie', osX: 'Dzień', osY: 'Próbki',
    formatX: (v) => kolejne[Math.floor(v)].etykieta, formatY: calkowita,
  })
  kolejne.forEach((k, i) => {
    if (!k.liczba) return
    const x = r.px(i) + 1
    const szerSlupka = Math.max(1, r.px(i + 1) - r.px(i) - 2)
    const y = r.py(k.liczba)
    const s = svg('rect', { class: 'slupek', x, y, width: szerSlupka, height: r.m.t + r.h - y, tabindex: 0 })
    const pokazSlupek = () => pokaz(x + szerSlupka / 2, y, [k.etykieta, `${calkowita(k.liczba)} próbek`])
    s.addEventListener('mouseenter', pokazSlupek)
    s.addEventListener('focus', pokazSlupek)
    s.addEventListener('mouseleave', ukryj)
    s.addEventListener('blur', ukryj)
    r.kor.append(s)
  })
  pole.prepend(r.kor)
  return pole
}
