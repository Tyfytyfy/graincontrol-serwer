// Formatowanie po polsku: przecinek dziesiętny, spacja nierozdzielająca w tysiącach, czas polski.
const STREFA = 'Europe/Warsaw'
const NBSP = ' '

export function liczba(x, miejsca = 2) {
  if (x === null || x === undefined || Number.isNaN(x)) return '—'
  const [calk, ulamek] = Math.abs(x).toFixed(miejsca).split('.')
  const grupy = calk.replace(/\B(?=(\d{3})+(?!\d))/g, NBSP)
  return (x < 0 ? '−' : '') + grupy + (ulamek ? ',' + ulamek : '')
}

export const calkowita = (x) => liczba(x, 0)

const FMT_DATA_CZAS = new Intl.DateTimeFormat('pl-PL', { timeZone: STREFA, day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' })
const FMT_DZIEN = new Intl.DateTimeFormat('pl-PL', { timeZone: STREFA, day: '2-digit', month: '2-digit' })
const FMT_DZIEN_GODZ = new Intl.DateTimeFormat('pl-PL', { timeZone: STREFA, day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })

export const czas = (iso) => (iso ? FMT_DATA_CZAS.format(new Date(iso)).replace(',', '') : '—')
export const dzien = (ms) => FMT_DZIEN.format(new Date(ms))
export const dzienGodzina = (ms) => FMT_DZIEN_GODZ.format(new Date(ms)).replace(',', '')

const WERDYKTY = { nieoceniony: 'bez oceny', akceptowalna: 'dobra', nieakceptowalna: 'zła' }
export const werdykt = (w) => WERDYKTY[w] ?? w ?? '—'

/** Tworzy element: el('td', {class: 'x'}, 'tekst' | węzeł ...). Tekst zawsze jako textContent. */
export function el(nazwa, atrybuty = {}, ...dzieci) {
  const e = document.createElement(nazwa)
  for (const [k, v] of Object.entries(atrybuty)) if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v === true ? '' : v)
  for (const d of dzieci.flat()) if (d !== null && d !== undefined) e.append(d)
  return e
}
