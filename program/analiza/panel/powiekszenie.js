// Duże zdjęcie na całym ekranie: kółko myszy przybliża w miejscu kursora, przeciąganie przesuwa.
import { el } from './format.js'

const KROK = 1.25
const NAJWIEKSZE = 12      // 1 piksel zdjęcia = 12 pikseli ekranu

/** `adresy`: {zdjecie, obrys}; `kolka`: zwraca <svg> z kółkami albo null, gdy nie są policzone. */
export function powieksz({ adresy, obrysy = true, kolka = null, kolkaWidoczne = false, tytul }) {
  const zObrysem = el('img', { src: adresy.obrys, alt: 'Zdjęcie z obrysami ziaren', draggable: 'false' })
  const czyste = el('img', { src: adresy.zdjecie, alt: 'Zdjęcie bez obrysów', draggable: 'false' })
  const scena = el('div', { class: 'scena' }, czyste, zObrysem)
  const svg = kolka?.()
  if (svg) scena.append(svg)
  const okno = el('div', { class: 'okno-zdjecia' }, scena)
  const skalaOpis = el('output', { class: 'skala' })
  const czekaj = el('p', { class: 'wczytywanie' }, 'Wczytywanie zdjęcia…')
  okno.append(czekaj)
  let [x, y, skala, szer, wys] = [0, 0, 1, 0, 0]

  const dopasowana = () => Math.min(okno.clientWidth / szer, okno.clientHeight / wys)
  // Zdjęcie mniejsze od okna stoi na środku, większe nie może z niego uciec.
  const granica = (poz, rozmiar, pole) => (rozmiar <= pole ? (pole - rozmiar) / 2 : Math.min(0, Math.max(pole - rozmiar, poz)))
  const rysuj = () => {
    x = granica(x, szer * skala, okno.clientWidth)
    y = granica(y, wys * skala, okno.clientHeight)
    scena.style.transform = `translate(${x}px, ${y}px) scale(${skala})`
    scena.classList.toggle('piksele', skala >= 3)
    skalaOpis.textContent = `${Math.round(skala * 100)}%`
  }
  const przybliz = (razy, px = okno.clientWidth / 2, py = okno.clientHeight / 2) => {
    if (!szer) return
    const nowa = Math.min(NAJWIEKSZE, Math.max(dopasowana(), skala * razy))
    x = px - ((px - x) * nowa) / skala
    y = py - ((py - y) * nowa) / skala
    skala = nowa
    rysuj()
  }
  const dopasuj = () => { if (szer) { skala = dopasowana(); x = y = 0; rysuj() } }
  const gotowe = (e) => {
    if (szer) return
    ;[szer, wys] = [e.target.naturalWidth, e.target.naturalHeight]
    scena.style.width = `${szer}px`
    scena.style.height = `${wys}px`
    czekaj.remove()
    dopasuj()
  }
  for (const img of [zObrysem, czyste]) {
    img.addEventListener('load', gotowe)
    img.addEventListener('error', () => { if (!szer) czekaj.textContent = 'Nie udało się wczytać zdjęcia.' })
  }

  const przelacznik = (nazwa, wlaczony, zmiana) => {
    const pole = el('input', { type: 'checkbox' })
    pole.checked = wlaczony
    pole.addEventListener('change', () => zmiana(pole.checked))
    zmiana(wlaczony)
    return el('label', {}, pole, nazwa)
  }
  const przycisk = (napis, opis, akcja) => {
    const b = el('button', { type: 'button', class: 'przycisk', 'aria-label': opis }, napis)
    b.addEventListener('click', akcja)
    return b
  }
  const dialog = el('dialog', { class: 'powiekszenie', 'aria-label': tytul },
    el('div', { class: 'pasek-zdjecia' }, el('strong', {}, tytul),
      przelacznik('Obrysy ziaren', obrysy, (w) => { zObrysem.style.visibility = w ? '' : 'hidden' }),
      svg ? przelacznik('Inny kolor', kolkaWidoczne, (w) => { svg.style.visibility = w ? '' : 'hidden' }) : null,
      el('span', { class: 'odstep' }),
      przycisk('−', 'Oddal', () => przybliz(1 / KROK)), skalaOpis, przycisk('+', 'Przybliż', () => przybliz(KROK)),
      przycisk('Całe zdjęcie', 'Całe zdjęcie', dopasuj), przycisk('Zamknij', 'Zamknij', () => dialog.close())),
    okno)

  okno.addEventListener('wheel', (e) => {
    e.preventDefault()
    const r = okno.getBoundingClientRect()
    przybliz(Math.exp(-Math.max(-100, Math.min(100, e.deltaY)) * 0.0022), e.clientX - r.left, e.clientY - r.top)
  }, { passive: false })
  okno.addEventListener('dblclick', (e) => {
    const r = okno.getBoundingClientRect()
    przybliz(2, e.clientX - r.left, e.clientY - r.top)
  })
  let chwyt = null
  okno.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return
    chwyt = { px: e.clientX - x, py: e.clientY - y }
    okno.setPointerCapture(e.pointerId)
    okno.classList.add('przesuwanie')
  })
  okno.addEventListener('pointermove', (e) => { if (chwyt) { x = e.clientX - chwyt.px; y = e.clientY - chwyt.py; rysuj() } })
  const pusc = () => { chwyt = null; okno.classList.remove('przesuwanie') }
  okno.addEventListener('pointerup', pusc)
  okno.addEventListener('pointercancel', pusc)
  dialog.addEventListener('keydown', (e) => {
    const ruch = { ArrowLeft: [80, 0], ArrowRight: [-80, 0], ArrowUp: [0, 80], ArrowDown: [0, -80] }[e.key]
    if (e.key === '+' || e.key === '=') przybliz(KROK)
    else if (e.key === '-') przybliz(1 / KROK)
    else if (e.key === '0') dopasuj()
    else if (ruch) { x += ruch[0]; y += ruch[1]; rysuj() } else return
    e.preventDefault()
  })
  const rozmiar = new ResizeObserver(() => { if (szer) { skala = Math.max(skala, dopasowana()); rysuj() } })
  rozmiar.observe(okno)
  const zamknij = () => dialog.close()
  window.addEventListener('hashchange', zamknij)       // „wstecz” w przeglądarce zmienia widok pod spodem
  dialog.addEventListener('close', () => { rozmiar.disconnect(); window.removeEventListener('hashchange', zamknij); dialog.remove() })
  document.body.append(dialog)
  dialog.showModal()
}
