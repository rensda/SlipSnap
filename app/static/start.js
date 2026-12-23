/* Startseite: Baukasten aus Widgets. Was ein Widget zeigt, steht in widgets.js, die Hilfsfunktionen in app.js. */
"use strict";

// So sieht die Startseite aus, solange man nichts geändert hat
const HOME_DEFAULT = [["suche", "l"], ["kurve", "l"], ["zuletzt", "l"], ["todo", "m"], ["kategorien", "m"], ["jahr", "m"], ["favoriten", "m"]]
  .map(([id, size]) => ({ id, size }));
const SIZE_NAMES = { s: () => tr("Klein"), m: () => tr("Mittel"), l: () => tr("Groß") };
// (nicht „home“: So heißt in Firefox schon eine Funktion des Fensters)
const board = { h: null, month: "", day: null, list: [], stored: null, edit: false, y: null };

const homePlace = () => ({ y: scrollY, month: board.month, day: board.day });
const homeGrid = () => $("#home-grid");
const homeCell = (id) => $(`#home-grid .w-cell[data-id="${id}"]`);
const absentWidgets = () => Object.keys(WIDGETS).filter((id) => !board.list.some((w) => w.id === id));

/** Gespeicherte Auswahl, ohne Widgets und Größen, die es in dieser Version nicht gibt */
function homeLayout(saved) {
  return (saved || HOME_DEFAULT).filter((w) => WIDGETS[w.id])
    .map(({ id, size }) => ({ id, size: WIDGETS[id].sizes.includes(size) ? size : WIDGETS[id].sizes[0] }));
}

async function viewStart() {
  setTabs("start");
  const place = state.homePlace;
  state.homePlace = null;
  Object.assign(board, { edit: false, month: place ? place.month : "", day: place ? place.day : null, y: place ? place.y : null });
  render(`<div class="navbar large" id="home"></div><div id="notices"></div><main id="home-main"></main>`);
  refreshNotices();
  board.h = state.home && (state.home.month === board.month || (!board.month && state.home.current)) ? state.home : null;
  if (board.h) drawHome(); else drawHomeHead();
  $("#home-main").addEventListener("click", homeClick);
  $("#home-main").addEventListener("submit", homeSearch);
  $("#home-main").addEventListener("pointerdown", homeDrag);
  await loadHome();
}

async function loadHome() {
  const seq = (loadHome.seq = (loadHome.seq || 0) + 1), month = board.month;
  const grid = homeGrid();
  if (grid && board.h && month && board.h.month !== month) grid.classList.add("loading");
  try {
    await saveWidgets.queue; // sonst käme noch die vorige Anordnung zurück
    const edits = saveWidgets.seq;
    const [h] = await Promise.all([api(`/api/home${month ? `?month=${month}` : ""}`), loadFavs()]);
    if (seq !== loadHome.seq || !$("#home")) return; // inzwischen woanders oder schon der nächste Monat
    h.current = h.month === h.today.slice(0, 7);
    if (edits === saveWidgets.seq) board.stored = h.widgets;
    else h.widgets = board.h.widgets; // inzwischen wurde umgebaut, die Antwort kennt das noch nicht
    state.home = board.h = h;
    if (!board.edit) redrawHome(); // beim Anpassen nichts unter den Fingern austauschen
  } catch (e) {
    if (e.status === 401) throw e;
    if (seq !== loadHome.seq || !$("#home")) return;
    if (grid) grid.classList.remove("loading");
    if (!board.h) return showFail($("#home-main"), e, loadHome);
    if (board.h.month !== (month || board.h.today.slice(0, 7))) { board.month = board.h.current ? "" : board.h.month; toast(e.message); drawHomeHead(); }
  }
}

/** Frische Daten zeigen, ohne beim Tippen zu stören: Suchtext und Fokus bleiben */
function redrawHome() {
  const typing = () => { const q = $("#home-grid [name=q]"); return q && q === document.activeElement ? q : null; };
  if (typing()) { // Feld nicht austauschen, sonst schließt sich am Handy die Tastatur
    typing().addEventListener("blur", () => setTimeout(() => { if ($("#home") && !board.edit && !typing()) redrawHome(); }, 300), { once: true });
    return;
  }
  const text = $("#home-grid [name=q]") && $("#home-grid [name=q]").value, on = document.activeElement, cell = on && on.closest(".w-cell");
  const at = on && (on.id ? `#${on.id}` : cell && ["data-month", "data-day", "data-go", "data-list", "href"].filter((k) => on.hasAttribute(k))
    .map((k) => `.w-cell[data-id="${cell.dataset.id}"] [${k}="${CSS.escape(on.getAttribute(k))}"]`)[0]);
  drawHome();
  if (text && $("#home-grid [name=q]")) $("#home-grid [name=q]").value = text;
  const again = at && document.activeElement !== $(at) && $(at);
  if (again && !again.disabled) again.focus({ preventScroll: true });
}

// ---------------------------------------------------------------- Kopfzeile mit Monat
const stepMonth = (month, by) => {
  const [y, m] = month.split("-").map(Number), n = y * 12 + m - 1 + by;
  return `${Math.floor(n / 12)}-${String((n % 12) + 1).padStart(2, "0")}`;
};
function drawHomeHead() {
  const now = new Date(), h = board.h;
  const today = h ? h.today.slice(0, 7) : `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
  const month = board.month || today, [y, m] = month.split("-");
  const head = $("#home");
  if (board.edit) {
    head.innerHTML = `<div class="row home-row"><h1>${tr("Anpassen")}</h1><button class="home-done" id="hdone">${tr("Fertig")}</button></div>
      <div class="home-tools"><button class="home-tool main" id="hadd">${icon("plus")}<span>${tr("Widget hinzufügen")}</span></button>
      <button class="home-tool" id="hreset">${tr("Zurücksetzen")}</button></div>`;
    $("#hdone").onclick = () => editHome(false);
    $("#hadd").onclick = widgetGallery;
    $("#hreset").onclick = resetHome;
    return;
  }
  const first = h && h.first_month;
  head.innerHTML = `<div class="row home-row"><button class="home-step" id="hprev" aria-label="${tr("Voriger Monat")}" ${first && month > first ? "" : "disabled"}>${icon("back")}</button>
    <h1>${esc(monthName(m - 1))}${y === today.slice(0, 4) ? "" : ` <small>${esc(y)}</small>`}</h1>
    <button class="home-step next" id="hnext" aria-label="${tr("Nächster Monat")}" ${month < today ? "" : "disabled"}>${icon("back")}</button>
    <span class="grow"></span><button class="home-edit" id="hedit" aria-label="${tr("Startseite anpassen")}" ${h ? "" : "disabled"}>${icon("widgets")}<span>${tr("Anpassen")}</span></button></div>`;
  $("#hprev").onclick = () => showMonth(stepMonth(month, -1), "#hprev");
  $("#hnext").onclick = () => showMonth(stepMonth(month, 1), "#hnext");
  $("#hedit").onclick = () => editHome(true);
}
function showMonth(month, focus) {
  const today = board.h ? board.h.today.slice(0, 7) : "";
  board.month = month === today ? "" : month;
  board.day = null;
  drawHomeHead();
  if (focus) { const b = $(focus); if (b.disabled) $("#home h1").setAttribute("tabindex", "-1"), $("#home h1").focus(); else b.focus(); }
  return loadHome();
}

// ---------------------------------------------------------------- Raster
function drawHome() {
  const h = board.h, main = $("#home-main");
  h.favs = state.favs || [];
  h.day = board.day;
  if (!board.edit) board.list = homeLayout(h.widgets);
  drawHomeHead();
  if (!board.edit && !h.status.documents) {
    main.innerHTML = `<div class="empty">${icon("receipt", "big")}<h2>${tr("Noch keine Dokumente")}</h2>
      <p>${tr("Sobald der erste Beleg gespeichert ist, füllt sich deine Startseite.")}</p>
      <a class="primary-cta" href="#/erfassen">${icon("camera")} ${tr("Ersten Beleg scannen")}</a></div>`;
    return;
  }
  main.innerHTML = `<div class="home-grid${board.edit ? " editing" : ""}" id="home-grid">${board.list.map(cellHtml).join("")}</div>
    ${board.list.length ? "" : `<div class="empty">${icon("widgets", "big")}<h2>${tr("Deine Startseite ist leer")}</h2><p>${tr("Hol dir die Widgets, die du sehen möchtest.")}</p>
      ${board.edit ? "" : `<button class="btn primary-cta" id="hmore">${icon("plus")} ${tr("Widget hinzufügen")}</button>`}</div>`}
    ${board.edit || !board.list.length ? "" : `<button class="linkbtn home-more" id="hmore">${tr("Startseite anpassen")}</button>`}`;
  const more = $("#hmore");
  if (more) more.onclick = () => { editHome(true); if (!board.list.length) widgetGallery(); };
  $$(".w-cell", main).forEach(readyCell);
  fitGrid();
  // erst im nächsten Bild anordnen, sonst meldet der Browser eine Schleife im ResizeObserver
  drawHome.watch = drawHome.watch || (window.ResizeObserver ? new ResizeObserver(() => requestAnimationFrame(() => { if (!$(".w-cell.dragging")) fitGrid(); })) : null);
  if (drawHome.watch) { drawHome.watch.disconnect(); $$(".w-in", main).forEach((x) => drawHome.watch.observe(x)); }
  if (board.y != null) { scrollTo(0, board.y); board.y = null; }
}

const sectionHtml = (id, size, h = board.h) => `<section class="w w-${id}" data-w="${id}" data-size="${size}" aria-label="${esc(WIDGETS[id].name())}">${WIDGETS[id].html(h, size)}</section>`;
function cellHtml({ id, size }, i) {
  const w = WIDGETS[id], name = esc(w.name());
  if (!board.edit) return `<div class="w-cell" data-id="${id}" data-size="${size}"><div class="w-in">${sectionHtml(id, size)}</div></div>`;
  return `<div class="w-cell" data-id="${id}" data-size="${size}" role="group" aria-label="${name}"><div class="w-in">
    <div class="w-bar"><button class="w-off" data-do="off" aria-label="${tr("{0} entfernen", name)}">${icon("minus")}</button><b class="ellipsis">${name}</b><span class="w-grip" aria-hidden="true">${icon("grip")}</span></div>
    <div class="w-still" inert>${sectionHtml(id, size)}</div>
    <div class="w-bar low"><button data-do="up" aria-label="${tr("{0} nach vorne", name)}" ${i ? "" : "disabled"}>${icon("down")}</button>
      <button data-do="down" aria-label="${tr("{0} nach hinten", name)}" ${i < board.list.length - 1 ? "" : "disabled"}>${icon("down")}</button><span class="grow"></span>
      ${w.sizes.length > 1 ? `<button class="w-size" data-do="size" aria-label="${tr("Größe von {0}: {1}", name, SIZE_NAMES[size]())}">${icon("resize")}<span>${SIZE_NAMES[size]()}</span></button>` : ""}</div></div></div>`;
}
function readyCell(cell) {
  const { id, size } = cell.dataset, w = WIDGETS[id], el = $(".w", cell);
  paintDots(el);
  if (w.paint) w.paint(el, board.h, size);
}
// Ab 700 px liegen die Widgets in vier Spalten lückenlos untereinander: Jedes belegt so viele 4-px-Zeilen, wie es hoch ist.
// Mittlere beginnen immer links oder in der Mitte, sonst bliebe neben ihnen auf beiden Seiten ein Streifen frei.
function fitGrid(order) {
  const grid = homeGrid();
  if (!grid) return;
  const wide = matchMedia("(min-width: 700px)").matches, full = [0, 0, 0, 0];
  for (const cell of order || $$(".w-cell", grid)) {
    const n = { s: 1, m: 2, l: 4 }[cell.dataset.size], rows = Math.ceil(($(".w-in", cell).offsetHeight + 16) / 4);
    const free = [0, 1, 2, 3].filter((c) => c % n === 0).map((c) => [Math.max(...full.slice(c, c + n)), c]).sort((a, b) => a[0] - b[0] || a[1] - b[1])[0];
    full.fill(free[0] + rows, free[1], free[1] + n);
    const area = wide ? [free[0] + 1, free[1] + 1, `span ${rows}`, `span ${n}`].join("/") : "";
    if (cell.dataset.area !== area) { cell.dataset.area = area; cell.style.gridArea = area; }
  }
}
window.addEventListener("resize", () => fitGrid());

// ---------------------------------------------------------------- Tippen auf Widgets
function openDocList(params) {
  const p = new URLSearchParams(params);
  state.query = p.get("q") || "";
  state.filter = p.get("visibility") || "all";
  for (const k of Object.keys(state.filters)) state.filters[k] = p.get(k) || "";
  location.hash = "#/dokumente";
}
function homeSearch(e) {
  const form = e.target.closest("[data-search]");
  if (!form) return;
  e.preventDefault();
  openDocList(new URLSearchParams({ q: form.elements.q.value.trim() }));
}
function homeClick(e) {
  if (board.edit) { const b = e.target.closest("[data-do]"); if (b && !b.disabled) changeWidget(b); return; }
  const b = e.target.closest("[data-go], [data-day], [data-month], [data-list]");
  if (!b) return;
  const { go, day, month, list } = b.dataset;
  if (go != null) { e.preventDefault(); return openDocList(go); }
  if (month) { scrollTo(0, 0); return showMonth(month); }
  if (list) return docListSheet(board.h.todo[list].docs);
  // Tag im Kalender: nur dieses Widget neu zeichnen und den Fokus dort lassen
  board.h.day = board.day = Number(day);
  const cell = b.closest(".w-cell");
  $(".w-in", cell).innerHTML = sectionHtml(cell.dataset.id, cell.dataset.size);
  readyCell(cell);
  fitGrid();
  const again = $(`[data-day="${board.day}"]`, cell);
  if (again) again.focus({ preventScroll: true });
}
function docListSheet(docs) {
  openSheet(`${sheetNav(tr("Text nicht erkannt"), tr("Schließen"))}<main><div class="section-title"></div><div class="group">${docs.map((d) => `
    <a class="cell indent" href="#/dokument/${esc(d.id)}"><span class="badge-ico bg-orange">${icon("doc")}</span><div class="grow ellipsis">${esc(d.name)}</div>${icon("chev", "chev")}</a>`).join("")}</div>
    <div class="section-foot">${tr("Im Dokument kannst du die Erkennung noch einmal starten oder die Angaben selbst eintragen.")}</div></main>`);
}

// ---------------------------------------------------------------- Anpassen
function editHome(on) {
  board.edit = on;
  if (on) { drawHome(); $("#hdone").focus({ preventScroll: true }); return; }
  drawHome();
  $("#hedit").focus({ preventScroll: true });
  loadHome();
}

/** Änderung sofort zeigen und speichern. Klappt das Speichern nicht, gilt wieder der letzte gespeicherte Stand. */
function saveWidgets(list) {
  const seq = (saveWidgets.seq = (saveWidgets.seq || 0) + 1);
  const saved = list && list.map(({ id, size }) => ({ id, size }));
  board.list = homeLayout(saved);
  board.h.widgets = saved;
  const send = async () => {
    if (seq !== saveWidgets.seq) return; // gleich kommt eine neuere Anordnung
    try { board.stored = (await api("/api/home/widgets", { method: "PUT", json: { widgets: saved }, wait: 15000 })).widgets; }
    catch (e) {
      if (seq !== saveWidgets.seq) return; // eine neuere Änderung ist schon unterwegs
      toast(e.message);
      board.h.widgets = board.stored;
      board.list = homeLayout(board.stored);
      if ($("#home")) drawHome();
    }
  };
  return (saveWidgets.queue = (saveWidgets.queue || Promise.resolve()).then(send));
}

const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
/** Führt eine Änderung am Raster aus und lässt die Widgets an ihren neuen Platz gleiten */
function glide(change, skip) {
  const spots = new Map($$("#home-grid .w-cell").map((c) => [c.dataset.id, [c.offsetLeft, c.offsetTop]]));
  change();
  if (calm() || !Element.prototype.animate) return;
  $$("#home-grid .w-cell").forEach((c) => {
    const was = spots.get(c.dataset.id);
    if (c.dataset.id === skip) return;
    if (!was) { c.animate([{ opacity: 0, transform: "scale(.94)" }, { opacity: 1, transform: "none" }], { duration: 220, easing: "ease-out" }); return; }
    const dx = was[0] - c.offsetLeft, dy = was[1] - c.offsetTop;
    if (dx || dy) c.animate([{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }], { duration: 220, easing: "ease-out" });
  });
}

function changeWidget(b) {
  const { id } = b.closest(".w-cell").dataset, what = b.dataset.do, i = board.list.findIndex((w) => w.id === id);
  const list = board.list.map((w) => ({ ...w }));
  haptic();
  if (what === "off") list.splice(i, 1);
  else if (what === "size") { const { sizes } = WIDGETS[id]; list[i].size = sizes[(sizes.indexOf(list[i].size) + 1) % sizes.length]; }
  else list.splice(what === "up" ? i - 1 : i + 1, 0, list.splice(i, 1)[0]);
  glide(() => { saveWidgets(list); drawHome(); });
  // Tastatur: Fokus bleibt am selben Knopf, beim Entfernen am nächsten Widget
  const cell = homeCell(id) || (list.length && homeCell(list[Math.min(i, list.length - 1)].id));
  const next = cell ? $$(`[data-do="${what}"], [data-do="up"], [data-do="down"]`, cell).find((x) => x.dataset.do === what && !x.disabled) || $("[data-do]:not(:disabled)", cell) : $("#hadd");
  if (next) next.focus({ preventScroll: true });
  if (cell && what !== "off") keepInView(cell);
}
function keepInView(cell) {
  const r = cell.getBoundingClientRect(), top = $("#home").offsetHeight + 8;
  if (r.top < top) scrollBy({ top: r.top - top, behavior: calm() ? "auto" : "smooth" });
  else if (r.top > innerHeight - 200) scrollBy({ top: r.top - innerHeight / 3, behavior: calm() ? "auto" : "smooth" });
}

function resetHome() {
  openSheet(`${sheetNav(tr("Startseite zurücksetzen"))}<main><p class="section-foot">${tr("Die Startseite sieht danach wieder aus wie am Anfang. Deine Dokumente bleiben unverändert.")}</p>
    <div class="group"><button class="cell destructive" id="really">${tr("Zurücksetzen")}</button></div></main>`, (el, close) => {
    $("#really", el).onclick = () => { close(); glide(() => { saveWidgets(null); drawHome(); }); };
  });
}

/** Vorrat: alle Widgets, die gerade nicht auf der Startseite sind, mit den eigenen Zahlen als Vorschau */
function widgetGallery() {
  let added = null;
  const size = (id) => (HOME_DEFAULT.find((w) => w.id === id) || { size: WIDGETS[id].sizes[0] }).size;
  const small = (id) => (WIDGETS[id].sizes.includes("m") ? "m" : WIDGETS[id].sizes[0]);
  const empty = () => `<div class="empty">${icon("check", "big")}<h2>${tr("Alles schon da")}</h2><p>${tr("Alle Widgets sind auf deiner Startseite.")}</p></div>`;
  const ids = absentWidgets();
  openSheet(`${sheetNav(tr("Widgets hinzufügen"), tr("Fertig"))}<main class="w-shop">${ids.length ? ids.map((id) => `
    <article data-id="${id}"><div class="w-shop-head"><div class="grow"><h3>${esc(WIDGETS[id].name())}</h3><p>${esc(WIDGETS[id].about())}</p></div>
      <button class="w-add" aria-label="${tr("{0} hinzufügen", esc(WIDGETS[id].name()))}">${icon("plus")}</button></div>
      <div class="w-still ${small(id)}" inert>${sectionHtml(id, small(id))}</div></article>`).join("") : empty()}</main>`, (el) => {
    $$("article", el).forEach((a) => {
      const { id } = a.dataset, w = WIDGETS[id];
      paintDots(a);
      if (w.paint) w.paint($(".w", a), board.h, small(id));
      $(".w-add", a).onclick = () => {
        haptic();
        glide(() => { saveWidgets([...board.list, { id, size: size(id) }]); drawHome(); });
        added = id;
        const near = a.nextElementSibling || a.previousElementSibling;
        a.remove();
        if (near) $(".w-add", near).focus({ preventScroll: true }); else { $("main", el).innerHTML = empty(); $("[data-close]", el).focus(); }
        toast(tr("{0} ist auf der Startseite", w.name()));
      };
    });
    onSheetGone(el, () => { const cell = added && homeCell(added); if (cell) keepInView(cell); });
  });
}

// Ziehen am Griff (Finger, Stift, Maus). Die Reihenfolge ändert sich währenddessen nur über „order“: Würde das Element
// selbst umgehängt, bräche Safari die Berührung ab.
function homeDrag(e) {
  const grip = board.edit && e.button === 0 && e.isPrimary && e.target.closest(".w-grip");
  if (!grip) return;
  e.preventDefault();
  const grid = homeGrid(), cell = grip.closest(".w-cell"), cells = $$(".w-cell", grid), id = cell.dataset.id;
  const box = cell.getBoundingClientRect(), hold = { x: e.clientX - box.left, y: e.clientY - box.top };
  let order = cells.slice(), at = { x: e.clientX, y: e.clientY }, swap = { t: 0, over: null }, frame = 0, live = true;
  const number = () => { order.forEach((c, i) => (c.style.order = i)); fitGrid(order); };
  number();
  cell.classList.add("dragging");
  haptic();
  const place = () => {
    const g = grid.getBoundingClientRect();
    cell.style.transform = `translate(${at.x - hold.x - g.left - cell.offsetLeft}px, ${at.y - hold.y - g.top - cell.offsetTop}px)`;
  };
  const step = () => {
    if (!live) return;
    // am Rand mitscrollen
    const top = $("#home").offsetHeight + 40, low = innerHeight - 110;
    const by = at.y < top ? (at.y - top) / 6 : at.y > low ? (at.y - low) / 6 : 0;
    if (by) scrollBy(0, Math.max(-16, Math.min(16, by)));
    // Der Platz, dessen Mitte der Mitte des gezogenen Widgets am nächsten ist (geht auch bei sehr verschieden hohen)
    const g = grid.getBoundingClientRect(), x = at.x - hold.x - g.left + cell.offsetWidth / 2, y = at.y - hold.y - g.top + cell.offsetHeight / 2;
    const far = (c) => Math.hypot(c.offsetLeft + c.offsetWidth / 2 - x, c.offsetTop + c.offsetHeight / 2 - y);
    const over = order.reduce((a, c) => (far(c) < far(a) ? c : a), cell);
    if (over === cell) swap.over = null;
    else if (over !== swap.over && performance.now() - swap.t > 180) {
      glide(() => { const to = order.indexOf(over); order.splice(order.indexOf(cell), 1); order.splice(to, 0, cell); number(); }, id);
      swap = { t: performance.now(), over };
    }
    place();
    frame = requestAnimationFrame(step);
  };
  const move = (ev) => { if (ev.pointerId === e.pointerId) at = { x: ev.clientX, y: ev.clientY }; };
  const end = (ev) => {
    if (ev && ev.pointerId !== e.pointerId) return;
    live = false;
    cancelAnimationFrame(frame);
    removeEventListener("pointermove", move);
    removeEventListener("pointerup", end);
    removeEventListener("pointercancel", end);
    if (!grid.isConnected || !board.edit) return;
    const now = order.map((c) => c.dataset.id);
    if (now.join() === board.list.map((w) => w.id).join()) { drawHome(); return; }
    saveWidgets(now.map((k) => board.list.find((w) => w.id === k)));
    drawHome();
  };
  addEventListener("pointermove", move);
  addEventListener("pointerup", end);
  addEventListener("pointercancel", end);
  frame = requestAnimationFrame(step);
}
