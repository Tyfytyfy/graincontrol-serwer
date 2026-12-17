// Panel historii: menu po lewej, jedna strona, routing po `#` (widok i filtry w adresie, link odtwarza widok).
import { calkowita, czas, el, liczba, werdykt } from './format.js'
import { powieksz } from './powiekszenie.js'
import { histogram, liniowy, slupkiDzienne } from './wykresy.js'

const FILTRY = ['od', 'do', 'stacja', 'reczny', 'zrodlo', 'testowe', 'partia']
// Partię wybiera się z widoku „Partie”, nie z formularza.
const POLA_FORMULARZA = FILTRY.filter((k) => k !== 'partia')
const BEZ_PARTII = '_brak'
const API = '/api/v1'
const tresc = document.getElementById('tresc')
const formularz = document.getElementById('filtry')
const menu = document.getElementById('menu')
const pole = (nazwa) => document.getElementById(`filtr-${nazwa}`)
let numerZadania = 0

class BladPanelu extends Error {}

async function pobierz(sciezka) {
  let odp
  try {
    odp = await fetch(API + sciezka)
  } catch {
    throw new BladPanelu('Serwer nie odpowiada — spróbuj odświeżyć')
  }
  if (!odp.ok) {
    let szczegol = ''
    try { szczegol = (await odp.json()).detail } catch { /* odpowiedź bez JSON-a */ }
    throw new BladPanelu(typeof szczegol === 'string' && szczegol ? szczegol : `Serwer zwrócił błąd (${odp.status}) — spróbuj odświeżyć`)
  }
  return odp.json()
}

// --- adres ------------------------------------------------------------------- //

const stan = () => new URLSearchParams(location.hash.replace(/^#/, ''))

/** Adres widoku: widok + filtry (+ dodatkowe, które nadpisują; pusty napis usuwa). */
function zapytanie(parametry, dodatkowe = {}) {
  const q = new URLSearchParams()
  for (const k of new Set(['widok', ...FILTRY, ...Object.keys(dodatkowe)])) {
    const v = k in dodatkowe ? dodatkowe[k] : parametry.get(k)
    if (v) q.set(k, v)
  }
  return q.toString()
}

/** Same filtry, do zapytań API. */
function filtryApi(parametry, dodatkowe = {}) {
  const q = new URLSearchParams()
  for (const k of FILTRY) {
    const v = k in dodatkowe ? dodatkowe[k] : parametry.get(k)
    if (v) q.set(k, v)
  }
  return q.toString()
}

const hashFiltrow = (parametry, dodatkowe = {}) => '#' + zapytanie(parametry, dodatkowe)

function ustawHash(parametry, dodatkowe) {
  location.hash = zapytanie(parametry, dodatkowe)
}

// --- wspólne ----------------------------------------------------------------- //

function komunikat(tekst, klasa = 'komunikat') {
  tresc.replaceChildren(el('p', { class: klasa, role: klasa === 'komunikat' ? 'alert' : null }, tekst))
}

const widokZ = (p) => (p.get('pomiar') ? 'szczegoly' : (p.get('widok') ?? ''))

function pokazFiltry(p, widoczne) {
  formularz.hidden = !widoczne
  for (const k of POLA_FORMULARZA) {
    const e = pole(k)
    if (e.type === 'checkbox') e.checked = p.get(k) === 'true'
    else if (document.activeElement !== e) e.value = p.get(k) ?? ''
  }
  document.getElementById('eksport').href = `${API}/historia.csv?${filtryApi(p)}`
  // Menu zachowuje filtry; wybór partii dotyczy tylko pomiarów i trendu tej partii.
  const biezacy = widokZ(p)
  for (const a of menu.querySelectorAll('a[data-widok]')) {
    const w = a.dataset.widok
    a.href = hashFiltrow(p, { widok: w, partia: '', strona: '', pomiar: '' })
    // Pomiary jednej partii albo jednego dnia należą do tej grupy w menu.
    const grupa = biezacy === 'pomiary' && (p.get('partia') ? 'partie' : (p.get('od') && p.get('od') === p.get('do') ? 'dni' : null))
    const wlaczony = grupa ? w === grupa : (w === biezacy || (biezacy === 'szczegoly' && w === 'pomiary'))
    if (wlaczony) a.setAttribute('aria-current', 'page')
    else a.removeAttribute('aria-current')
  }
}

async function wypelnijStacje() {
  try {
    const stacje = await pobierz(`/historia/stacje${stan().get('testowe') === 'true' ? '?testowe=true' : ''}`)
    const wybrana = pole('stacja').value || stan().get('stacja') || ''
    pole('stacja').replaceChildren(el('option', { value: '' }, 'wszystkie'),
      ...[...new Set([...stacje, ...(wybrana ? [wybrana] : [])])].sort().map((s) => el('option', { value: s }, s)))
    pole('stacja').value = wybrana
  } catch { /* błąd pokaże widok, który i tak pobiera dane */ }
}

formularz.addEventListener('submit', (e) => e.preventDefault())
formularz.addEventListener('change', () => {
  const p = stan()
  const nowe = {}
  for (const k of POLA_FORMULARZA) {
    const e = pole(k)
    nowe[k] = e.type === 'checkbox' ? (e.checked ? 'true' : '') : e.value
  }
  const q = new URLSearchParams(zapytanie(p, { ...nowe, strona: '' }))   // zmiana filtra wraca na pierwszą stronę
  location.hash = q.toString()
  if (p.get('testowe') !== q.get('testowe')) wypelnijStacje()     // lista stacji zależy od „pokaż testowe”
})

const nazwaPartii = (kod) => (kod === null || kod === BEZ_PARTII ? 'bez partii' : kod)
const data = (iso) => czas(iso).slice(0, 10)
const dataDnia = (dzien) => dzien.split('-').reverse().join('.')     // RRRR-MM-DD → DD.MM.RRRR

/** Ścieżka nad listą pomiarów: skąd przyszliśmy (partia, dzień), z powrotem do listy grup. */
function okruszki(p) {
  const partia = p.get('partia')
  const dzien = p.get('od') && p.get('od') === p.get('do') ? p.get('od') : null
  if (!partia && !dzien) return null
  const [grupa, nazwa, zdejmij] = partia
    ? ['partie', `Partia ${nazwaPartii(partia)}`, { partia: '' }]
    : ['dni', `Dzień ${dataDnia(dzien)}`, { od: '', do: '' }]
  const etykieta = { partie: 'Partie', dni: 'Dni' }[grupa]
  return el('nav', { class: 'okruszki', 'aria-label': 'Ścieżka' },
    el('a', { href: hashFiltrow(p, { widok: grupa, strona: '', ...zdejmij }) }, `← ${etykieta}`),
    el('span', {}, nazwa))
}

// --- pulpit ------------------------------------------------------------------ //

const kafelPulpitu = (nazwa, wartosc, podpis, href) => {
  const tresc = [el('dt', {}, nazwa), el('dd', {}, wartosc), podpis ? el('p', { class: 'podpis' }, podpis) : null]
  return el('div', { class: 'kafel' }, href ? el('a', { href }, ...tresc) : tresc)
}

async function widokPulpitu(p, zadanie) {
  pokazFiltry(p, true)
  const [d, partie] = await Promise.all([pobierz(`/pulpit?${filtryApi(p)}`), pobierz(`/historia/grupy/partie?${filtryApi(p)}`)])
  if (zadanie !== numerZadania) return
  const do_ = (dodatkowe) => hashFiltrow(p, { strona: '', ...dodatkowe })
  const procent = (x) => (d.pomiary ? ` (${Math.round((100 * x) / d.pomiary)}%)` : '')
  const kafle = el('dl', { class: 'kafle pulpit' },
    kafelPulpitu('Próbki', calkowita(d.pomiary), d.ostatni ? `ostatnia ${czas(d.ostatni)}` : 'brak pomiarów', do_({ widok: 'pomiary' })),
    kafelPulpitu('Zmierzone (model)', calkowita(d.z_modelu), `wynik z cellpose${procent(d.z_modelu)}`, do_({ widok: 'pomiary', zrodlo: 'model' })),
    kafelPulpitu('Dziś', calkowita(d.dzis), `ostatnie 7 dni: ${calkowita(d.tydzien)}`),
    kafelPulpitu('Partie', calkowita(d.partie), d.bez_partii ? `bez partii: ${calkowita(d.bez_partii)} próbek` : 'wszystkie próbki z partią', do_({ widok: 'partie' })),
    kafelPulpitu('Stacje', calkowita(d.stacje), null, do_({ widok: 'stacje' })),
    kafelPulpitu('Ziaren zmierzonych', calkowita(d.ziaren), d.mediana_srednia !== null ? `średnia mediana ${liczba(d.mediana_srednia)} mm` : null),
    kafelPulpitu('Ręczne', calkowita(d.reczne), 'zdjęcia z trybu ręcznego', do_({ widok: 'pomiary', reczny: 'true' })),
    kafelPulpitu('Wynik z atrapy', calkowita(d.atrapa), 'test, nie do oceny', d.atrapa ? do_({ widok: 'pomiary', zrodlo: 'atrapa' }) : null),
    kafelPulpitu('Błędy analizy', calkowita(d.bledy_analizy_30_dni), 'ostatnie 30 dni, wszystkie stacje'))
  if (p.get('testowe') === 'true') kafle.append(kafelPulpitu('W tym testowe', calkowita(d.testowe), 'nie idą do klienta'))

  const wykres = el('div', { class: 'wykres-kontener' })
  const tabelaOstatnich = d.ostatnie.length
    ? el('div', { class: 'przewijanie' }, el('table', { class: 'lista' },
      el('thead', {}, el('tr', {}, KOLUMNY.map((k) => el('th', { scope: 'col', class: LICZBOWE.has(k) ? 'liczba' : null }, k)))),
      el('tbody', {}, d.ostatnie.map((m) => wiersz(m, p)))))
    : el('p', { class: 'pusto' }, 'Brak pomiarów.')
  const ostatniePartie = partie.slice(0, 6)
  tresc.replaceChildren(
    el('h2', {}, 'Pulpit'),
    kafle,
    el('div', { class: 'dwie-kolumny' },
      el('section', { class: 'karta' }, el('h3', {}, 'Próbki dziennie (ostatnie 30 dni)'), wykres),
      el('section', { class: 'karta' }, el('h3', {}, 'Ostatnie partie'),
        ostatniePartie.length
          ? el('ul', { class: 'lista-grup' }, ostatniePartie.map((x) => el('li', {},
            el('a', { href: hashFiltrow(p, { widok: 'pomiary', partia: x.klucz ?? BEZ_PARTII, strona: '' }) }, nazwaPartii(x.klucz)),
            el('span', {}, `${calkowita(x.liczba)} próbek · ${data(x.ostatni)}`))))
          : el('p', { class: 'pusto' }, 'Brak partii.'),
        el('a', { class: 'wiecej', href: do_({ widok: 'partie' }) }, 'Wszystkie partie →'))),
    el('section', { class: 'karta' }, el('h3', {}, 'Ostatnie pomiary'), tabelaOstatnich,
      el('a', { class: 'wiecej', href: do_({ widok: 'pomiary' }) }, 'Wszystkie pomiary →')))
  if (!d.dziennie.length) {
    wykres.replaceChildren(el('p', { class: 'pusto' }, 'Brak próbek w ostatnich 30 dniach.'))
  } else {
    const rysuj = () => wykres.replaceChildren(slupkiDzienne(d.dziennie, Math.max(280, Math.floor(wykres.clientWidth))))
    rysuj()
    let ostatnia = wykres.clientWidth
    new ResizeObserver(() => { if (Math.abs(wykres.clientWidth - ostatnia) > 1) { ostatnia = wykres.clientWidth; rysuj() } }).observe(wykres)
  }
}

// --- grupy (partie, stacje, dni) ------------------------------------------------ //

const GRUPY = {
  partie: {
    tytul: 'Partie', kolumna: 'Partia', nazwa: (x) => nazwaPartii(x.klucz),
    filtr: (x) => ({ partia: x.klucz ?? BEZ_PARTII }),
    dodatkowe: [['Stacje', (x) => calkowita(x.stacji), true]],
  },
  stacje: {
    tytul: 'Stacje', kolumna: 'Stacja', nazwa: (x) => x.klucz,
    filtr: (x) => ({ stacja: x.klucz }),
    dodatkowe: [['Partii', (x) => calkowita(x.partii), true]],
  },
  dni: {
    tytul: 'Dni', kolumna: 'Dzień', nazwa: (x) => dataDnia(x.klucz),
    filtr: (x) => ({ od: x.klucz, do: x.klucz }),
    dodatkowe: [['Partii', (x) => calkowita(x.partii), true], ['Stacji', (x) => calkowita(x.stacji), true]],
  },
}

async function widokGrup(rodzaj, p, zadanie) {
  pokazFiltry(p, true)
  const g = GRUPY[rodzaj]
  const grupy = await pobierz(`/historia/grupy/${rodzaj}?${filtryApi(p, { partia: '' })}`)
  if (zadanie !== numerZadania) return
  if (!grupy.length) {
    tresc.replaceChildren(el('h2', {}, g.tytul), el('p', { class: 'pusto' }, 'Brak pomiarów dla wybranych filtrów.'))
    return
  }
  const kolumny = [[g.kolumna, null, false], ['Próbki', (x) => calkowita(x.liczba), true],
    ['Zmierzone', (x) => calkowita(x.z_modelu), true], ['Średnia mediana [mm]', (x) => liczba(x.mediana_srednia), true],
    ['Ziaren', (x) => calkowita(x.ziaren), true], ...g.dodatkowe,
    ...(rodzaj === 'dni' ? [] : [['Pierwsza', (x) => data(x.pierwszy), false], ['Ostatnia', (x) => data(x.ostatni), false]])]
  const wierszGrupy = (x) => {
    const link = el('a', { href: hashFiltrow(p, { widok: 'pomiary', strona: '', partia: '', ...g.filtr(x) }) }, g.nazwa(x))
    const tr = el('tr', {}, kolumny.map(([, f, liczbowa], i) =>
      el('td', { class: i === 0 ? 'nazwa-grupy' : (liczbowa ? 'liczba' : null) }, i === 0 ? link : f(x))))
    tr.addEventListener('click', (e) => { if (e.target.tagName !== 'A') link.click() })
    return tr
  }
  const razem = grupy.reduce((s, x) => s + x.liczba, 0)
  tresc.replaceChildren(
    el('h2', {}, g.tytul, el('span', { class: 'licznik' }, `${calkowita(grupy.length)} · ${calkowita(razem)} próbek`)),
    el('div', { class: 'przewijanie' }, el('table', { class: 'lista grupy' },
      el('thead', {}, el('tr', {}, kolumny.map(([n, , liczbowa]) => el('th', { scope: 'col', class: liczbowa ? 'liczba' : null }, n)))),
      el('tbody', {}, grupy.map(wierszGrupy)))))
}

// --- lista pomiarów ------------------------------------------------------------- //

const KOLUMNY = ['Data i godzina', 'Stacja', 'Nr', 'Partia', 'Rodzaj', 'Ziarna', 'Mediana [mm]', 'Werdykt', 'Źródło']
const LICZBOWE = new Set(['Nr', 'Ziarna', 'Mediana [mm]'])

function wiersz(m, p) {
  const atrapa = m.zrodlo_wyniku === 'atrapa'
  const link = el('a', { href: hashFiltrow(p, { pomiar: m.id_pomiaru }) }, czas(m.czas_przyjecia))
  const tr = el('tr', { class: m.testowy ? 'testowy' : null },
    el('td', { class: 'czas' }, link),
    el('td', { class: 'stacja' }, m.id_stacji),
    el('td', { class: 'liczba' }, String(m.numer_probki)),
    el('td', {}, m.kod_partii ?? '—'),
    el('td', {}, m.reczny ? 'ręczny' : 'cykl'),
    el('td', { class: 'liczba' }, calkowita(m.liczba_ziaren)),
    el('td', { class: 'liczba' }, liczba(m.mediana_mm, 2)),
    el('td', { class: `werdykt ${m.werdykt ?? ''}` }, werdykt(m.werdykt)),
    el('td', {}, atrapa ? [el('span', { class: 'znacznik test' }, 'TEST'), ' atrapa'] : (m.zrodlo_wyniku ?? '—')))
  if (m.testowy) tr.children[2].append(' ', el('span', { class: 'znacznik' }, 'testowy'))
  tr.addEventListener('click', (e) => { if (e.target.tagName !== 'A') link.click() })
  return tr
}

async function widokListy(p, zadanie) {
  pokazFiltry(p, true)
  const strona = Math.max(1, parseInt(p.get('strona') ?? '1', 10) || 1)
  const q = filtryApi(p)
  const dane = await pobierz(`/historia?${q}${q ? '&' : ''}strona=${strona}`)
  if (zadanie !== numerZadania) return
  const stron = Math.max(1, Math.ceil(dane.lacznie / dane.na_stronie))
  const przejdz = (n) => () => ustawHash(p, { strona: n > 1 ? String(n) : '' })
  const przycisk = (napis, n, wylaczony) => {
    const b = el('button', { type: 'button', class: 'przycisk', disabled: wylaczony }, napis)
    b.addEventListener('click', przejdz(n))
    return b
  }
  const stronicowanie = el('div', { class: 'stronicowanie' },
    przycisk('Poprzednia', strona - 1, strona <= 1),
    el('span', { id: 'strona-info' }, `Strona ${strona} z ${stron}`),
    przycisk('Następna', strona + 1, strona >= stron),
    el('span', { id: 'lacznie', class: 'lacznie' }, `Łącznie ${calkowita(dane.lacznie)} pomiarów`))
  const naglowek = [okruszki(p), el('h2', {}, p.get('partia') ? `Partia ${nazwaPartii(p.get('partia'))}` : 'Pomiary')]
  if (p.get('partia')) {
    // Parametry, średnice i barwy całej partii (analizy bieżące); osobne zapytanie, żeby lista nie czekała na pliki ziaren.
    const miejsce = el('div', {}, el('section', { class: 'karta' }, el('h3', {}, 'Parametry partii'), el('p', { class: 'pusto' }, 'Wczytywanie…')))
    const inne = doczytaj(`/historia/inne-barwy?${q}`, zadanie, sekcjaInnychPartii)
    naglowek.push(miejsce)
    pobierz(`/historia/barwy?${q}`).then((b) => {
      if (zadanie !== numerZadania) return
      const uwagi = [b.bez_barw ? `${b.bez_barw} pomiarów bez danych o barwie (przelicz je)` : null,
        b.pominiete ? `pominięto ${b.pominiete} najstarszych` : null].filter(Boolean).join(' · ')
      miejsce.replaceChildren(sekcjaSrednicPartii(b.srednice, dane.lacznie), inne,
        sekcjaBarw('Barwy ziaren w partii', b, `Z ${calkowita(b.pomiary)} pomiarów${uwagi ? ` (${uwagi})` : ''}. `))
    }).catch(() => miejsce.replaceChildren(inne))
  }
  if (!dane.pomiary.length) {
    tresc.replaceChildren(...[...naglowek, el('p', { class: 'pusto' }, 'Brak pomiarów dla wybranych filtrów.'), stronicowanie].filter(Boolean))
    return
  }
  const tabela = el('table', { class: 'lista' },
    el('thead', {}, el('tr', {}, KOLUMNY.map((k) => el('th', { scope: 'col', class: LICZBOWE.has(k) ? 'liczba' : null }, k)))),
    el('tbody', {}, dane.pomiary.map((m) => wiersz(m, p))))
  tresc.replaceChildren(...[...naglowek, el('div', { class: 'przewijanie' }, tabela), stronicowanie].filter(Boolean))
}

// --- trend ------------------------------------------------------------------- //

function wykresyTrendu(punkty, kontener) {
  const rysuj = () => {
    const szer = Math.max(280, Math.floor(kontener.clientWidth))
    kontener.replaceChildren(
      el('section', { class: 'karta' }, el('h3', {}, 'Mediana średnicy [mm]'),
        liniowy(punkty.map((x) => ({ t: x.t, v: x.mediana })), szer - 32, { klasa: 'mediana', tytul: 'Mediana średnicy w czasie', osY: 'Mediana [mm]', jednostka: 'mm', miejsca: 2, kolor: 'c1' })),
      el('section', { class: 'karta' }, el('h3', {}, 'Liczba ziaren'),
        liniowy(punkty.map((x) => ({ t: x.t, v: x.ziarna })), szer - 32, { klasa: 'ziarna', tytul: 'Liczba ziaren w czasie', osY: 'Liczba ziaren', jednostka: 'ziaren', miejsca: 0, kolor: 'c2' })))
  }
  rysuj()
  let ostatnia = kontener.clientWidth
  new ResizeObserver(() => { if (Math.abs(kontener.clientWidth - ostatnia) > 1) { ostatnia = kontener.clientWidth; rysuj() } }).observe(kontener)
}

async function widokTrendu(p, zadanie) {
  pokazFiltry(p, true)
  const dane = await pobierz(`/trend?${filtryApi(p)}`)
  if (zadanie !== numerZadania) return
  const punkty = dane.filter((x) => x.mediana_mm !== null && x.liczba_ziaren !== null)
    .map((x) => ({ t: new Date(x.czas_przyjecia).getTime(), mediana: x.mediana_mm, ziarna: x.liczba_ziaren }))
  if (!punkty.length) {
    komunikat('Brak pomiarów z modelu dla wybranych filtrów — trend rysują tylko wyniki modelu, bez atrapy i pomiarów testowych.', 'pusto')
    return
  }
  const kontener = el('div', { class: 'wykresy' })
  tresc.replaceChildren(...[el('h2', {}, 'Trend'), okruszki(p), el('p', { class: 'opis' }, `Pomiary z modelu bez testowych: ${calkowita(punkty.length)} punktów.`), kontener].filter(Boolean))
  wykresyTrendu(punkty, kontener)
}

// --- szczegóły --------------------------------------------------------------- //

const ETYKIETY = {
  id_pomiaru: 'Identyfikator pomiaru', id_stacji: 'Stacja', numer_probki: 'Numer próbki', kod_partii: 'Kod partii',
  reczny: 'Ręczny', testowy: 'Testowy', czas_zdjecia: 'Czas zdjęcia', czas_przyjecia: 'Czas przyjęcia', profil_id: 'Profil',
  profil_sha256: 'Suma profilu (SHA-256)', flatfield_sha256: 'Suma flat-field (SHA-256)', sciezka_zdjecia: 'Ścieżka zdjęcia', zdjecie_sha256: 'Suma zdjęcia (SHA-256)',
  sciezka_raw: 'Ścieżka RAW', werdykt: 'Werdykt', zrodlo_wyniku: 'Źródło wyniku', liczba_ziaren: 'Liczba ziaren',
  mediana_mm: 'Mediana [mm]', p10_mm: 'P10 [mm]', p90_mm: 'P90 [mm]', pole_ziaren_mm2: 'Pole ziaren [mm²]',
  odrzucone_tlo: 'Odrzucone jako tło', uzupelnione: 'Uzupełnione', czas_analizy_s: 'Czas analizy [s]',
  numer_analizy: 'Numer analizy', wersja_potoku: 'Wersja potoku', wersja_cellpose: 'Wersja cellpose', model: 'Model', sciezka_ziaren: 'Ścieżka ziaren',
}
const JSON_POLA = [['metadane', 'Metadane'], ['parametry', 'Parametry analizy'], ['wynik', 'Pełny wynik.json']]

function wartoscPola(k, v) {
  if (v === null || v === undefined) return '—'
  if (typeof v === 'boolean') return v ? 'tak' : 'nie'
  if (k.startsWith('czas_') && typeof v === 'string' && k !== 'czas_analizy_s') return czas(v)
  if (k === 'werdykt') return werdykt(v)
  if (typeof v === 'number') return liczba(v, Number.isInteger(v) ? 0 : 2)
  return String(v)
}

const plikAnalizy = (id, nazwa, numer) => `${API}/pomiary/${id}/plik/${nazwa}${numer ? `?analiza=${numer}` : ''}`

// Kółka kamieni innego koloru dla otwartego pomiaru; doczytują się później niż zdjęcia.
let kolkaPomiaru = null

const otworzZdjecie = (id, numer, opcje) => powieksz({
  tytul: 'Zdjęcie pomiaru',
  adresy: { zdjecie: plikAnalizy(id, 'zdjecie.png'), obrys: plikAnalizy(id, 'obrys.jpg', numer) },
  kolka: kolkaPomiaru?.id === id ? kolkaPomiaru.rysuj : null, ...opcje })

function miniatura(id, nazwa, podpis, alt, numer) {
  const odnosnik = el('a', { href: plikAnalizy(id, nazwa, numer), target: '_blank', rel: 'noopener' },
    el('img', { src: plikAnalizy(id, nazwa, numer), alt, loading: 'lazy' }))
  odnosnik.addEventListener('click', (e) => {
    if (e.ctrlKey || e.metaKey || e.shiftKey) return      // nowa karta nadal działa
    e.preventDefault()
    otworzZdjecie(id, numer, { obrysy: nazwa === 'obrys.jpg' })
  })
  return el('figure', { class: 'miniatura' }, odnosnik, el('figcaption', {}, `${podpis} · kliknij, aby powiększyć`))
}

const kafel = (nazwa, wartosc) => el('div', { class: 'kafel' }, el('dt', {}, nazwa), el('dd', {}, wartosc))

/** Rysuje wykres w kontenerze i przerysowuje przy zmianie szerokości. */
function wRozmiarze(kontener, rysuj) {
  const narysuj = () => kontener.replaceChildren(rysuj(Math.max(240, Math.floor(kontener.clientWidth))))
  narysuj()
  let ostatnia = kontener.clientWidth
  new ResizeObserver(() => { if (Math.abs(kontener.clientWidth - ostatnia) > 1) { ostatnia = kontener.clientWidth; narysuj() } }).observe(kontener)
}

function sekcjaHistogramu(d, kontener) {
  if (!d.histogram || !d.histogram.length) {
    kontener.replaceChildren(el('p', { class: 'pusto' }, 'Brak danych ziaren dla tego pomiaru.'))
    return
  }
  wRozmiarze(kontener, (szer) => histogram(d.histogram, szer))
}

/** Parametry i histogram średnic z ziaren wszystkich pomiarów partii razem. */
function sekcjaSrednicPartii(sr, pomiarow) {
  const sekcja = el('section', { class: 'karta' }, el('h3', {}, 'Parametry partii'))
  if (!sr || !sr.liczba) {
    sekcja.append(el('p', { class: 'pusto' }, 'Brak danych ziaren w pomiarach tej partii.'))
    return sekcja
  }
  const kontener = el('div', { class: 'wykres-kontener' })
  sekcja.append(
    el('dl', { class: 'kafle' },
      kafel('Pomiary', calkowita(pomiarow)), kafel('Ziarna razem', calkowita(sr.liczba)),
      kafel('Średnio na pomiar', calkowita(Math.round(sr.liczba / sr.pomiary))),
      kafel('Mediana', `${liczba(sr.mediana_mm)} mm`), kafel('P10–P90', `${liczba(sr.p10_mm)}–${liczba(sr.p90_mm)} mm`)),
    el('h4', {}, 'Histogram średnic ziaren (cała partia)'), kontener)
  requestAnimationFrame(() => wRozmiarze(kontener, (szer) => histogram(sr.histogram, szer)))
  return sekcja
}

// --- barwy ------------------------------------------------------------------- //

const OPIS_BARW = [
  ['l', 'Jasność L*', 'L*', 0],
  ['b', 'Odcień b* (− niebieski, + żółty)', 'b*', 0],
  ['a', 'Odcień a* (− zielony, + czerwony)', 'a*', 0],
  ['delta_e', 'ΔE od typowej barwy próbki', 'ΔE', 0],
]

/** Bez pustych koszyków na brzegach: stałe zakresy są szerokie, a dane zajmują ich fragment. */
function przytnij(koszyki) {
  const pierwszy = koszyki.findIndex((k) => k.liczba > 0)
  if (pierwszy < 0) return []
  let ostatni = koszyki.length - 1
  while (koszyki[ostatni].liczba === 0) ostatni--
  return koszyki.slice(Math.max(0, pierwszy - 1), Math.min(koszyki.length, ostatni + 2))
}

function sekcjaBarw(tytul, barwy, opis) {
  const sekcja = el('section', { class: 'karta' }, el('h3', {}, tytul))
  if (!barwy || barwy.brak || !barwy.liczba_ziaren) {
    sekcja.append(el('p', { class: 'pusto' }, barwy?.brak || barwy?.bez_barw
      ? 'Brak danych o barwie — ta analiza jest sprzed zapisu barw. Przelicz pomiar ponownie.'
      : 'Brak ziaren z danymi o barwie.'))
    return sekcja
  }
  const m = barwy.mediany
  sekcja.append(el('p', { class: 'opis' }, opis ?? '',
    `Mediany: L* ${liczba(m.l, 1)} · a* ${liczba(m.a, 1)} · b* ${liczba(m.b, 1)} · ΔE ${liczba(m.delta_e, 1)} · ${calkowita(barwy.liczba_ziaren)} ziaren`))
  const siatka = el('div', { class: 'siatka-barw' })
  sekcja.append(siatka)
  for (const [klucz, nazwa, os, miejsca] of OPIS_BARW) {
    const koszyki = przytnij(barwy[klucz])
    const kontener = el('div', { class: 'wykres-kontener' })
    siatka.append(el('div', {}, el('h4', {}, nazwa), kontener))
    if (koszyki.length) {
      // Kontener dostaje szerokość dopiero po wstawieniu do dokumentu.
      requestAnimationFrame(() => wRozmiarze(kontener, (szer) =>
        histogram(koszyki, szer, { tytul: nazwa, osX: os, jednostka: '', miejsca, wys: 200, klasa: `barwy barwy-${klucz}` })))
    }
  }
  return sekcja
}

// --- kamienie innego koloru --------------------------------------------------- //

// Suwak rośnie w stronę większej czułości, próg maleje: prog = SUMA - wartość suwaka.
const PROG = { min: 3, max: 10, domyslny: 4.5, klucz: 'prog-innych-barw' }
const SUMA = PROG.min + PROG.max
const LIMIT_WYCINKOW = 200
const PIXELE_WYCINKA = 56

function zapamietanyProg() {
  let v = NaN
  try { v = parseFloat(localStorage.getItem(PROG.klucz)) } catch { /* pamięć zablokowana */ }
  return v >= PROG.min && v <= PROG.max ? v : PROG.domyslny
}

/** Suwak czułości; `zmiana(prog)` wołana od razu i przy każdym ruchu. */
function suwakCzulosci(zmiana) {
  const opis = el('output', { class: 'prog' })
  const suwak = el('input', { type: 'range', id: 'czulosc', min: PROG.min, max: PROG.max, step: 0.1 })
  suwak.value = String(SUMA - zapamietanyProg())
  const odswiez = () => {
    const prog = Math.round((SUMA - Number(suwak.value)) * 10) / 10
    opis.textContent = `próg ${liczba(prog, 1)}`
    zmiana(prog)
  }
  suwak.addEventListener('input', odswiez)
  suwak.addEventListener('change', () => {
    try { localStorage.setItem(PROG.klucz, String(Math.round((SUMA - Number(suwak.value)) * 10) / 10)) } catch { /* jw. */ }
  })
  return { odswiez, wezel: el('div', { class: 'czulosc' }, el('label', { for: 'czulosc' }, 'Czułość'),
    el('span', {}, 'tylko wyraźne'), suwak, el('span', {}, 'także słabsze'), opis) }
}

/** Kafle wspólne dla pomiaru i partii. Ciemne liczone stałą regułą, żeby dało się porównywać partie. */
function kafleInnych(d) {
  const ciemnych = d.kamienie.filter((k) => k.ciemny).length
  const inne = el('dd', { id: 'inne-liczba' })
  return {
    ustaw: (prog) => {
      const n = d.kamienie.filter((k) => k.wynik >= prog).length
      inne.textContent = `${calkowita(n)} (${liczba(100 * n / d.ocenianych, 2)}%)`
    },
    wezel: el('dl', { class: 'kafle' },
      el('div', { class: 'kafel' }, el('dt', {}, 'Inny kolor'), inne),
      kafel('Bardzo ciemne', calkowita(ciemnych)),
      kafel('Bardzo ciemne na 1000', liczba(1000 * ciemnych / d.ocenianych, 1)),
      kafel('Ocenione kamienie', calkowita(d.ocenianych))),
  }
}

const OPIS_CIEMNYCH = 'Bardzo ciemne nie zależą od suwaka. Na jednym zdjęciu jest ich kilka–kilkanaście, więc porównuj całe partie, nie pojedyncze zdjęcia.'

function svgEl(nazwa, atrybuty, ...dzieci) {
  const e = document.createElementNS('http://www.w3.org/2000/svg', nazwa)
  for (const [k, v] of Object.entries(atrybuty)) e.setAttribute(k, v)
  e.append(...dzieci)
  return e
}

function wycinek(k) {
  const c = el('canvas', { width: PIXELE_WYCINKA * 2, height: PIXELE_WYCINKA * 2, class: k.ciemny ? 'ciemny' : null,
    role: 'img', 'aria-label': `${k.ciemny ? 'Bardzo ciemny kamień' : 'Kamień innego koloru'}, wynik ${liczba(k.wynik, 1)}` })
  c.title = `wynik ${liczba(k.wynik, 1)}${k.id === null ? ' · bez obrysu' : ''}`
  return c
}

function sekcjaInnychPomiaru(id, d) {
  const sekcja = el('section', { class: 'karta inne-barwy' }, el('h3', {}, 'Kamienie innego koloru'))
  if (!d || d.brak || !d.ocenianych) {
    sekcja.append(el('p', { class: 'pusto' }, 'Nie da się policzyć — ten pomiar nie ma maski ziaren albo ma ich za mało.'))
    return sekcja
  }
  const kafle = kafleInnych(d)
  const kolka = d.kamienie.map((k) => svgEl('circle', { cx: k.cx, cy: k.cy, r: Math.max(30, k.r * 1.8), class: k.ciemny ? 'ciemny' : 'inny' }))
  const pokazywane = d.kamienie.slice(0, LIMIT_WYCINKOW)
  const wycinki = pokazywane.map(wycinek)
  const uciete = el('p', { class: 'drobny' })
  const suwak = suwakCzulosci((prog) => {
    kafle.ustaw(prog)
    d.kamienie.forEach((k, i) => {
      const widac = k.wynik >= prog
      kolka[i].style.display = widac ? '' : 'none'
      if (wycinki[i]) wycinki[i].hidden = !widac
    })
    const n = d.kamienie.filter((k) => k.wynik >= prog).length
    uciete.textContent = n > LIMIT_WYCINKOW ? `Wycinki: ${LIMIT_WYCINKOW} najmocniej odstających z ${n}.` : ''
  })
  const pelnyRozmiar = (dzieci) => svgEl('svg', { viewBox: `0 0 ${d.szerokosc} ${d.wysokosc}`, 'aria-hidden': 'true' }, ...dzieci)
  // Kopia, bo okno ma pokazać to, co widać przy obecnym ustawieniu suwaka.
  kolkaPomiaru = { id, rysuj: () => pelnyRozmiar(kolka.map((k) => k.cloneNode())) }
  const zdjecie = el('div', { class: 'zdjecie-z-kolkami', title: 'Kliknij, aby powiększyć' },
    el('img', { src: plikAnalizy(id, 'podglad.jpg', d.numer_analizy), alt: 'Zdjęcie z zaznaczonymi kamieniami innego koloru' }),
    pelnyRozmiar(kolka))
  zdjecie.addEventListener('click', () => otworzZdjecie(id, d.numer_analizy, { obrysy: false, kolkaWidoczne: true }))
  sekcja.append(kafle.wezel, suwak.wezel,
    el('p', { class: 'legenda-kolek' }, el('span', { class: 'inny' }, 'inny kolor'), el('span', { class: 'ciemny' }, 'bardzo ciemny')),
    zdjecie,
    el('div', { class: 'wycinki' }, wycinki), uciete,
    el('p', { class: 'drobny' }, `Każdy kamień porównany z 80 najbliższymi. ${OPIS_CIEMNYCH}`))
  // Wycinki z pełnego zdjęcia: podgląd jest trzy razy mniejszy i rozmywa kolor małych kamieni.
  const pelne = new Image()
  pelne.onload = () => pokazywane.forEach((k, i) => wycinki[i].getContext('2d').drawImage(pelne,
    k.cx - PIXELE_WYCINKA / 2, k.cy - PIXELE_WYCINKA / 2, PIXELE_WYCINKA, PIXELE_WYCINKA, 0, 0, PIXELE_WYCINKA * 2, PIXELE_WYCINKA * 2))
  pelne.src = plikAnalizy(id, 'zdjecie.png')
  suwak.odswiez()
  return sekcja
}

function sekcjaInnychPartii(d) {
  const sekcja = el('section', { class: 'karta inne-barwy' }, el('h3', {}, 'Kamienie innego koloru w partii'))
  if (!d || !d.ocenianych) {
    sekcja.append(el('p', { class: 'pusto' }, 'Brak pomiarów z maską ziaren.'))
    return sekcja
  }
  const kafle = kafleInnych(d)
  const suwak = suwakCzulosci(kafle.ustaw)
  const uwagi = [d.pominiete ? `pominięto ${d.pominiete} starszych` : null, d.bez_danych ? `${d.bez_danych} bez danych` : null].filter(Boolean).join(', ')
  sekcja.append(kafle.wezel, suwak.wezel, el('p', { class: 'drobny' }, `Z ${calkowita(d.pomiary)} pomiarów${uwagi ? ` (${uwagi})` : ''}. ${OPIS_CIEMNYCH}`))
  suwak.odswiez()
  return sekcja
}

/** Miejsce na sekcję liczoną osobno: pierwszy raz trwa to ok. 10 sekund na zdjęcie. */
function doczytaj(sciezka, zadanie, zbuduj) {
  const miejsce = el('div', {}, el('section', { class: 'karta' }, el('h3', {}, 'Kamienie innego koloru'),
    el('p', { class: 'pusto' }, 'Szukam kamieni innego koloru… (za pierwszym razem ok. 10 sekund na zdjęcie)')))
  pobierz(sciezka).then((d) => { if (zadanie === numerZadania) miejsce.replaceChildren(zbuduj(d)) })
    .catch(() => { if (zadanie === numerZadania) miejsce.replaceChildren(zbuduj(null)) })
  return miejsce
}

// --- szczegóły --------------------------------------------------------------- //

const STAN_ZLECENIA = { czeka: 'czeka w kolejce', trwa: 'trwa przeliczanie (ok. minuty)' }

function sekcjaAnaliz(d, p, id) {
  const sekcja = el('section', { class: 'karta analizy' }, el('h3', {}, 'Analizy tego pomiaru'))
  const wybrana = d.numer_analizy
  if (d.analizy?.length) {
    const adres = (numer) => {
      const q = new URLSearchParams(p)
      if (numer === d.analiza_biezaca) q.delete('analiza')
      else q.set('analiza', String(numer))
      return '#' + q.toString()
    }
    sekcja.append(el('div', { class: 'przewijanie' }, el('table', { class: 'lista analizy' },
      el('thead', {}, el('tr', {}, ['Analiza', 'Kiedy', 'Tor', 'Źródło', 'Ziarna', 'Mediana [mm]', 'Powód'].map((n) =>
        el('th', { scope: 'col', class: ['Ziarna', 'Mediana [mm]'].includes(n) ? 'liczba' : null }, n)))),
      el('tbody', {}, d.analizy.map((a) => {
        const link = el('a', { href: adres(a.numer), 'aria-current': a.numer === wybrana ? 'true' : null },
          `nr ${a.numer}${a.numer === d.analiza_biezaca ? ' (bieżąca)' : ''}`)
        const tr = el('tr', { class: a.numer === wybrana ? 'wybrana' : null },
          el('td', {}, link), el('td', { class: 'czas' }, czas(a.czas)), el('td', {}, a.wersja_potoku ?? '—'),
          el('td', {}, a.zrodlo_wyniku), el('td', { class: 'liczba' }, calkowita(a.liczba_ziaren)),
          el('td', { class: 'liczba' }, liczba(a.mediana_mm)), el('td', {}, a.powod ?? '—'))
        tr.addEventListener('click', (e) => { if (e.target.tagName !== 'A') link.click() })
        return tr
      })))))
  }
  const status = el('p', { class: 'status-przeliczania', role: 'status' })
  const przycisk = el('button', { type: 'button', class: 'przycisk glowny' }, 'Przelicz ponownie')
  const powod = el('input', { type: 'text', placeholder: 'powód (opcjonalnie), np. nowy tor', maxlength: '200', 'aria-label': 'Powód przeliczenia' })
  const pokazStan = (s) => {
    przycisk.disabled = s.stan === 'czeka' || s.stan === 'trwa'
    status.className = `status-przeliczania ${s.stan}`
    status.textContent = s.stan === 'blad' ? `Przeliczenie nie powiodło się: ${s.blad}`
      : STAN_ZLECENIA[s.stan] ? `Analiza nr ${s.numer ?? '…'}: ${STAN_ZLECENIA[s.stan]}` : ''
  }
  const sledz = async () => {
    const id_ = id
    for (;;) {
      if (stan().get('pomiar') !== id_) return      // użytkownik wyszedł ze szczegółów
      let s
      try { s = await pobierz(`/pomiary/${id_}/przelicz`) } catch { s = { stan: 'blad', blad: 'serwer nie odpowiada' } }
      pokazStan(s)
      if (s.stan === 'gotowe') {
        const q = new URLSearchParams(stan())
        q.delete('analiza')          // bez numeru: bieżąca, czyli właśnie policzona
        location.hash = q.toString()
        trasa()
        return
      }
      if (s.stan !== 'czeka' && s.stan !== 'trwa') return
      await new Promise((r) => setTimeout(r, 2000))
    }
  }
  przycisk.addEventListener('click', async () => {
    przycisk.disabled = true
    try {
      const odp = await fetch(`${API}/pomiary/${id}/przelicz`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ powod: powod.value || null }),
      })
      const tresc = await odp.json().catch(() => ({}))
      if (!odp.ok) { pokazStan({ stan: 'blad', blad: tresc.detail ?? `kod ${odp.status}` }); przycisk.disabled = false; return }
      pokazStan(tresc)
      sledz()
    } catch {
      pokazStan({ stan: 'blad', blad: 'serwer nie odpowiada' })
      przycisk.disabled = false
    }
  })
  sekcja.append(el('div', { class: 'przelicz' }, powod, przycisk), status,
    el('p', { class: 'drobny' }, 'Przeliczenie liczy to samo zdjęcie od nowa aktualnym torem analizy. Poprzednie analizy zostają, a bieżącą staje się nowa.'))
  // Po odświeżeniu strony w trakcie przeliczania: stan dalej widać.
  pobierz(`/pomiary/${id}/przelicz`).then((s) => { if (s.stan === 'czeka' || s.stan === 'trwa') { pokazStan(s); sledz() } }).catch(() => {})
  return sekcja
}

/** Przeniesienie pomiaru do innej partii albo usunięcie z partii; zdjęcie i wynik zostają. */
function sekcjaPartii(d, id) {
  const lista = el('datalist', { id: 'lista-partii' })
  const nazwa = el('input', { type: 'text', list: 'lista-partii', maxlength: '40', autocomplete: 'off',
    placeholder: 'nazwa partii (nowa lub istniejąca)', 'aria-label': 'Nowa partia' })
  const przenies = el('button', { type: 'submit', class: 'przycisk glowny' }, 'Przenieś')
  const usun = el('button', { type: 'button', class: 'przycisk' }, 'Usuń z partii')
  const status = el('p', { class: 'status-przeliczania', role: 'status' })
  usun.disabled = !d.kod_partii
  const zapisz = async (partia) => {
    przenies.disabled = usun.disabled = true
    try {
      const odp = await fetch(`${API}/pomiary/${id}/partia`, {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ partia }),
      })
      if (!odp.ok) throw new Error((await odp.json().catch(() => ({}))).detail ?? `błąd ${odp.status}`)
      await trasa()
    } catch (blad) {
      status.className = 'status-przeliczania blad'
      status.textContent = `Nie udało się zmienić partii: ${blad.message}`
      przenies.disabled = false
      usun.disabled = !d.kod_partii
    }
  }
  const formularz = el('form', { class: 'przelicz' }, nazwa, lista, przenies, usun)
  formularz.addEventListener('submit', (e) => { e.preventDefault(); if (nazwa.value.trim()) zapisz(nazwa.value) })
  usun.addEventListener('click', () => zapisz(null))
  pobierz('/historia/grupy/partie?testowe=true')
    .then((g) => lista.append(...g.filter((x) => x.klucz && x.klucz !== d.kod_partii).map((x) => el('option', { value: x.klucz }))))
    .catch(() => {})     // bez podpowiedzi nazwę i tak można wpisać
  return el('section', { class: 'karta', 'aria-label': 'Partia' }, el('h3', {}, 'Partia'),
    el('p', {}, d.kod_partii ? el('strong', {}, d.kod_partii) : 'Ta próbka nie jest w żadnej partii.'), formularz, status)
}

async function widokSzczegolow(p, zadanie) {
  pokazFiltry(p, false)
  const id = p.get('pomiar')
  const numer = parseInt(p.get('analiza') ?? '', 10) || null
  const zapytanieAnalizy = numer ? `?analiza=${numer}` : ''
  const [d, barwy] = await Promise.all([
    pobierz(`/historia/${encodeURIComponent(id)}${zapytanieAnalizy}`),
    pobierz(`/historia/${encodeURIComponent(id)}/barwy${zapytanieAnalizy}`).catch(() => null),
  ])
  if (zadanie !== numerZadania) return
  const powrot = new URLSearchParams(p)
  powrot.delete('pomiar')
  powrot.delete('analiza')
  kolkaPomiaru = null
  const wynikJest = d.liczba_ziaren !== null && d.liczba_ziaren !== undefined
  const pola = Object.entries(ETYKIETY).filter(([k]) => k in d)
  const histKontener = el('div', { class: 'wykres-kontener' })
  const innaNizBiezaca = d.analiza_biezaca && d.numer_analizy !== d.analiza_biezaca
  tresc.replaceChildren(...[
    el('a', { class: 'powrot', href: '#' + powrot.toString() }, '← Wróć do listy'),
    el('h2', {}, `Pomiar nr ${d.numer_probki}, ${d.id_stacji}`,
      d.testowy ? el('span', { class: 'znacznik' }, 'testowy') : null,
      d.zrodlo_wyniku === 'atrapa' ? el('span', { class: 'znacznik test' }, 'TEST — atrapa') : null,
      d.analizy?.length > 1 ? el('span', { class: 'znacznik' }, `analiza nr ${d.numer_analizy}`) : null),
    el('p', { class: 'opis' }, `${czas(d.czas_przyjecia)} · partia ${d.kod_partii ?? '—'} · ${d.reczny ? 'pomiar ręczny' : 'z cyklu'}`),
    innaNizBiezaca ? el('p', { class: 'ostrzezenie-pas', role: 'status' }, `Oglądasz analizę nr ${d.numer_analizy}. Bieżąca (na listach i w trendzie) to nr ${d.analiza_biezaca}.`) : null,
    el('div', { class: 'zdjecia' },
      miniatura(id, 'podglad.jpg', 'Podgląd', 'Podgląd', d.numer_analizy), miniatura(id, 'obrys.jpg', 'Obrys ziaren', 'Obrys ziaren', d.numer_analizy)),
    wynikJest ? el('dl', { class: 'kafle' },
      kafel('Liczba ziaren', calkowita(d.liczba_ziaren)), kafel('Mediana', `${liczba(d.mediana_mm)} mm`),
      kafel('P10–P90', `${liczba(d.p10_mm)}–${liczba(d.p90_mm)} mm`), kafel('Pole ziaren', `${liczba(d.pole_ziaren_mm2, 1)} mm²`),
      kafel('Czas analizy', `${liczba(d.czas_analizy_s, 1)} s`), kafel('Werdykt', werdykt(d.werdykt))) : el('p', { class: 'pusto' }, 'Ten pomiar nie ma jeszcze wyniku.'),
    wynikJest ? doczytaj(`/historia/${encodeURIComponent(id)}/inne-barwy${zapytanieAnalizy}`, zadanie, (x) => sekcjaInnychPomiaru(id, x)) : null,
    sekcjaPartii(d, id),
    sekcjaAnaliz(d, p, id),
    el('section', { class: 'karta' }, el('h3', {}, 'Histogram średnic ziaren'), histKontener),
    sekcjaBarw('Barwy ziaren', barwy),
    el('section', { class: 'karta' }, el('h3', {}, 'Wszystkie pola'),
      el('table', { class: 'pola' }, el('tbody', {}, pola.map(([k, etykieta]) => el('tr', {}, el('th', { scope: 'row' }, etykieta), el('td', { class: 'wartosc' }, wartoscPola(k, d[k])))))),
      JSON_POLA.filter(([k]) => d[k]).map(([k, nazwa]) => el('details', {}, el('summary', {}, nazwa), el('pre', {}, JSON.stringify(d[k], null, 2))))),
    el('section', { class: 'karta' }, el('h3', {}, 'Zdarzenia'),
      d.zdarzenia.length
        ? el('ul', { class: 'zdarzenia' }, d.zdarzenia.map((z) => el('li', {}, el('span', { class: 'czas' }, czas(z.czas)), el('strong', {}, z.typ), z.szczegoly ? el('code', {}, JSON.stringify(z.szczegoly)) : null)))
        : el('p', { class: 'pusto' }, 'Brak zdarzeń.'))].filter(Boolean))
  sekcjaHistogramu(d, histKontener)
}

// --- start ------------------------------------------------------------------- //

async function trasa(przewin = true) {
  const zadanie = ++numerZadania
  const p = stan()
  const widok = widokZ(p)
  try {
    if (widok === 'szczegoly') await widokSzczegolow(p, zadanie)
    else if (widok === 'trend') await widokTrendu(p, zadanie)
    else if (widok === 'pomiary') await widokListy(p, zadanie)
    else if (widok in GRUPY) await widokGrup(widok, p, zadanie)
    else await widokPulpitu(p, zadanie)
  } catch (blad) {
    if (zadanie !== numerZadania) return
    pokazFiltry(p, widok !== 'szczegoly')
    komunikat(blad instanceof BladPanelu ? blad.message : 'Nieoczekiwany błąd panelu — spróbuj odświeżyć stronę')
    if (!(blad instanceof BladPanelu)) console.error(blad)
  }
  if (przewin) window.scrollTo(0, 0)
}

// Nowy wynik ze stacji pojawia się sam. Strona próbki zostaje bez zmian: odświeżenie w trakcie
// oglądania zdjęć albo wpisywania przeszkadza, a jej wynik się nie zmienia.
const ODSTEP_SPRAWDZANIA_MS = 5000
let ostatniStan = null
async function sprawdzNowe() {
  if (document.hidden) return
  try {
    const d = await pobierz('/historia?testowe=true')
    const teraz = `${d.lacznie} ${d.pomiary[0]?.id_pomiaru ?? ''}`
    const zmiana = ostatniStan !== null && teraz !== ostatniStan
    ostatniStan = teraz
    if (zmiana && widokZ(stan()) !== 'szczegoly') await trasa(false)
  } catch { /* serwer wróci, sprawdzimy za chwilę */ }
}
setInterval(sprawdzNowe, ODSTEP_SPRAWDZANIA_MS)
document.addEventListener('visibilitychange', sprawdzNowe)

window.addEventListener('hashchange', () => trasa())
await wypelnijStacje()
trasa()
sprawdzNowe()
