/* SlipSnap – Oberfläche (ohne Framework, ohne Build-Schritt) */
"use strict";

// ---------------------------------------------------------------- Icons
const ICONS = {
  mail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>',
  doc: '<path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M14 3v5h5M9 13h6M9 17h6"/>',
  receipt: '<path d="M6 3h12v18l-2-1.5L14 21l-2-1.5L10 21l-2-1.5L6 21z"/><path d="M9 8h6M9 12h6M9 16h3"/>',
  camera: '<path d="M4 8a2 2 0 0 1 2-2h2l1.5-2h5L16 6h2a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2z"/><circle cx="12" cy="13" r="3.5"/>',
  gear: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
  lock: '<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  people: '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><circle cx="17" cy="9" r="2.5"/><path d="M16 14.2a5 5 0 0 1 5.5 5.8"/>',
  person: '<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>',
  key: '<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M17 6l3 3M15 8l2 2"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  x: '<path d="M6 6l12 12M18 6L6 18"/>',
  chev: '<path d="M9 6l6 6-6 6"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
  search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
  photo: '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="8.5" cy="10" r="1.5"/><path d="M21 16l-5-5-9 8"/>',
  folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  pdf: '<path d="M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/><path d="M14 3v5h5"/><text x="12" y="17.5" font-size="5.5" text-anchor="middle" stroke="none" fill="currentColor" font-weight="700">PDF</text>',
  share: '<path d="M12 3v12M8 7l4-4 4 4"/><path d="M6 11H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-8a1 1 0 0 0-1-1h-1"/>',
  shield: '<path d="M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z"/><path d="M9 12l2 2 4-4"/>',
  logout: '<path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3M10 17l5-5-5-5M15 12H3"/>',
  trash: '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/>',
  trend: '<path d="M3 17l5-5 4 3 8-8"/><path d="M15 7h5v5"/>',
  check: '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
  chart: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
  filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
  tag: '<path d="M3 12V4a1 1 0 0 1 1-1h8l9 9-9 9z"/><circle cx="8" cy="8" r="1.5"/>',
  folderTag: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M8 13h8"/>',
  printer: '<path d="M7 9V3h10v6"/><rect x="3" y="9" width="18" height="8" rx="2"/><path d="M7 14h10v7H7z"/>',
  cloud: '<path d="M7 18a4.5 4.5 0 0 1-.6-9A6 6 0 0 1 18 9.5a4.2 4.2 0 0 1-.5 8.5z"/>',
  download: '<path d="M12 3v12M8 11l4 4 4-4M5 21h14"/>',
  archive: '<rect x="3" y="4" width="18" height="5" rx="1"/><path d="M5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9M10 13h4"/>',
  globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"/>',
  list: '<path d="M9 6h11M9 12h11M9 18h11"/><circle cx="4.5" cy="6" r="1"/><circle cx="4.5" cy="12" r="1"/><circle cx="4.5" cy="18" r="1"/>',
  pencil: '<path d="M4 20h4L19 9l-4-4L4 16v4z"/><path d="M14 6l4 4"/>',
  star: '<path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/>',
  undo: '<path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
  crop: '<path d="M7 2v13a2 2 0 0 0 2 2h13"/><path d="M2 7h13a2 2 0 0 1 2 2v13"/>',
  sparkle: '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/><path d="M19 15l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z"/>',
  up: '<path d="M6 15l6-6 6 6"/>',
  down: '<path d="M6 9l6 6 6-6"/>',
  calendar: '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/>',
  home: '<path d="M4 11l8-7 8 7"/><path d="M6 9.5V20h12V9.5M10 20v-6h4v6"/>',
  minus: '<path d="M6 12h12"/>',
  grip: '<path d="M5 8h14M5 12h14M5 16h14"/>',
  resize: '<path d="M14 5h5v5M10 19H5v-5M19 5l-6 6M5 19l6-6"/>',
  widgets: '<rect x="4" y="4" width="7" height="7" rx="1.5"/><rect x="13" y="4" width="7" height="7" rx="1.5"/><rect x="4" y="13" width="7" height="7" rx="1.5"/><path d="M16.5 13.5v6M13.5 16.5h6"/>',
};
function icon(name, cls = "") {
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
}
document.querySelectorAll("[data-icon]").forEach((el) => (el.innerHTML = icon(el.dataset.icon)));

// ---------------------------------------------------------------- Hilfen
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ---------------------------------------------------------------- Sprache
// Der deutsche Text ist zugleich der Schlüssel: tr("Noch {0} Tage", n). Die englischen Texte stehen in en.js,
// tests/test_i18n.py prüft, dass keiner fehlt.
const LANG_KEY = "slipsnap.lang"; // „de“ oder „en“; leer: Sprache des Geräts
let lang = "de";
const locale = () => (lang === "en" ? "en-GB" : "de-AT");
const english = (part, text) => (lang === "en" && Object.hasOwn(EN[part], text) ? EN[part][text] : null);

let chosen; // Auswahl in dieser Sitzung, auch wenn der Browser nichts speichern darf

function savedLang() {
  let l = chosen;
  if (l === undefined) try { l = localStorage.getItem(LANG_KEY); } catch { /* gesperrt */ }
  return l === "de" || l === "en" ? l : "";
}

function setLang() {
  const own = (navigator.languages || [navigator.language]).map((l) => String(l).slice(0, 2).toLowerCase());
  // Ohne en.js (Netz weg, Fehlerseite des Proxys) lieber Deutsch als eine leere Seite
  lang = typeof EN === "undefined" ? "de" : savedLang() || own.find((l) => l === "de" || l === "en") || "en";
  document.documentElement.lang = lang;
  $$("[data-tr]").forEach((el) => { el.textContent = tr(el.dataset.tr); });
  $$("[data-tr-label]").forEach((el) => el.setAttribute("aria-label", tr(el.dataset.trLabel)));
}

/** Text der Oberfläche. {0}, {1} … werden durch vals ersetzt (HTML darin vorher mit esc() absichern).
 *  Ein Zusatz nach „|“ trennt gleiche deutsche Wörter mit verschiedener Übersetzung und wird nie angezeigt. */
function tr(text, ...vals) {
  let out = english("ui", text) || text.split("|")[0];
  if (Array.isArray(out)) out = out[Number(vals[0]) === 1 ? 0 : 1]; // [Einzahl, Mehrzahl]
  return out.replace(/\{(\d)\}/g, (_, i) => vals[i]);
}

/** Mitgelieferte Kategorien und Arten: am Server heißen sie für alle gleich, angezeigt werden sie übersetzt. */
const trName = (name) => english("names", name) || name;
/** Umkehrung für Eingaben: „Groceries“ ist „Lebensmittel“, sonst stünde beides da. Der angezeigte Name old bleibt, wie er ist. */
function nameIn(text, old) {
  if (old && text === trName(old)) return old;
  return (lang === "en" && Object.keys(EN.names).find((n) => EN.names[n].toLowerCase() === text.toLowerCase())) || text;
}

/** Meldung vom Server (immer Deutsch): als ganzer Satz oder nach einem Muster mit {0}, {1} … in en.js.
 *  part: eingesetzter Teil. Das kann ein Titel oder Ordner sein, deshalb zählen dort nur Meldungen des Servers. */
function trMsg(text, part = false) {
  if (lang !== "en" || !text) return text;
  text = String(text);
  const hit = english("server", text) || (part ? null : english("ui", text) || english("names", text));
  if (typeof hit === "string") return hit;
  if (/^\d\d\.(0[1-9]|1[0-2])\.\d{4}$/.test(text)) return fmtDate(text.split(".").reverse().join("-"));
  if (/^\d+,\d+$/.test(text)) return text.replace(",", ".");
  // Muster mit drei Lücken brauchen bei langem Text (Dateinamen aus Mails) Minuten, so lange steht die ganze App
  if (text.length > 1000) return text;
  trMsg.patterns = trMsg.patterns || Object.entries(EN.server).filter(([k]) => k.includes("{0}"))
    .sort(([a], [b]) => b.length - a.length)
    .map(([k, v]) => [new RegExp(`^${k.replace(/[.*+?^$()|[\]\\]/g, "\\$&").replace(/\{\d\}/g, "([^]+?)")
      .replace("([^]+?) vom ", "([^]+) vom ")}$`), v]); // „Rechnung vom Elektriker vom 05.12.2025“: das letzte zählt
  for (const [re, out] of trMsg.patterns) {
    const m = re.exec(text);
    if (m) return out.replace(/\{(\d)\}/g, (_, i) => trMsg(m[+i + 1], true));
  }
  return text;
}

const MONTHS = ["Jänner", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
const monthName = (i) => tr(MONTHS[i]);
const fmtNum = (n, digits = 0) => Number(n).toLocaleString(locale(), { maximumFractionDigits: digits });
function fmtAmount(a, cur) {
  if (!a) return "";
  const n = Math.abs(a).toLocaleString(locale(), { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const sign = Number(a) < 0 ? "-" : "", eur = cur === "EUR" || !cur;
  return lang === "en" ? `${sign}${eur ? "€" : `${esc(cur)} `}${n}` : `${sign}${n} ${eur ? "€" : esc(cur)}`;
}
/** Tag ohne Jahr: „05.12.“ */
function fmtDay(iso) { const [, m, d] = iso.slice(0, 10).split("-"); return lang === "en" ? `${+d}\u00a0${monthName(m - 1).slice(0, 3)}` : `${d}.${m}.`; }
const fmtDate = (iso) => (iso ? fmtDay(iso) + (lang === "en" ? "\u00a0" : "") + iso.slice(0, 4) : "");
const fmtTime = (iso) => new Date(iso).toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
// Betrag im Eingabefeld: „12,34“ oder „12.34“. Der Server liest beides; nur „1,234“ hieße dort 1,23 statt 1234.
const amountIn = (a) => (a ? String(a).replace(".", lang === "en" ? "." : ",") : a);
const amountOut = (v) => (lang === "en" ? v.replace(/,(?=\d{3}(\D|$))/g, "") : v);
/** Abfrage der Dokumente: Der Server versteht englische Suchwörter („over 50“, „last month“) und antwortet passend. */
const withLang = (qs) => (lang === "en" ? `${qs}${qs ? "&" : ""}lang=en` : qs);
const pdfUrl = (id, params = "") => { const qs = withLang(params); return `/api/docs/${id}/export.pdf${qs ? `?${qs}` : ""}`; };

// Haptisches Feedback: Android über vibrate; iPhone über den (inoffiziellen) Schalter-Trick ab iOS 18 –
// funktioniert nicht auf jeder iOS-Version, schadet aber nicht.
function haptic() {
  try {
    if (navigator.vibrate) { navigator.vibrate(12); return; }
    const l = document.createElement("label");
    l.setAttribute("aria-hidden", "true");
    l.style.display = "none";
    l.innerHTML = '<input type="checkbox" switch>';
    document.body.append(l);
    l.click();
    l.remove();
  } catch { /* egal */ }
}

// Bestätigung in der Bildschirmmitte („Gesichert“) wie bei iOS
function hud(msg = tr("Gesichert")) {
  let h = $("#hud");
  if (!h) { h = document.createElement("div"); h.id = "hud"; h.className = "hud"; h.setAttribute("role", "status"); document.body.append(h); }
  h.innerHTML = `${icon("check")}<span>${esc(msg)}</span>`;
  h.classList.remove("show"); void h.offsetWidth; h.classList.add("show");
  haptic();
  clearTimeout(hud._t);
  hud._t = setTimeout(() => h.classList.remove("show"), 1300);
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove("show"), 2600);
}

// Server nicht erreichbar (Handy nicht im Heimnetz, Container startet gerade): verständlich melden statt „Failed to fetch“
const unreachable = (msg = tr("SlipSnap ist nicht erreichbar. Bist du im Heim-WLAN?")) => Object.assign(new Error(msg), { offline: true });
const loginNeeded = () => { sessionLost(); return Object.assign(new Error(tr("Bitte neu anmelden")), { status: 401 }); };
let shownAt = 0; // wann die App zuletzt in den Vordergrund kam

/** fetch mit Zeitgrenze (ms). Beim Lesen gilt immer eine, Hochladen und Speichern dürfen ohne Angabe beliebig dauern. */
async function request(path, init = {}, wait = 0) {
  const t = Date.now(), read = !init.method || init.method === "GET";
  if (read && !wait) wait = 15000;
  const stop = new AbortController();
  if (wait) setTimeout(() => stop.abort(), wait);
  try { return await fetch(path, { ...init, signal: stop.signal }); }
  catch {
    // iOS trennt Verbindungen, solange die App im Hintergrund ist: Lesen dann einmal wiederholen
    if (read && shownAt > t) return request(path, init, wait);
    throw unreachable();
  }
}

function showFail(el, e, again) {
  el.innerHTML = `<div class="empty">${icon("cloud", "big")}<h2>${e.offline ? tr("Keine Verbindung") : tr("Das hat nicht geklappt")}</h2><p>${esc(e.message)}</p>
    <button class="btn primary-cta" id="retry">${tr("Nochmal versuchen")}</button></div>`;
  // Klappt es wieder, auch nicht gesicherte Belege nachreichen
  $("#retry", el).onclick = (ev) => busy(ev.currentTarget, async () => { await again(); if (!$("#retry")) resume(); });
}

async function api(path, opts = {}) {
  const init = { method: opts.method || "GET", headers: {}, credentials: "same-origin" }, from = location.hash;
  if (opts.json !== undefined) { init.headers["Content-Type"] = "application/json"; init.body = JSON.stringify(opts.json); }
  if (opts.form) init.body = opts.form;
  const res = await request(path, init, opts.wait);
  if (res.status === 401 && !opts.allow401) throw loginNeeded();
  const ct = res.headers.get("content-type") || "";
  const data = ct.includes("json") ? await res.json().catch(() => { throw unreachable(); }) : null;
  // Fehlerseite des Proxys, z. B. während des täglichen Neustarts
  if (!data && res.status >= 502 && res.status <= 504) throw unreachable(tr("SlipSnap antwortet gerade nicht. Bitte gleich nochmals versuchen."));
  // Ansicht inzwischen verlassen: ihre späte Antwort darf die neue nicht überschreiben (der Anmeldestatus gilt überall)
  if (init.method === "GET" && !opts.allow401 && location.hash !== from) return new Promise(() => {});
  if (!res.ok) {
    const d = data && data.detail;
    const err = new Error(typeof d === "string" ? trMsg(d) : Array.isArray(d) ? d.map((x) => trMsg(x.msg)).join(", ") : d && d.message ? trMsg(d.message) : tr("Fehler {0}", res.status));
    err.status = res.status; err.detail = d;
    throw err;
  }
  return data;
}

async function busy(btn, fn) {
  if (btn.disabled) return;
  const html = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span>';
  try { return await fn(); }
  catch (e) { if (e.name !== "NotAllowedError" && e.name !== "AbortError") toast(e.message); else toast(tr("Abgebrochen")); }
  finally { btn.disabled = false; btn.innerHTML = html; }
}

// ---------------------------------------------------------------- WebAuthn
const b64u = {
  decode(s) { s = s.replace(/-/g, "+").replace(/_/g, "/"); while (s.length % 4) s += "="; return Uint8Array.from(atob(s), (c) => c.charCodeAt(0)).buffer; },
  encode(buf) { return btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, ""); },
};

function credToJSON(cred) {
  const r = cred.response;
  const out = { id: cred.id, rawId: b64u.encode(cred.rawId), type: cred.type, clientExtensionResults: {}, response: { clientDataJSON: b64u.encode(r.clientDataJSON) } };
  if (r.attestationObject) {
    out.response.attestationObject = b64u.encode(r.attestationObject);
    out.response.transports = r.getTransports ? r.getTransports() : [];
  } else {
    out.response.authenticatorData = b64u.encode(r.authenticatorData);
    out.response.signature = b64u.encode(r.signature);
    if (r.userHandle) out.response.userHandle = b64u.encode(r.userHandle);
  }
  if (cred.authenticatorAttachment) out.authenticatorAttachment = cred.authenticatorAttachment;
  return out;
}

function prfFirst(cred) {
  const ext = cred.getClientExtensionResults ? cred.getClientExtensionResults() : {};
  const first = ext.prf && ext.prf.results && ext.prf.results.first;
  return { output: first ? b64u.encode(first) : null, enabled: !!(ext.prf && (ext.prf.enabled || first)) };
}

function deviceName() {
  const ua = navigator.userAgent;
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) return "iPad"; // Safari am iPad gibt sich als Mac aus
  if (/Android/.test(ua)) return "Android";
  if (/Mac/.test(ua)) return "Mac";
  if (/Windows/.test(ua)) return "Windows";
  return "Passkey";
}

const cancelled = () => Object.assign(new Error(tr("Abgebrochen")), { name: "AbortError" });

/** Passkey-Abfrage des Browsers (method: „create“ oder „get“). Nie nur auf den Browser warten: Safari zeigt manchmal kein
 *  Fenster und antwortet nie (WebKit-Fehler 273712), beachtet dabei „timeout“ nicht und meldet auch einen Abbruch nicht zurück.
 *  Deshalb gelten hier eine eigene Zeitgrenze und ein eigener Knopf „Abbrechen“. view: Ansicht, in der getippt wurde. */
async function askBrowser(method, publicKey, view) {
  // Nur eine Abfrage gleichzeitig; eine abgebrochene kurz ausklingen lassen, sonst stört sie in Safari die nächste
  if (askBrowser.stop) askBrowser.stop();
  await Promise.race([askBrowser.last, new Promise((r) => setTimeout(r, 1000))]);
  if (location.hash !== view) throw cancelled();
  const ctl = new AbortController();
  let stop, close;
  const ended = new Promise((_, reject) => { stop = (err = cancelled()) => { reject(err); ctl.abort(); }; });
  const hint = setTimeout(() => { close = passkeyHint(stop); }, askBrowser.hint);
  const limit = setTimeout(() => stop(new Error(tr("Der Browser hat nicht geantwortet. Bitte ganz beenden, neu öffnen und nochmals versuchen."))), askBrowser.limit);
  askBrowser.stop = stop;
  try {
    const answer = navigator.credentials[method]({ publicKey, signal: ctl.signal });
    askBrowser.last = answer.catch(() => {});
    return await Promise.race([answer, ended]);
  } finally {
    clearTimeout(hint); clearTimeout(limit);
    if (close) close();
    if (askBrowser.stop === stop) askBrowser.stop = null;
  }
}
askBrowser.hint = 10000;
askBrowser.limit = 125000; // etwas mehr als „timeout“ vom Server

function passkeyHint(stop) {
  return openSheet(`${sheetNav(tr("Passkey"))}<main>
    <p class="section-foot">${tr("Bestätige den Passkey im Fenster deines Browsers oder Geräts.")}</p>
    <p class="section-foot">${tr("Kein Fenster zu sehen? Dann hängt der Browser. Tippe auf „Abbrechen“, beende den Browser ganz (am Mac mit ⌘Q) und öffne SlipSnap neu.")}</p></main>`,
  (el) => el.addEventListener("click", (e) => { if (e.target === el || e.target.closest("[data-close]")) stop(); }));
}

/** Passkey anlegen. begin: Funktion, die /…/begin aufruft. Liefert das Ergebnis von /register/finish. */
async function registerPasskey(begin) {
  if (!window.PublicKeyCredential) throw new Error(tr("Dieser Browser unterstützt keine Passkeys. Bitte die Seite über HTTPS öffnen."));
  const view = location.hash;
  const { options, prf_salt, has_passphrase } = await begin();
  const salt = b64u.decode(prf_salt);
  const pk = {
    ...options,
    challenge: b64u.decode(options.challenge),
    user: { ...options.user, id: b64u.decode(options.user.id) },
    excludeCredentials: (options.excludeCredentials || []).map((c) => ({ ...c, id: b64u.decode(c.id) })),
    extensions: { prf: { eval: { first: salt } } },
  };
  const cred = await askBrowser("create", pk, view).catch((e) => {
    // Safari nennt hier keinen Text, andere Browser einen englischen
    throw e.name === "InvalidStateError" ? new Error(tr("Auf diesem Gerät gibt es schon einen Passkey für SlipSnap. Melde dich einfach damit an.")) : e;
  });
  let { output, enabled } = prfFirst(cred);
  if (!output && enabled) {
    // Manche Geräte liefern das PRF-Ergebnis erst bei der ersten Anmeldung
    try {
      const a = await askBrowser("get", {
        challenge: crypto.getRandomValues(new Uint8Array(32)), rpId: options.rp.id, userVerification: "required",
        allowCredentials: [{ type: "public-key", id: cred.rawId }], extensions: { prf: { eval: { first: salt } } },
      }, view);
      output = prfFirst(a).output;
    } catch (e) { /* weiter mit Passphrase */ }
  }
  const body = { credential: credToJSON(cred), prf_output: output, device_name: deviceName() };
  if (!output && !has_passphrase) {
    body.passphrase = await askPassphrase();
    if (!body.passphrase) throw cancelled();
  }
  return api("/api/register/finish", { method: "POST", json: body, wait: 30000 });
}

async function loginPasskey() {
  if (!window.PublicKeyCredential) throw new Error(tr("Dieser Browser unterstützt keine Passkeys. Bitte die Seite über HTTPS öffnen."));
  const view = location.hash;
  const { options, prf_salt } = await api("/api/login/begin", { method: "POST", wait: 15000 });
  const cred = await askBrowser("get", {
    ...options, challenge: b64u.decode(options.challenge),
    allowCredentials: (options.allowCredentials || []).map((c) => ({ ...c, id: b64u.decode(c.id) })),
    extensions: { prf: { eval: { first: b64u.decode(prf_salt) } } },
  }, view);
  const res = await api("/api/login/finish", { method: "POST", json: { credential: credToJSON(cred), prf_output: prfFirst(cred).output }, allow401: true, wait: 30000 });
  if (res.ok) return true;
  return unlockSheet(res.has_passphrase);
}

// ---------------------------------------------------------------- Sheets
function openSheet(html, onMount) {
  const root = $("#sheet-root");
  const bd = document.createElement("div");
  bd.className = "backdrop";
  bd.innerHTML = `<div class="sheet" role="dialog" aria-modal="true"><div class="grabber"></div>${html}</div>`;
  root.appendChild(bd);
  const close = () => bd.remove();
  bd.addEventListener("click", (e) => { if (e.target === bd && !bd.dataset.keep) close(); });
  $$("[data-close]", bd).forEach((b) => b.addEventListener("click", close));
  if (onMount) onMount(bd, close);
  return close;
}

// Ansicht gewechselt: Ein offenes Blatt gehört zur vorigen (sonst löscht „Löschen“ in der Liste noch den vorigen Beleg)
function closeSheets() {
  if (askBrowser.stop) askBrowser.stop();
  $$("#sheet-root .backdrop:not([data-keep])").forEach((b) => b.remove());
}

/** Ruft fn auf, sobald das Blatt weg ist, egal wodurch (Abbrechen, Klick daneben, Ansicht gewechselt) */
function onSheetGone(el, fn) {
  const o = new MutationObserver(() => { if (!el.isConnected) { o.disconnect(); fn(); } });
  o.observe($("#sheet-root"), { childList: true });
}

function sheetNav(title, left = tr("Abbrechen"), right = "") {
  return `<div class="navbar"><div class="row"><button class="navbtn" data-close>${esc(left)}</button>
    <div class="title-inline">${esc(title)}</div><span class="navbtn right">${right}</span></div></div>`;
}

function askPassphrase() {
  return new Promise((resolve) => {
    openSheet(`${sheetNav(tr("Passphrase festlegen"))}<main>
      <p class="section-foot">${tr("Dieses Gerät kann den Passkey nicht zur Verschlüsselung nutzen. Lege eine Passphrase (mind. 10 Zeichen) fest. Du brauchst sie bei der Anmeldung auf diesem Gerät.")}</p>
      <div class="section-title">${tr("Passphrase")}</div>
      <div class="group"><div class="cell"><input id="pp1" type="password" autocomplete="new-password" placeholder="${tr("Passphrase")}" class="left"></div>
      <div class="cell"><input id="pp2" type="password" autocomplete="new-password" placeholder="${tr("Wiederholen")}"></div></div>
      <div class="stack-gap"><p></p><button class="btn" id="ppok">${tr("Festlegen")}</button></div></main>`, (el, close) => {
      $$("input", el).forEach((i) => (i.style.textAlign = "left"));
      $("#ppok", el).onclick = () => {
        const a = $("#pp1", el).value, b = $("#pp2", el).value;
        if (a.length < 10) return toast(tr("Mindestens 10 Zeichen"));
        if (a !== b) return toast(tr("Die Eingaben stimmen nicht überein"));
        resolve(a); close();
      };
      onSheetGone(el, () => resolve(null)); // nach dem Festlegen ohne Wirkung
    });
  });
}

function unlockSheet(hasPassphrase) {
  return new Promise((resolve) => {
    openSheet(`${sheetNav(tr("Entsperren"))}<main>
      <p class="section-foot">${hasPassphrase ? tr("Gib deine Passphrase ein, um deine privaten Dokumente zu entschlüsseln.") : tr("Dieser Passkey ist noch nicht mit deinem Schlüssel verbunden. Gib einmalig deinen Wiederherstellungsschlüssel ein.")}</p>
      <div class="section-title">${hasPassphrase ? tr("Passphrase") : tr("Wiederherstellungsschlüssel")}</div>
      <div class="group"><div class="cell"><input id="ul" type="${hasPassphrase ? "password" : "text"}" autocomplete="off" autocapitalize="characters"></div></div>
      <div class="stack-gap"><p></p><button class="btn" id="ulok">${tr("Entsperren")}</button>
      ${hasPassphrase ? `<button class="linkbtn" id="ulrc">${tr("Stattdessen Wiederherstellungsschlüssel")}</button>` : ""}</div></main>`, (el, close) => {
      const input = $("#ul", el);
      input.style.textAlign = "left";
      let useRecovery = !hasPassphrase;
      const rc = $("#ulrc", el);
      if (rc) rc.onclick = () => { useRecovery = true; input.type = "text"; input.value = ""; $(".section-title", el).textContent = tr("Wiederherstellungsschlüssel"); rc.remove(); };
      $("#ulok", el).onclick = (e) => busy(e.currentTarget, async () => {
        await api("/api/unlock", { method: "POST", json: useRecovery ? { recovery_code: input.value } : { passphrase: input.value }, allow401: true });
        resolve(true); close();
      });
      onSheetGone(el, () => resolve(false)); // nach dem Entsperren ohne Wirkung
    });
  });
}

function showRecoveryCode(code) {
  return new Promise((resolve) => {
    openSheet(`<div class="navbar"><div class="row"><span class="navbtn"></span><div class="title-inline">${tr("Wiederherstellungsschlüssel")}</div><span class="navbtn"></span></div></div><main>
      <p class="section-foot">${tr("Bewahre diesen Schlüssel sicher auf, z.&nbsp;B. ausgedruckt oder im Passwort-Manager. Ohne ihn sind deine privaten Dokumente verloren, wenn du alle Passkeys verlierst. Niemand – auch kein Admin – kann sie sonst wiederherstellen.")}</p>
      <div class="section-title">${tr("Dein Schlüssel")}</div>
      <div class="group"><div class="code">${esc(code)}</div></div>
      <div class="stack-gap"><p></p><button class="btn secondary" id="rccopy">${tr("Kopieren")}</button>
      ${navigator.share ? `<button class="btn secondary" id="rcshare">${icon("share")} ${tr("Teilen")}</button>` : ""}
      <button class="btn" id="rcok" disabled>${tr("Ich habe ihn gesichert")}</button></div></main>`, (el, close) => {
      const saved = () => { $("#rcok", el).disabled = false; };
      $("#rccopy", el).onclick = () => navigator.clipboard.writeText(code).then(() => { toast(tr("Kopiert")); saved(); }, () => toast(tr("Kopieren nicht möglich")));
      const sh = $("#rcshare", el);
      if (sh) sh.onclick = () => navigator.share({ title: tr("SlipSnap Wiederherstellungsschlüssel"), text: code }).then(saved, () => { /* abgebrochen */ });
      setTimeout(() => { const b = $("#rcok", el); if (b) b.disabled = false; }, 4000);
      $("#rcok", el).onclick = () => { close(); resolve(); };
      el.dataset.keep = "1"; // wird nur einmal angezeigt: bleibt auch bei „Zurück“ oder einem Klick daneben offen
    });
  });
}

// ---------------------------------------------------------------- Zustand und Routing
const CAPTURE_FORM = { vis: "shared", ty: "", ca: "", t: "", dt: "" }; // Standard: für die ganze Familie
const state = { user: null, setupRequired: false, version: "", docs: null, summary: null, filter: "all", query: "", capture: [], shared: [],
  form: { ...CAPTURE_FORM }, uploads: [], picking: false, draft: null, place: null, back: "", last: null, build: "",
  filters: { year: "", month: "", category: "", doc_type: "", tag: "", owner: "", merchant: "", counted: "" }, ovOwner: "", ovMerchant: "", owners: {}, categories: null, types: null };

async function loadCategories(force = false) {
  if (!state.categories || force) state.categories = (await api("/api/categories")).categories;
  return state.categories;
}
async function loadTypes() {
  if (!state.types) ({ types: state.types, deposits: state.deposits } = await api("/api/docs/types"));
  return state.types;
}
function categoryOptions(selected, firstLabel = tr("Keine"), firstValue = "") {
  return `<option value="${firstValue}" ${selected === "" || selected == null ? "selected" : ""}>${esc(firstLabel)}</option>` +
    (state.categories || []).map((c) => `<option value="${c.id}" ${String(c.id) === String(selected) ? "selected" : ""}>${esc(trName(c.name))}</option>`).join("");
}
const dot = (color) => `<span class="dot" data-color="${esc(color || "#C7C7CC")}"></span>`;
function paintDots(root = document) { $$(".dot[data-color]", root).forEach((d) => (d.style.background = d.dataset.color)); }

async function refreshStatus() {
  const s = await api("/api/status", { allow401: true, wait: 6000 });
  state.setupRequired = s.setup_required; state.version = s.version; state.built = s.built;
  state.build = state.build || s.version; // mit dieser Version wurde die App geöffnet
  if (state.user && !s.user) throw loginNeeded();
  state.user = s.user; state.statusAt = Date.now();
}

// Sitzung weg (z. B. täglicher Neustart des Containers): nach dem Anmelden dort weitermachen, wo man war
function sessionLost() {
  if (!state.user) return;
  const mine = location.hash.startsWith("#/dokument/") && viewDoc.mine ? viewDoc.mine() : null;
  state.draft = mine && Object.keys(mine).length ? { id: location.hash.split("/")[2], mine } : null;
  state.back = location.hash;
  state.user = null;
  closeSheets(); route();
}

async function signedIn() {
  await loadShared(); // Geteiltes gleich abholen: im Cache fände es sonst der nächste Benutzer
  const other = state.last && state.last !== state.user.id;
  const open = state.capture.length || state.shared.length || state.uploads.length || state.draft;
  const back = (!other && (state.back || (state.shared.length && "#/erfassen"))) || "#/";
  state.back = "";
  if (other || (state.build !== state.version && !open)) {
    // Ganz neu laden: Jemand anderer soll nichts vom Vorigen vorfinden (Fotos, Eingaben, Suche), und nach einem
    // Update liefe sonst bis zum Beenden der App das alte Programm weiter
    history.replaceState(null, "", back);
    return location.reload();
  }
  if (location.hash === back) route(); else location.hash = back;
  resend();
}

// Zurück in der App oder im Netz: Fehlgeschlagenes wiederholen und die Sitzung gleich prüfen, nicht erst,
// wenn der Beleg schon fotografiert ist. Die Ansicht bleibt unberührt, solange die Kamera offen ist, ein
// Benutzerwechsel läuft (signedIn verwirft dabei offene Belege) oder der Wiederherstellungsschlüssel dasteht.
async function resume() {
  if (document.visibilityState !== "visible") return;
  shownAt = Date.now();
  const again = () => { const b = $("#retry"); if (b) b.click(); };
  if (!state.user || location.hash.startsWith("#/einladung/")) return again(); // Einladung: hier wechselt gleich der Benutzer
  if ((state.picking && $("#camIn")) || state.last !== state.user.id || $("#sheet-root [data-keep]")) return;
  const was = state.user.id;
  try {
    await refreshStatus();
    if (state.user.id !== was) return signedIn(); // in einem anderen Tab hat sich jemand anderer angemeldet
    again(); drawNotices(); resend();
    if ($("#home")) loadHome();
  } catch (e) { if (e.status === 401) toast(e.message); }
}
document.addEventListener("visibilitychange", resume);
window.addEventListener("online", resume);

// Hinweise für Administratoren über der Belegliste (app/health.py). Solche mit „once“ blendet dieser
// Browser aus, sobald ihr Ziel geöffnet wurde.
const SEEN_KEY = "slipsnap.notices";
function seenNotices() { try { return JSON.parse(localStorage.getItem(SEEN_KEY)) || []; } catch { return []; } }

function markNotices() {
  if (!state.user || !state.user.warnings) return;
  if (state.user.warnings.some((w) => w.href === location.hash)) state.statusAt = 0;  // danach ist es vielleicht behoben
  const seen = seenNotices();
  const ids = state.user.warnings.filter((w) => w.once && (seen.includes(w.id) || w.href === location.hash)).map((w) => w.id);
  try { localStorage.setItem(SEEN_KEY, JSON.stringify(ids)); } catch { /* Speicher gesperrt: Hinweis bleibt eben stehen */ }
}

function drawNotices() {
  const box = $("#notices");
  if (!box) return;
  const seen = seenNotices();
  const list = ((state.user && state.user.warnings) || []).filter((w) => !(w.once && seen.includes(w.id)));
  box.innerHTML = list.length ? `<div class="group">${list.map((w) => {
    const body = `<span class="badge-ico ${w.once ? "bg-orange" : "bg-red"}">${icon("shield")}</span>
      <div class="grow"><div class="${w.once ? "" : "warn"}">${esc(trMsg(w.title))}</div><div class="sub">${esc(trMsg(w.text))}</div></div>`;
    return w.href ? `<a class="cell indent" href="${esc(w.href)}">${body}${icon("chev", "chev")}</a>` : `<div class="cell indent">${body}</div>`;
  }).join("")}</div>` : "";
}

// Die App bleibt oft tagelang offen: beim Öffnen der Liste nachfragen, höchstens alle 5 Minuten
async function refreshNotices() {
  drawNotices();
  if (!$("#notices") || !state.user || !state.user.is_admin || Date.now() - state.statusAt < 5 * 60000) return;
  state.statusAt = Date.now();
  try {
    const { user } = await api("/api/status", { allow401: true });
    if (user && state.user) { state.user.warnings = user.warnings; drawNotices(); }
  } catch { /* offline: beim nächsten Mal */ }
}

function setTabs(active) {
  const bar = $("#tabbar");
  bar.classList.toggle("hidden", !active);
  document.body.classList.toggle("no-tabs", !active);
  document.body.dataset.tab = active || "";
  $$("a", bar).forEach((a) => a.classList.toggle("on", a.dataset.tab === active));
}

function render(html) { $("#app").innerHTML = html; window.scrollTo(0, 0); }

async function route() {
  const from = location.hash;
  try { await show(); }
  catch (e) { if (e.status !== 401 && location.hash === from) showFail($("#app"), e, route); }
}

async function show() {
  const hash = location.hash.replace(/^#/, "") || "/";
  const app = $("#app");
  if (state.user) state.last = state.user.id; else state.docs = state.favs = state.home = null;
  // Dokument aus der Liste geöffnet: Stelle merken, damit „Zurück“ wieder dort landet (nur auf direktem Weg)
  if (hash.startsWith("/dokument/")) { if ($("#list")) state.place = listPlace(); }
  else if (hash !== "/dokumente") state.place = null;
  // Startseite: Stelle und Monat merken, wenn man von dort in ein Dokument oder die Liste geht
  if (hash.startsWith("/dokument")) { if ($("#home")) state.homePlace = homePlace(); }
  else if (hash !== "/") state.homePlace = null;
  if (!hash.startsWith("/dokument/")) state.fromStart = hash === "/"; // „Zurück“ im Dokument führt dorthin, wo man es geöffnet hat
  if (state.sel) { state.sel = null; drawSelBar(); }
  markNotices();
  if (hash.startsWith("/einladung/")) return viewInvite(hash.split("/")[2]);
  if (!state.user) {
    if (state.setupRequired) return viewSetup();
    if (hash === "/wiederherstellen") return viewRecover();
    if (hash === "/backup-einspielen") return viewRestoreFresh();
    return viewLogin();
  }
  // fehlt start.js (z. B. mitten in einer Aktualisierung), bleibt die Dokumentenliste erreichbar
  if (hash === "/") return typeof viewStart === "function" && typeof WIDGETS === "object" ? viewStart() : viewDocs();
  if (hash === "/dokumente") return viewDocs();
  if (hash.startsWith("/dokument/")) return viewDoc(hash.split("/")[2]);
  if (hash === "/erfassen") return viewCapture();
  if (hash === "/geteilt") return location.replace("#/erfassen"); // holt die geteilten Dateien ab
  if (hash === "/uebersicht") return viewOverview();
  if (hash.split("?")[0] === "/trends") return viewTrends(new URLSearchParams(hash.split("?")[1] || ""));
  if (hash === "/kategorien") return viewCategories();
  if (hash === "/arten") return viewDocTypes();
  if (hash === "/papierkorb") return viewTrash();
  if (hash === "/protokoll") return viewAudit();
  if (hash === "/einstellungen") return viewSettings();
  if (hash === "/benutzer") return viewUsers();
  if (hash === "/passkeys") return viewPasskeys();
  if (hash === "/teilen") return viewShareSetup();
  if (hash === "/email-import" && state.user.is_admin) return viewMailAccounts();
  if (hash.startsWith("/email-import/") && state.user.is_admin) return viewMailImport(hash.split("/")[2]);
  if (hash === "/ki-erkennung" && state.user.is_admin) return viewAiSettings();
  if (hash === "/virenscan") return viewVirusScan();
  if (hash.split("?")[0] === "/backup" && state.user.is_admin) return viewBackup(new URLSearchParams(hash.split("?")[1] || ""));
  app.innerHTML = ""; location.hash = "#/";
}
window.addEventListener("hashchange", () => { closeSheets(); route(); });
history.scrollRestoration = "manual"; // die Stelle in der Liste stellt viewDocs selbst wieder her

// ---------------------------------------------------------------- Anmeldung, Einrichtung, Einladung
function hero(sub) {
  return `<div class="hero"><img src="/static/icons/icon-512.png" alt=""><h1>SlipSnap</h1><p>${sub}</p></div>`;
}

function viewLogin() {
  setTabs(null);
  render(`${hero(tr("Deine Dokumente. Verschlüsselt. Zuhause."))}
    <div class="auth-actions stack-gap"><button class="btn" id="login">${icon("key")} ${tr("Mit Passkey anmelden")}</button>
    <a class="linkbtn" href="#/wiederherstellen">${tr("Neues Gerät? Mit Wiederherstellungsschlüssel anmelden")}</a></div>`);
  $("#login").onclick = (e) => busy(e.currentTarget, async () => {
    if (await loginPasskey()) { await refreshStatus(); signedIn(); }
  });
}

function viewSetup() {
  setTabs(null);
  render(`${hero(tr("Willkommen! Lege das Administrator-Konto an. Die Anmeldung erfolgt per Passkey – ganz ohne Passwort."))}
    <main><div class="section-title">${tr("Administrator")}</div><div class="group">
      <div class="cell"><label for="dn">${tr("Name")}</label><input id="dn" autocomplete="name" placeholder="Rene"></div>
      <div class="cell"><label for="un">${tr("Benutzername")}</label><input id="un" autocomplete="username" autocapitalize="none" placeholder="rene"></div>
    </div><div class="section-foot">${tr("Benutzername: Buchstaben, Ziffern, Punkt, Binde- oder Unterstrich.")}</div>
    <div class="stack-gap"><p></p><button class="btn" id="go">${icon("key")} ${tr("Passkey erstellen")}</button>
    <a class="linkbtn" href="#/backup-einspielen">${tr("Stattdessen ein Backup wiederherstellen")}</a></div></main>`);
  $("#dn").oninput = () => { if (!$("#un").dataset.touched) $("#un").value = $("#dn").value.toLowerCase().replace(/[^a-z0-9._-]/g, ""); };
  $("#un").oninput = () => ($("#un").dataset.touched = "1");
  $("#go").onclick = (e) => busy(e.currentTarget, async () => {
    const res = await registerPasskey(() => api("/api/setup/begin", { method: "POST", json: { username: $("#un").value.trim(), display_name: $("#dn").value.trim() }, wait: 15000 }));
    await showRecoveryCode(res.recovery_code);
    await refreshStatus(); location.hash = "#/"; route();
  });
}

async function viewInvite(token) {
  setTabs(null);
  let info;
  try { info = await api("/api/invite/info", { method: "POST", json: { token }, wait: 15000 }); }
  catch (e) { if (e.offline) throw e; render(`${hero(esc(e.message))}<div class="auth-actions"><a class="btn secondary" href="#/">${tr("Zur Anmeldung")}</a></div>`); return; }
  render(`${hero(tr("Hallo {0}! Du wurdest zu SlipSnap eingeladen. Erstelle jetzt deinen Passkey für <b>{1}</b>.", esc(info.display_name), esc(info.username)))}
    <div class="auth-actions"><button class="btn" id="go">${icon("key")} ${tr("Passkey erstellen")}</button></div>`);
  $("#go").onclick = (e) => busy(e.currentTarget, async () => {
    const res = await registerPasskey(() => api("/api/invite/begin", { method: "POST", json: { token }, wait: 15000 }));
    await showRecoveryCode(res.recovery_code);
    await refreshStatus(); signedIn();
  });
}

function viewRecover() {
  setTabs(null);
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/">${icon("back")} ${tr("Zurück")}</a><div class="title-inline">${tr("Wiederherstellen|Konto")}</div><span class="navbtn"></span></div></div>
    <main><p class="section-foot">${tr("Melde dich mit deinem Wiederherstellungsschlüssel an. Danach erstellst du einen neuen Passkey für dieses Gerät.")}</p>
    <div class="section-title">${tr("Anmeldung")}</div><div class="group">
      <div class="cell"><label for="un">${tr("Benutzername")}</label><input id="un" autocapitalize="none" autocomplete="username"></div>
      <div class="cell"><label for="rc">${tr("Schlüssel")}</label><input id="rc" autocapitalize="characters" autocomplete="off" placeholder="XXXX-XXXX-…"></div>
    </div><div class="stack-gap"><p></p><button class="btn" id="go">${tr("Weiter")}</button></div></main>`);
  $("#go").onclick = (e) => busy(e.currentTarget, async () => {
    await api("/api/recover", { method: "POST", json: { username: $("#un").value.trim(), recovery_code: $("#rc").value }, allow401: true, wait: 30000 });
    viewNewPasskey();
  });
}

/** Mit dem Wiederherstellungsschlüssel angemeldet: Passkey für dieses Gerät anbieten. Als eigener Schritt, weil die Anmeldung
 *  schon gilt, auch wenn kein Passkey zustande kommt, und weil Browser die Abfrage nur direkt nach einem Tipp sicher zeigen. */
function viewNewPasskey() {
  render(`${hero(tr("Du bist angemeldet. Mit einem Passkey brauchst du den Wiederherstellungsschlüssel auf diesem Gerät nicht mehr."))}
    <div class="auth-actions"><button class="btn" id="newpk">${icon("key")} ${tr("Passkey erstellen")}</button>
    <button class="linkbtn" id="later">${tr("Später")}</button></div>`);
  // erst zum Schluss: sonst sähe der neue Benutzer bei „Zurück“ die offenen Belege des vorigen
  const back = () => done().catch((e) => toast(e.message)); // „Zurück“ statt „Später“
  const done = async () => { removeEventListener("hashchange", back); await refreshStatus(); signedIn(); };
  addEventListener("hashchange", back);
  $("#newpk").onclick = (e) => busy(e.currentTarget, async () => {
    await registerPasskey(addPasskey); toast(tr("Neuer Passkey gespeichert")); await done();
  });
  $("#later").onclick = (e) => busy(e.currentTarget, done);
}
const addPasskey = () => api("/api/passkeys/begin", { method: "POST", wait: 15000 });

// ---------------------------------------------------------------- Dokumentliste
function docTitle(d) { return d.meta.title || (d.meta.doc_type ? trName(d.meta.doc_type) : tr("Dokument")); }
function docDate(d) { return d.meta.doc_date || d.created_at.slice(0, 10); }

function thumbHtml(d) {
  const p = d.pages[0];
  if (p && p.has_thumb) return `<img class="thumb" loading="lazy" alt="" src="/api/docs/${d.id}/pages/1?thumb=true&v=${encodeURIComponent(d.updated_at || "")}-${p.size}">`;
  return `<span class="thumb">${icon(p && p.mime === "application/pdf" ? "pdf" : "doc")}</span>`;
}

// Herkunft: kleines Abzeichen am Händler-Symbol (wie kam das Dokument ins System?)
const ORIGINS = {
  mail: { label: () => tr("per E-Mail"), html: '<b>@</b>' },
  camera: { label: () => tr("mit der Kamera"), icon: "camera" },
  photo: { label: () => tr("als Bild hochgeladen"), icon: "photo" },
  pdf: { label: () => tr("als PDF hochgeladen"), html: "<b>PDF</b>" },
  share: { label: () => tr("über Teilen"), icon: "share" },
};
function originBadge(d) {
  const o = ORIGINS[d.origin];
  if (!o) return "";
  const label = tr("Erfasst {0}", o.label());
  return `<span class="origin o-${d.origin}" title="${label}" aria-label="${label}">${o.html || icon(o.icon)}</span>`;
}
const ORIGIN_NAMES = { camera: () => tr("Kamera"), photo: () => tr("Bild aus Galerie/Dateien"), pdf: () => tr("PDF hochgeladen"), share: () => tr("Teilen|Herkunft"), mail: () => tr("E-Mail") };
function originOptions(cur) {
  return (cur ? "" : `<option value="" selected>${tr("Unbekannt")}</option>`)
    + Object.entries(ORIGIN_NAMES).map(([k, v]) => `<option value="${k}"${k === cur ? " selected" : ""}>${v()}</option>`).join("");
}
function leadWithOrigin(d) { return `<span class="lead">${leadHtml(d)}${originBadge(d)}</span>`; }

// Händler-Symbol: Initialen in der Kategoriefarbe (ohne Kategorie: feste Farbe je Händler)
const MONO_COLORS = ["#FF9500", "#007AFF", "#34C759", "#AF52DE", "#FF2D55", "#5856D6", "#00C7BE", "#FF3B30", "#A2845E"];
function leadHtml(d) {
  const t = (d.meta.merchant || d.meta.title || "").trim();
  if (!t) return thumbHtml(d);
  const words = t.replace(/[^\p{L}\p{N} ]/gu, " ").split(/\s+/).filter(Boolean);
  const ini = (words.length > 1 ? words[0][0] + words[1][0] : (words[0] || t).slice(0, 1)).toUpperCase();
  let h = 0;
  for (const ch of t.toLowerCase()) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  const color = d.category && d.category.color ? d.category.color : MONO_COLORS[h % MONO_COLORS.length];
  return `<span class="mono" data-color="${esc(color)}">${esc(ini)}</span>`;
}

function paintMono(root = document) {
  $$(".mono[data-color]", root).forEach((m) => { m.style.setProperty("--c", m.dataset.color); });
}

async function viewDocs() {
  setTabs("docs");
  state.sel = null;
  drawSelBar();
  render(`<div class="navbar large"><h1>${tr("Dokumente")}</h1>
    <label class="search">${icon("search")}<input id="q" type="search" placeholder="${tr("Suchen, z. B. Spar Dezember über 50 €")}" value="${esc(state.query)}"></label>
    <div class="segmented" id="seg"><button data-f="all">${tr("Alle")}</button><button data-f="private">${tr("Nur für mich")}</button><button data-f="shared">${tr("Für alle")}</button></div>
    <div class="chips" id="chips"></div></div>
    <div id="notices"></div>
    <main id="list">${skeletonList()}</main>`);
  refreshNotices();
  $$("#seg button").forEach((b) => {
    b.classList.toggle("on", b.dataset.f === state.filter);
    b.onclick = () => { state.filter = b.dataset.f; $$("#seg button").forEach((x) => x.classList.toggle("on", x === b)); loadDocs(); };
  });
  // Zurück aus einem Dokument: die schon geladene Liste sofort an derselben Stelle zeigen, frische Daten kommen gleich nach.
  // Nach „Sichern“ wird stattdessen der gesicherte Beleg gezeigt (state.flash).
  if (state.place && !state.flash && state.docs && state.docsKey === docParams().toString()) { drawChips(); drawList(); toPlace(state.place); }
  state.place = null;
  Promise.all([loadCategories().catch(() => {}), loadFavs()]).then(drawChips);
  $("#q").oninput = (e) => {
    state.query = e.target.value;
    clearTimeout(viewDocs._t);
    viewDocs._t = setTimeout(() => { drawChips(); loadDocs(); }, 250);
  };
  await loadDocs();
}

function docParams() {
  const params = new URLSearchParams();
  if (state.query.trim()) params.set("q", state.query.trim());
  if (state.filter !== "all") params.set("visibility", state.filter);
  for (const [k, v] of Object.entries(state.filters)) if (v !== "" && v != null) params.set(k, v);
  return params;
}

// Stelle in der Liste: oberste sichtbare Zeile und ihr Abstand zum Rand (stimmt auch, wenn darüber etwas dazukommt)
function listPlace() {
  const row = $$("#list .swipe").find((r) => r.getBoundingClientRect().bottom > 0);
  return { y: scrollY, id: row && row.dataset.id, top: row && row.getBoundingClientRect().top };
}
function toPlace({ y, id, top }) {
  const row = y && id && $(`#list .swipe[data-id="${CSS.escape(id)}"]`);
  if (row) scrollBy(0, row.getBoundingClientRect().top - top); else scrollTo(0, y);
}

async function loadDocs(quiet = false) {
  clearTimeout(loadDocs._t);
  const seq = (loadDocs.seq = (loadDocs.seq || 0) + 1), key = docParams().toString();
  try {
    const qs = withLang(key), res = await api("/api/docs" + (qs ? `?${qs}` : ""));
    if (seq !== loadDocs.seq) return; // späte Antwort auf eine ältere Suche
    const place = key === state.docsKey && !state.flash && $("#list .swipe") ? listPlace() : null;
    state.docs = res.documents; state.summary = res.summary; state.smart = res.query; state.docsKey = key;
    if (res.uncategorized !== state.uncat) { state.uncat = res.uncategorized; drawChips(); }
    if (state.sel) { const ids = new Set(state.docs.map((d) => d.id)); state.sel = new Set([...state.sel].filter((id) => ids.has(id))); drawSelBar(); }
    drawList();
    if (place) toPlace(place);
  } catch (e) {
    if (seq !== loadDocs.seq || !$("#list")) return;
    // Nie „Noch keine Dokumente“ zeigen, nur weil der Server nicht antwortet
    if (key !== state.docsKey || !$("#list .swipe")) return showFail($("#list"), e, () => loadDocs());
    if (!quiet) toast(e.message); // die Liste am Schirm stimmt noch, nur das Auffrischen ging nicht
  }
  // Solange Texte erkannt werden, Liste gelegentlich aktualisieren
  if ((state.docs || []).some((d) => d.ocr_status === "pending") && location.hash === "#/dokumente") {
    loadDocs._t = setTimeout(() => loadDocs(true), 4000);
  }
}

// Wischgesten in der Liste: nach links = Teilen/Löschen, nach rechts = Sichtbarkeit umschalten
function initSwipe(list) {
  let open = null;
  const close = (sw) => { if (!sw) return; const a = $("a", sw); a.style.transition = ""; a.style.transform = ""; sw.classList.remove("open-l", "open-r"); if (open === sw) open = null; };
  $$(".swipe", list).forEach((sw) => {
    const a = $("a", sw);
    const own = sw.dataset.own === "1";
    const rightW = $(".sw-r", sw).children.length * 76;
    let x0 = 0, y0 = 0, dx = 0, mode = null, base = 0;
    a.addEventListener("touchstart", (e) => {
      if (open && open !== sw) close(open);
      const t = e.touches[0]; x0 = t.clientX; y0 = t.clientY; dx = 0; mode = null;
      base = sw.classList.contains("open-r") ? -rightW : 0;
      a.style.transition = "none";
    }, { passive: true });
    a.addEventListener("touchmove", (e) => {
      const t = e.touches[0]; const mx = t.clientX - x0, my = t.clientY - y0;
      if (!mode) { if (Math.abs(mx) < 8 && Math.abs(my) < 8) return; mode = Math.abs(mx) > Math.abs(my) ? "h" : "v"; }
      if (mode !== "h") return;
      e.preventDefault();
      dx = base + mx;
      if (dx > 0 && !own) dx = 0;
      if (dx > 0) dx = Math.min(dx, 120);
      if (dx < -rightW) dx = -rightW - Math.sqrt(-rightW - dx) * 2;
      a.style.transform = `translateX(${dx}px)`;
      sw.classList.toggle("show-l", dx > 0);
      sw.classList.toggle("show-r", dx < 0);
    }, { passive: false });
    a.addEventListener("touchend", () => {
      a.style.transition = "";
      if (mode !== "h") return;
      sw.dataset.swiped = "1"; setTimeout(() => delete sw.dataset.swiped, 350);
      if (dx > 72) { a.style.transform = ""; runAct(sw, "vis"); return; }
      if (dx < -48) { a.style.transform = `translateX(${-rightW}px)`; sw.classList.add("open-r"); open = sw; haptic(); return; }
      close(sw);
    });
    a.addEventListener("click", (e) => {
      if (sw.dataset.swiped || sw.classList.contains("open-r")) { e.preventDefault(); close(sw); }
    });
    $$("[data-act]", sw).forEach((b) => (b.onclick = () => runAct(sw, b.dataset.act)));
  });
}

async function runAct(sw, act) {
  const id = sw.dataset.id;
  const a = $("a", sw);
  if (act === "share") {
    a.style.transform = ""; sw.classList.remove("open-r");
    toast(tr("Datei wird vorbereitet…"));
    try { offerFile(await fetchFile(pdfUrl(id, "download=true"))); } catch (e) { toast(e.message); }
    return;
  }
  if (act === "del") {
    sw.classList.add("removing");
    try {
      await api(`/api/docs/${id}`, { method: "DELETE" });
      haptic();
      state.docs = (state.docs || []).filter((d) => d.id !== id);
      setTimeout(() => { drawList(); toast(tr("In den Papierkorb verschoben")); }, 220);
    } catch (e) { sw.classList.remove("removing"); a.style.transform = ""; toast(e.message); }
    return;
  }
  if (act === "vis") {
    const to = sw.dataset.vis === "private" ? "shared" : "private";
    try {
      await api(`/api/docs/${id}`, { method: "PATCH", json: { visibility: to } });
      haptic();
      toast(to === "shared" ? tr("Für alle sichtbar") : tr("Nur für dich sichtbar"));
      loadDocs();
    } catch (e) { toast(e.message); }
  }
}

function skeletonList(n = 6) {
  return `<div class="section-title"><span class="sk sk-line w-s"></span></div><div class="group">${Array.from({ length: n }, (_, i) => `
    <div class="cell doc-cell indent"><span class="sk sk-tile"></span><div class="grow"><span class="sk sk-line w-${["l", "m", "xl"][i % 3]}"></span>
    <span class="sk sk-line small w-${["m", "s", "m"][i % 3]}"></span></div><span class="sk sk-line w-a"></span></div>`).join("")}</div>`;
}

function drawList() {
  const list = $("#list");
  if (!list || !state.docs) return;
  const docs = state.docs;
  const smart = state.smart && state.query.trim() ? `<div class="smart-hint">${icon("search")}<span>${tr("Gesucht: {0}", state.smart.labels.map((l) => `<b>${esc(l)}</b>`).join(" · "))}</span></div>` : "";
  const filtered = state.query.trim() || state.filter !== "all" || Object.values(state.filters).some((v) => v !== "");
  if (!docs.length) {
    if (state.sel) { state.sel = null; drawSelBar(); }
    list.innerHTML = smart + `<div class="empty">${icon("receipt", "big")}<h2>${filtered ? tr("Nichts gefunden") : tr("Noch keine Dokumente")}</h2>
      <p>${filtered ? tr("Versuche einen anderen Suchbegriff oder Filter.") : tr("Fotografiere einen Kassenbon oder lade eine Rechnung hoch.")}</p>
      ${filtered ? "" : `<a class="btn primary-cta" href="#/erfassen">${icon("camera")} ${tr("Ersten Beleg scannen")}</a>`}</div>`;
    return;
  }
  const groups = new Map();
  for (const d of docs) {
    const [y, m] = docDate(d).split("-");
    const key = `${monthName(+m - 1)} ${y}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(d);
  }
  const qs = withLang(docParams().toString());
  const sel = state.sel;
  const allSel = sel && docs.every((d) => sel.has(d.id));
  const sum = sel ? `<div class="summary row-between"><button class="inline-link" id="selall">${allSel ? tr("Keine auswählen") : tr("Alle auswählen")}</button>
    <button class="inline-link strong" id="seldone">${tr("Fertig")}</button></div>`
    : state.summary ? `<div class="summary row-between"><span>${state.summary.count === 1 ? tr("1 Dokument") : tr("{0} Dokumente", state.summary.count)}${Number(state.summary.total) ? ` · ${fmtAmount(state.summary.total, "EUR")}` : ""}</span>
    <span class="links"><button class="inline-link" id="selstart">${icon("check")} ${tr("Auswählen")}</button>
    <a class="inline-link" href="${esc(`/api/docs/export.zip${qs ? `?${qs}` : ""}`)}" data-file>${icon("archive")} ${tr("Als ZIP")}</a></span></div>` : "";
  list.innerHTML = smart + sum + [...groups].map(([k, items]) => `<div class="section-title">${esc(k)}</div><div class="group">${items.map((d) => `
    <div class="swipe" data-id="${d.id}" data-vis="${d.visibility}" data-own="${d.is_owner ? 1 : 0}" data-del="${d.is_owner || state.user.is_admin ? 1 : 0}">
    ${d.is_owner ? `<div class="sw-bg sw-l"><button data-act="vis" class="${d.visibility === "private" ? "bg-indigo" : "bg-gray"}">${icon(d.visibility === "private" ? "people" : "lock")}<span>${d.visibility === "private" ? tr("Für alle") : tr("Nur für mich")}</span></button></div>` : ""}
    <div class="sw-bg sw-r"><button data-act="share" class="bg-blue">${icon("share")}<span>${tr("Teilen")}</span></button>${d.is_owner || state.user.is_admin ? `<button data-act="del" class="bg-red">${icon("trash")}<span>${tr("Löschen")}</span></button>` : ""}</div>
    <a class="cell doc-cell indent${sel ? " picking" : ""}${sel && sel.has(d.id) ? " picked" : ""}" href="#/dokument/${d.id}"${sel ? ` role="checkbox" aria-checked="${sel.has(d.id)}"` : ""}>${sel ? `<span class="pick">${icon("check")}</span>` : ""}${leadWithOrigin(d)}
      <div class="grow"><div class="row-between"><span class="title ellipsis">${esc(docTitle(d))}</span><span class="amount${d.meta.uncounted ? " uncounted" : ""}">${fmtAmount(d.meta.amount, d.meta.currency)}</span></div>
      <div class="meta">${d.visibility === "private" ? icon("lock") : icon("people")}<span>${esc(fmtDate(docDate(d)))}</span>
      ${d.category ? `${dot(d.category.color)}<span class="ellipsis">${esc(trName(d.category.name))}</span>` : ""}
      ${d.category ? "" : `<span class="pill">${esc(trName(d.meta.doc_type))}</span>`}${d.ocr_status === "pending" ? `<span class="pill working">${tr("Text wird erkannt…")}</span>` : ""}${d.same_file ? `<span class="pill warn">${tr("Doppelt")}</span>` : ""}${d.meta.uncounted ? `<span class="pill">${tr("Nicht mitgezählt")}</span>` : ""}${d.is_owner ? "" : `<span>· ${esc(d.owner.name)}</span>`}</div></div>
      ${sel ? "" : icon("chev", "chev")}</a></div>`).join("")}</div>`).join("");
  paintDots(list);
  paintMono(list);
  if (sel) initPick(list); else initSwipe(list);
  const st = $("#selstart", list);
  if (st) st.onclick = () => { state.sel = new Set(); haptic(); drawList(); drawSelBar(); };
  if (state.flash) {
    const row = $(`.swipe[data-id="${CSS.escape(state.flash)}"]`, list);
    state.flash = null;
    if (row) { row.scrollIntoView({ block: "center" }); row.classList.add("flash"); setTimeout(() => row.classList.remove("flash"), 2200); }
  }
}

// Mehrfachauswahl: mehreren Dokumenten auf einmal eine Kategorie geben
function initPick(list) {
  $$(".swipe", list).forEach((sw) => {
    $("a", sw).onclick = (e) => {
      e.preventDefault();
      const id = sw.dataset.id;
      if (state.sel.has(id)) state.sel.delete(id); else state.sel.add(id);
      haptic(); drawList(); drawSelBar();
    };
  });
  $("#seldone", list).onclick = () => { state.sel = null; drawList(); drawSelBar(); };
  $("#selall", list).onclick = () => {
    const docs = state.docs || [];
    state.sel = docs.every((d) => state.sel.has(d.id)) ? new Set() : new Set(docs.map((d) => d.id));
    drawList(); drawSelBar();
  };
}

function drawSelBar() {
  let bar = $("#selbar");
  if (!state.sel) {
    if (bar) bar.parentNode.removeChild(bar);
    document.body.classList.toggle("selecting", false);
    return;
  }
  if (!bar) { bar = document.createElement("div"); bar.id = "selbar"; bar.className = "selbar"; document.body.appendChild(bar); }
  document.body.classList.toggle("selecting", true);
  const n = state.sel.size;
  bar.innerHTML = `<span class="count">${n ? tr("{0} ausgewählt", n) : tr("Dokumente antippen")}</span>
    <button class="btn secondary" id="selcnt" ${n ? "" : "disabled"}>${tr("Mitzählen")}</button>
    <button class="btn" id="selcat" ${n ? "" : "disabled"}>${tr("Kategorie")}</button>`;
  $("#selcat", bar).onclick = bulkCategorySheet;
  $("#selcnt", bar).onclick = bulkCountedSheet;
}

async function bulkCategorySheet() {
  const ids = [...(state.sel || [])];
  if (!ids.length) return;
  const cats = await loadCategories();
  const nocat = state.filters.category === "none";
  openSheet(`${sheetNav(ids.length === 1 ? tr("1 Dokument") : tr("{0} Dokumente", ids.length), tr("Abbrechen"))}<main>
    <div class="section-title">${tr("Kategorie zuweisen")}</div><div class="group">
    ${cats.map((c) => `<button class="cell" data-cat="${c.id}">${dot(c.color)}<span class="grow left">${esc(trName(c.name))}</span></button>`).join("")}</div>
    ${nocat ? "" : `<div class="section-title"></div><div class="group"><button class="cell destructive" data-cat="">${tr("Kategorie entfernen")}</button></div>`}</main>`, (el, close) => {
    paintDots(el);
    $$("[data-cat]", el).forEach((b) => (b.onclick = () => busy(b, async () => {
      const cid = b.dataset.cat ? Number(b.dataset.cat) : null;
      await api("/api/docs/category", { method: "POST", json: { ids, category_id: cid } });
      const cat = cats.find((c) => c.id === cid);
      close(); haptic();
      toast(cat ? `${ids.length === 1 ? tr("1 Dokument") : tr("{0} Dokumente", ids.length)} → ${trName(cat.name)}` : tr("Kategorie entfernt"));
      state.sel = null; drawSelBar();
      await loadDocs();
    })));
  });
}

// Mehrere Belege aus Summen und Statistiken nehmen (z. B. ausgelegtes Geld) oder wieder mitzählen
function bulkCountedSheet() {
  const ids = [...(state.sel || [])];
  if (!ids.length) return;
  const n = ids.length === 1 ? tr("1 Dokument") : tr("{0} Dokumente", ids.length);
  openSheet(`${sheetNav(n, tr("Abbrechen"))}<main>
    <div class="section-title">${tr("In Summen und Statistiken")}</div><div class="group">
    <button class="cell" data-u="1"><span class="grow left">${tr("Nicht mitzählen")}</span></button>
    <button class="cell" data-u="0"><span class="grow left">${tr("Wieder mitzählen")}</span></button></div>
    <div class="section-foot">${tr("Für Belege, die du nur aufbewahrst, z. B. ausgelegtes Geld, das du zurückbekommst. Die Dokumente bleiben gespeichert und durchsuchbar.")}</div></main>`, (el, close) => {
    $$("[data-u]", el).forEach((b) => (b.onclick = () => busy(b, async () => {
      const uncounted = b.dataset.u === "1";
      await api("/api/docs/counted", { method: "POST", json: { ids, uncounted } });
      close(); haptic();
      toast(uncounted ? tr("{0} nicht mitgezählt", n) : tr("{0} wieder mitgezählt", n));
      state.sel = null; drawSelBar();
      await loadDocs();
    })));
  });
}

async function loadFavs() {
  if (state.favs) return state.favs;
  try { state.favs = (await api("/api/filters")).filters; } catch { /* nächstes Mal wieder versuchen */ }
  return state.favs;
}

function applyParams(qs) {
  const p = new URLSearchParams(qs);
  state.query = p.get("q") || "";
  state.filter = p.get("visibility") || "all";
  for (const k of Object.keys(state.filters)) state.filters[k] = p.get(k) || "";
  const q = $("#q"); if (q) q.value = state.query;
  $$("#seg button").forEach((x) => x.classList.toggle("on", x.dataset.f === state.filter));
  drawChips(); loadDocs();
}

function saveFavSheet() {
  const params = docParams().toString();
  const { year, merchant, tag } = state.filters;
  const suggestion = (state.query.trim() || (year || merchant ? `${merchant || tag || tr("Belege")} ${year}`.trim() : "")).slice(0, 40);
  openSheet(`${sheetNav(tr("Als Favorit merken"), tr("Abbrechen"), `<button class="navbtn right" id="ok">${tr("Sichern")}</button>`)}<main>
    <div class="section-title"></div><div class="group"><div class="cell"><input id="fn" class="left" placeholder="${tr("Name, z. B. Steuer 2026")}" maxlength="40" value="${esc(suggestion)}"></div></div>
    <div class="section-foot">${tr("Speichert die aktuelle Suche und alle Filter. Nur du siehst deine Favoriten.")}</div></main>`, (el, close) => {
    const go = (e) => busy(e.currentTarget || $("#ok", el), async () => {
      const name = $("#fn", el).value.trim();
      if (!name) { toast(tr("Bitte einen Namen eingeben")); return; }
      const fav = await api("/api/filters", { method: "POST", json: { name, params } });
      state.favs = [...(state.favs || []), fav]; close(); drawChips(); toast(tr("Favorit gespeichert"));
    });
    $("#ok", el).onclick = go;
    $("#fn", el).onkeydown = (e) => { if (e.key === "Enter") go(e); };
    setTimeout(() => $("#fn", el).focus(), 50);
  });
}

function drawChips() {
  const el = $("#chips");
  if (!el) return;
  const f = state.filters;
  const cat = (state.categories || []).find((c) => String(c.id) === String(f.category));
  const chips = [];
  if (f.year) chips.push(["year", f.month ? `${monthName(f.month - 1)} ${f.year}` : String(f.year)]);
  else if (f.month) chips.push(["month", monthName(f.month - 1)]);
  if (f.category && f.category !== "none") chips.push(["category", cat ? trName(cat.name) : tr("Kategorie")]);
  if (f.doc_type) chips.push(["doc_type", trName(f.doc_type)]);
  if (f.tag) chips.push(["tag", `#${f.tag}`]);
  if (f.owner) chips.push(["owner", state.owners[f.owner] || tr("Person")]);
  if (f.merchant) chips.push(["merchant", f.merchant]);
  if (f.counted) chips.push(["counted", f.counted === "no" ? tr("Nicht mitgezählt") : tr("Nur mitgezählte")]);
  const cur = docParams().toString();
  const favs = state.favs || [];
  const isFav = favs.some((x) => x.params === cur);
  const nocat = f.category === "none";
  el.innerHTML = `<button class="chip filter" id="fbtn">${icon("filter")} ${tr("Filter")}</button>` +
    `<button class="chip nocat ${nocat ? "on" : ""}" id="nocat" aria-pressed="${nocat}">${tr("Ohne Kategorie")}${state.uncat ? ` <span class="sub">${state.uncat}</span>` : ""}</button>` +
    favs.map((x) => `<button class="chip fav ${x.params === cur ? "on" : ""}" data-fav="${x.id}">${icon("star")} ${esc(x.name)}</button>`).join("") +
    (isFav ? "" : chips.map(([k, label]) => `<button class="chip on" data-k="${k}">${esc(label)} ${icon("x")}</button>`).join("")) +
    (cur && !isFav ? `<button class="chip filter" id="favadd">${icon("star")} ${tr("Merken")}</button>` : "");
  $("#fbtn").onclick = filterSheet;
  $("#nocat").onclick = () => { f.category = nocat ? "" : "none"; drawChips(); loadDocs(); };
  const add = $("#favadd", el);
  if (add) add.onclick = saveFavSheet;
  $$(".chip[data-fav]", el).forEach((b) => (b.onclick = () => {
    const x = favs.find((y) => String(y.id) === b.dataset.fav);
    applyParams(x.params === cur ? "" : x.params);
  }));
  $$(".chip[data-k]", el).forEach((b) => (b.onclick = () => {
    if (b.dataset.k === "year") { f.year = ""; f.month = ""; } else f[b.dataset.k] = "";
    drawChips(); loadDocs();
  }));
}

async function filterSheet() {
  const [cats, types, ov] = await Promise.all([loadCategories(), loadTypes(), api("/api/docs/overview")]);
  ov.owners.forEach((o) => { state.owners[o.id] = o.name; });
  const f = state.filters;
  const years = ov.years.map((y) => y.year);
  openSheet(`${sheetNav(tr("Filter"), tr("Abbrechen"), `<button class="navbtn right" id="ok">${tr("Anwenden")}</button>`)}<main>
    <div class="section-title">${tr("Zeitraum")}</div><div class="group">
      <div class="cell"><label for="fy">${tr("Jahr")}</label><select id="fy"><option value="">${tr("Alle")}</option>${years.map((y) => `<option ${String(y) === String(f.year) ? "selected" : ""}>${y}</option>`).join("")}</select></div>
      <div class="cell"><label for="fm">${tr("Monat")}</label><select id="fm"><option value="">${tr("Alle")}</option>${MONTHS.map((_, i) => `<option value="${i + 1}" ${String(i + 1) === String(f.month) ? "selected" : ""}>${monthName(i)}</option>`).join("")}</select></div>
    </div>
    <div class="section-title">${tr("Einordnung")}</div><div class="group">
      <div class="cell"><label for="fc">${tr("Kategorie")}</label><select id="fc">${categoryOptions(f.category, tr("Alle"), "")}<option value="none" ${f.category === "none" ? "selected" : ""}>${tr("Ohne Kategorie")}</option></select></div>
      <div class="cell"><label for="ft">${tr("Art")}</label><select id="ft"><option value="">${tr("Alle")}</option>${types.map((t) => `<option value="${esc(t)}" ${t === f.doc_type ? "selected" : ""}>${esc(trName(t))}</option>`).join("")}</select></div>
      <div class="cell"><label for="fg">${tr("Schlagwort")}</label><select id="fg"><option value="">${tr("Alle")}</option>${ov.tags.map((t) => `<option ${t.name === f.tag ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></div>
      <div class="cell"><label for="fh">${tr("Händler")}</label><select id="fh"><option value="">${tr("Alle")}</option>${(ov.merchants || []).map((m) => `<option ${m.name.toLowerCase() === (f.merchant || "").toLowerCase() ? "selected" : ""}>${esc(m.name)}</option>`).join("")}</select></div>
      <div class="cell"><label for="fn">${tr("Mitzählen")}</label><select id="fn"><option value="">${tr("Alle")}</option><option value="yes" ${f.counted === "yes" ? "selected" : ""}>${tr("Nur mitgezählte")}</option><option value="no" ${f.counted === "no" ? "selected" : ""}>${tr("Nur nicht mitgezählte")}</option></select></div>
      ${ov.owners.length > 1 ? `<div class="cell"><label for="fo">${tr("Person")}</label><select id="fo"><option value="">${tr("Alle")}</option>${ov.owners.map((o) => `<option value="${o.id}" ${String(o.id) === String(f.owner) ? "selected" : ""}>${esc(o.name)}</option>`).join("")}</select></div>` : ""}
    </div>
    ${(state.favs || []).length ? `<div class="section-title">${tr("Favoriten")}</div><div class="group">${state.favs.map((x) => `
      <div class="cell"><span class="grow ellipsis">${esc(x.name)}</span><button class="navbtn destructive-text" data-delfav="${x.id}">${tr("Entfernen")}</button></div>`).join("")}</div>` : ""}
    <div class="stack-gap"><p></p><button class="btn secondary" id="reset">${tr("Alle Filter zurücksetzen")}</button></div></main>`, (el, close) => {
    $$("[data-delfav]", el).forEach((b) => (b.onclick = () => busy(b, async () => {
      await api(`/api/filters/${b.dataset.delfav}`, { method: "DELETE" });
      state.favs = state.favs.filter((x) => String(x.id) !== b.dataset.delfav);
      b.closest(".cell").remove(); drawChips();
    })));
    $("#ok", el).onclick = () => {
      Object.assign(f, { year: $("#fy", el).value, month: $("#fm", el).value, category: $("#fc", el).value, doc_type: $("#ft", el).value, tag: $("#fg", el).value, merchant: $("#fh", el).value, counted: $("#fn", el).value, owner: $("#fo", el) ? $("#fo", el).value : "" });
      close(); drawChips(); loadDocs();
    };
    $("#reset", el).onclick = () => { Object.assign(f, { year: "", month: "", category: "", doc_type: "", tag: "", owner: "", merchant: "", counted: "" }); close(); drawChips(); loadDocs(); };
  });
}

// ---------------------------------------------------------------- Übersicht
async function viewOverview() {
  setTabs("overview");
  render(`<div class="navbar large"><h1>${tr("Auswertung")}</h1>${statTabs("overview")}<div class="segmented hidden" id="ovseg"></div></div><main id="ov"><div class="empty"><span class="spinner dark"></span></div></main>`);
  let ov;
  const oq = new URLSearchParams(), seq = (viewOverview.seq = (viewOverview.seq || 0) + 1);
  if (state.ovOwner) oq.set("owner", state.ovOwner);
  if (state.ovMerchant) oq.set("merchant", state.ovMerchant);
  try { ov = await api(`/api/docs/overview${oq.toString() ? `?${oq}` : ""}`); }
  catch (e) { if (seq === viewOverview.seq && $("#ov")) showFail($("#ov"), e, viewOverview); return; }
  if (seq !== viewOverview.seq) return; // inzwischen andere Person oder anderer Händler gewählt
  ov.owners.forEach((o) => { state.owners[o.id] = o.name; });
  if (state.ovOwner && !ov.owners.some((o) => String(o.id) === String(state.ovOwner))) { state.ovOwner = ""; return viewOverview(); }
  const seg = $("#ovseg");
  if (ov.owners.length > 1) {
    seg.classList.remove("hidden");
    seg.innerHTML = `<button data-o="">${tr("Gesamt|Personen")}</button>${ov.owners.map((o) => `<button data-o="${o.id}">${esc(o.is_me ? tr("{0} (ich)", o.name) : o.name)}</button>`).join("")}`;
    $$("button", seg).forEach((b) => {
      b.classList.toggle("on", b.dataset.o === String(state.ovOwner));
      b.onclick = () => { state.ovOwner = b.dataset.o; viewOverview(); };
    });
  }
  const other = ov.owners.find((o) => String(o.id) === String(state.ovOwner) && !o.is_me);
  const go = (filters) => { Object.assign(state.filters, { year: "", month: "", category: "", doc_type: "", tag: "", owner: state.ovOwner, merchant: state.ovMerchant, counted: "" }, filters); state.query = ""; location.hash = "#/dokumente"; };
  const cell = (attrs, left, count, total) => `<button class="cell" ${attrs}>${left}<span class="value">${count}${Number(total) ? ` · ${fmtAmount(total, "EUR")}` : ""}</span>${icon("chev", "chev")}</button>`;
  const TOP = 8;
  const mcell = (m, i) => `<button class="cell${i >= TOP ? " more-m hidden" : ""}" data-h="${esc(m.name)}"><span class="grow ellipsis">${esc(m.name)}</span><span class="value">${m.count}${Number(m.total) ? ` · ${fmtAmount(m.total, "EUR")}` : ""}</span>${icon("chev", "chev")}</button>`;
  const merchantBar = state.ovMerchant ? `<div class="chips wrap"><button class="chip on" id="mclear">${esc(ov.merchant)} ${icon("x")}</button></div>
    <div class="group"><button class="cell" id="mlist"><span class="grow">${tr("Alle Belege von {0}", esc(ov.merchant))}</span>${icon("chev", "chev")}</button></div>` : "";
  const merchantSec = !state.ovMerchant && ov.merchants.length ? `<div class="section-title">${tr("Händler|Mehrzahl")}</div><div class="group" id="mgroup">
      ${ov.merchants.map(mcell).join("")}
      ${ov.merchants.length > TOP ? `<button class="cell action" id="mmore"><span class="grow">${tr("Alle {0} Händler anzeigen", ov.merchants.length)}</span></button>` : ""}</div>
      <div class="section-foot">${tr("Tippen zeigt die Übersicht nur für diesen Händler.")}</div>` : "";
  $("#ov").innerHTML = state.ovMerchant && !ov.summary.count ? merchantBar : !ov.summary.count ? `<div class="empty">${icon("chart", "big")}<h2>${tr("Noch nichts da")}</h2><p>${tr("Sobald Dokumente erfasst sind, siehst du hier Jahre, Monate und Kategorien.")}</p></div>` : `
    ${merchantBar}
    <div class="stats"><div><b>${ov.summary.count}</b><span>${tr("Dokumente")}</span></div><div><b>${fmtAmount(ov.summary.total, "EUR") || "–"}</b><span>${tr("Summe")}</span></div></div>
    ${ov.uncounted && ov.uncounted.count ? `<div class="group"><button class="cell" id="uncnt"><span class="grow">${tr("Nicht mitgezählt")}</span><span class="value">${ov.uncounted.count}${Number(ov.uncounted.total) ? ` · ${fmtAmount(ov.uncounted.total, "EUR")}` : ""}</span>${icon("chev", "chev")}</button></div>
      <div class="section-foot">${tr("Aufbewahrte Belege, z. B. ausgelegtes Geld. Ihre Beträge fehlen in allen Summen, Trends und Produkten.")}</div>` : ""}
    ${other ? `<div class="section-foot">${tr("Nur Dokumente, die {0} für alle freigegeben hat. Private Dokumente anderer sind nicht sichtbar.", esc(other.name))}</div>` : ""}
    ${!state.ovOwner && ov.owners.length > 1 ? `<div class="section-title">${tr("Pro Person")}</div><div class="group">
      ${ov.owners.map((o) => cell(`data-o="${o.id}"`, `<span class="grow">${esc(o.name)}${o.is_me ? ` <span class="sub">${tr("(ich)")}</span>` : ""}</span>`, o.count, o.total)).join("")}</div>` : ""}
    ${merchantSec}
    <div class="section-title">${tr("Jahre und Monate")}</div>
    ${ov.years.map((y) => `<div class="group year">
      ${cell(`data-y="${y.year}"`, `<span class="grow"><b>${y.year}</b></span>`, y.count, y.total)}
      ${y.months.map((m) => cell(`data-y="${y.year}" data-m="${m.month}"`, `<span class="grow indent-text">${monthName(m.month - 1)}</span>`, m.count, m.total)).join("")}
    </div><p></p>`).join("")}
    <div class="section-title">${tr("Kategorien")}</div><div class="group">
      ${ov.categories.map((c) => cell(`data-c="${c.id ?? "none"}"`, `${dot(c.color)}<span class="grow">${esc(trName(c.name))}</span>`, c.count, c.total)).join("")}</div>
    <div class="section-title">${tr("Dokumentart")}</div><div class="group">
      ${ov.types.map((t) => cell(`data-t="${esc(t.name)}"`, `<span class="grow">${esc(trName(t.name))}</span>`, t.count, t.total)).join("")}</div>
    ${ov.products && ov.products.length ? `<div class="section-title">${tr("Häufigste Produkte")}</div><div class="group">
      ${ov.products.map((p) => `<button class="cell" data-p="${esc(p.name)}"><div class="grow"><div class="ellipsis">${esc(p.name)}</div><div class="sub">${p.last_price ? tr("{0}× gekauft · zuletzt {1}", p.count, fmtAmount(p.last_price, "EUR")) : tr("{0}× gekauft", p.count)}</div></div><span class="value">${fmtAmount(p.total, "EUR")}</span>${icon("chev", "chev")}</button>`).join("")}</div>
      <div class="section-foot">${tr("Aus den Einzelposten der Kassenbons. Tippen zeigt alle Belege mit diesem Produkt.")}</div>` : ""}
    ${ov.tags.length ? `<div class="section-title">${tr("Schlagwörter")}</div><div class="chips wrap">${ov.tags.map((t) => `<button class="chip" data-g="${esc(t.name)}">#${esc(t.name)} <span class="sub">${t.count}</span></button>`).join("")}</div>` : ""}`;
  paintDots($("#ov"));
  $$("[data-y]").forEach((b) => (b.onclick = () => go({ year: b.dataset.y, month: b.dataset.m || "" })));
  $$("[data-c]").forEach((b) => (b.onclick = () => go({ category: b.dataset.c })));
  $$("[data-t]").forEach((b) => (b.onclick = () => go({ doc_type: b.dataset.t })));
  $$("[data-g]").forEach((b) => (b.onclick = () => go({ tag: b.dataset.g })));
  const unc = $("#uncnt");
  if (unc) unc.onclick = () => go({ counted: "no" });
  $$("[data-p]").forEach((b) => (b.onclick = () => { go({}); state.query = b.dataset.p; }));
  $$("#ov [data-o]").forEach((b) => (b.onclick = () => { state.ovOwner = b.dataset.o; viewOverview(); }));
  $$("#ov [data-h]").forEach((b) => (b.onclick = () => { state.ovMerchant = b.dataset.h; scrollTo(0, 0); viewOverview(); }));
  const more = $("#mmore");
  if (more) more.onclick = () => { $$(".more-m").forEach((x) => x.classList.remove("hidden")); more.remove(); };
  const clr = $("#mclear");
  if (clr) clr.onclick = () => { state.ovMerchant = ""; viewOverview(); };
  const ml = $("#mlist");
  if (ml) ml.onclick = () => go({});
}

// Übersicht und Trends teilen sich den Menüpunkt „Auswertung“
const statTabs = (on) => `<div class="segmented stat-tabs">${[["overview", "#/uebersicht", tr("Übersicht")], ["trends", "#/trends", tr("Trends")]]
  .map(([k, href, name]) => `<a href="${href}"${k === on ? ' class="on" aria-current="page"' : ""}>${name}</a>`).join("")}</div>`;

// ---------------------------------------------------------------- Ausgaben-Trends
function deltaHtml(d) {
  if (d == null) return "";
  if (d === "neu") return `<span class="delta">${tr("neu")}</span>`;
  return `<span class="delta ${d > 0 ? "up" : d < 0 ? "down" : ""}">${tr("{0} %", `${d > 0 ? "+" : ""}${d}`)}</span>`;
}

function monthChart(months, year) {
  const narrow = innerWidth < 700, W = narrow ? 360 : 640, H = narrow ? 200 : 220, padL = narrow ? 34 : 44, padB = 24, padT = 10;
  const vals = months.flatMap((m) => [Number(m.total), Number(m.prev_total)]);
  const max = Math.max(1, ...vals.map(Math.abs));
  const nice = (() => { const e = 10 ** Math.floor(Math.log10(max)); return Math.ceil(max / e / (max / e > 5 ? 2 : 1)) * e * (max / e > 5 ? 2 : 1); })();
  const step = nice / 2, hi = Math.max(1, Math.ceil(Math.max(...vals) / step)), lo = Math.floor(Math.min(0, ...vals) / step); // unter null: Gutschriften
  const y = (v) => padT + (H - padT - padB) * (hi - v / step) / (hi - lo);
  const slot = (W - padL) / 12, bw = Math.max(4, slot / 2 - 4);
  const ticks = Array.from({ length: hi - lo + 1 }, (_, i) => (lo + i) * step);
  const bar = (x, v, cls) => { const end = y(v), base = y(0), h = Math.abs(base - end); if (!h) return "";
    const r = Math.min(4, bw / 2, h), ry = v > 0 ? r : -r; // abgerundet nur am Datenende, an der Nulllinie gerade
    return `<path class="${cls}" d="M${x},${base} V${end + ry} Q${x},${end} ${x + r},${end} H${x + bw - r} Q${x + bw},${end} ${x + bw},${end + ry} V${base} Z"/>`; };
  return `<svg class="trend-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="${tr("Ausgaben pro Monat {0} und {1}", year, year - 1)}">
    ${ticks.map((t) => `<line class="grid" x1="${padL}" x2="${W}" y1="${y(t)}" y2="${y(t)}"/><text class="axis" x="${padL - 6}" y="${y(t) + 4}" text-anchor="end">${fmtNum(Math.round(t))}</text>`).join("")}
    ${months.map((m, i) => { const x = padL + i * slot + (slot - 2 * bw - 2) / 2;
      return `${bar(x, Number(m.prev_total), "prev")}${bar(x + bw + 2, Number(m.total), "cur")}
        <text class="axis" x="${padL + i * slot + slot / 2}" y="${H - 6}" text-anchor="middle">${monthName(i).slice(0, 3)}</text>
        <rect class="hit" data-i="${i}" x="${padL + i * slot}" y="0" width="${slot}" height="${H - padB}"/>`; }).join("")}
  </svg>`;
}

async function viewTrends(params) {
  setTabs("overview");
  const q = new URLSearchParams();
  if (params.get("jahr")) q.set("year", params.get("jahr"));
  if (state.ovOwner) q.set("owner", state.ovOwner);
  const t = await api(`/api/docs/trends?${q}`);
  const yrs = [...new Set([...t.years, t.year])].sort((a, b) => b - a);
  render(`<div class="navbar large"><div class="row"><h1>${tr("Auswertung")}</h1>
      <select class="navbtn right plain" id="yr" aria-label="${tr("Jahr")}">${yrs.map((y) => `<option ${y === t.year ? "selected" : ""}>${y}</option>`).join("")}</select></div>${statTabs("trends")}</div><main>
    <div class="group"><div class="cell hero-num"><div class="grow"><div class="sub">${tr("Ausgaben {0}", t.year)}</div><div class="big">${fmtAmount(t.summary.total, "EUR") || fmtAmount("0", "EUR")}</div>
      ${t.until ? `<div class="sub">${tr("{0} bis {1}: {2}", t.year - 1, esc(fmtDay(t.until)), fmtAmount(t.summary.prev_same, "EUR"))} ${deltaHtml(t.summary.change)}</div>` : ""}
      <div class="sub">${t.until ? tr("{0} gesamt", t.year - 1) : t.year - 1}: ${fmtAmount(t.summary.prev_total, "EUR")} ${t.until ? "" : deltaHtml(t.summary.change)}</div></div></div></div>
    <div class="section-title">${tr("Pro Monat")}</div><div class="group"><div class="cell stack chart-wrap">
      <div class="legend"><span><i class="sw cur"></i>${t.year}</span><span><i class="sw prev"></i>${t.year - 1}</span></div>
      ${monthChart(t.months, t.year)}<div class="tip hidden" id="tip"></div></div></div>
    <div class="section-title">${tr("Händler {0}", t.year)}</div><div class="group">${t.merchants.length ? t.merchants.map((m) => `
      <div class="cell"><span class="grow ellipsis">${esc(trName(m.name))}</span><span class="value">${fmtAmount(m.total, "EUR")} ${deltaHtml(m.change)}</span></div>`).join("") : `<div class="cell sub">${tr("Keine Beträge")}</div>`}</div>
    <div class="section-title">${tr("Kategorien {0}", t.year)}</div><div class="group">${t.categories.map((c) => `
      <div class="cell">${dot(c.color)}<span class="grow ellipsis">${esc(trName(c.name))}</span><span class="value">${fmtAmount(c.total, "EUR") || fmtAmount("0", "EUR")} ${deltaHtml(c.change)}</span></div>`).join("")}</div>
    <div class="section-foot">${state.ovOwner ? tr("Nur Dokumente mit Betrag in Euro der gewählten Person, die du sehen darfst.") : tr("Nur Dokumente mit Betrag in Euro, die du sehen darfst.")} ${t.until
      ? tr("Prozent = Veränderung zum Vorjahr im selben Zeitraum (bis {0}).", esc(fmtDay(t.until))) : tr("Prozent = Veränderung zum Vorjahr.")}</div></main>`);
  paintDots();
  $("#yr").onchange = (e) => { location.hash = `#/trends?jahr=${e.target.value}`; };
  const tip = $("#tip"), wrap = $(".chart-wrap");
  $$(".trend-chart .hit").forEach((h) => {
    const show = () => { const m = t.months[+h.dataset.i];
      tip.innerHTML = `<b>${monthName(+h.dataset.i)}</b><br>${t.year}: ${fmtAmount(m.total, "EUR") || fmtAmount("0", "EUR")}<br>${t.year - 1}: ${fmtAmount(m.prev_total, "EUR") || fmtAmount("0", "EUR")}`;
      const r = h.getBoundingClientRect(), wr = wrap.getBoundingClientRect();
      tip.style.left = `${Math.min(wr.width - 150, Math.max(0, r.left - wr.left + r.width / 2 - 70))}px`;
      tip.classList.remove("hidden"); $$(".trend-chart .hit").forEach((x) => x.classList.toggle("on", x === h)); };
    h.addEventListener("mouseenter", show); h.addEventListener("click", show);
  });
  wrap.addEventListener("mouseleave", () => { tip.classList.add("hidden"); $$(".trend-chart .hit").forEach((x) => x.classList.remove("on")); });
}

// ---------------------------------------------------------------- Kategorien verwalten
const PALETTE = ["#34C759", "#FF2D55", "#FF9500", "#A2845E", "#AF52DE", "#5856D6", "#007AFF", "#FF3B30", "#FFCC00", "#30B0C7", "#636366", "#32ADE6", "#8E8E93"];

async function viewCategories() {
  setTabs("settings");
  const cats = await loadCategories(true);
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Kategorien")}</div>
    <button class="navbtn right" id="add" aria-label="${tr("Kategorie hinzufügen")}">${icon("plus")}</button></div></div><main>
    <div class="section-title">${tr("Für die ganze Familie")}</div><div class="group">${cats.map((c) => `
      <button class="cell" data-id="${c.id}">${dot(c.color)}<span class="grow">${esc(trName(c.name))}</span>${icon("chev", "chev")}</button>`).join("")}</div>
    <div class="section-foot">${tr("Bekannte Händler (z. B. BILLA, dm, OMV) werden nach der Texterkennung automatisch eingeordnet.")}</div></main>`);
  paintDots();
  $("#add").onclick = () => categorySheet(null);
  $$("[data-id]").forEach((b) => (b.onclick = () => categorySheet(cats.find((c) => c.id === +b.dataset.id))));
}

// ---------------------------------------------------------------- Arten verwalten
const AUDIT_ICON = { create: ["plus", "bg-green"], update: ["pencil", "bg-blue"], visibility: ["people", "bg-indigo"],
  delete: ["trash", "bg-orange"], restore: ["undo", "bg-green"], purge: ["trash", "bg-red"], user_delete: ["people", "bg-red"] };

function auditText(e) {
  const who = e.system ? "SlipSnap" : esc(e.user || tr("Gelöschter Benutzer"));
  const d = e.detail || {};
  const from = e.owner && (e.system || e.owner !== e.user) ? esc(e.owner) : "";
  let what;
  if (e.doc && e.doc.title) what = from ? tr("„{0}“ von {1}", esc(e.doc.title), from) : tr("„{0}“", esc(e.doc.title));
  else if (!e.doc && e.visibility === "private") what = from ? tr("ein privates Dokument von {0}", from) : tr("ein privates Dokument");
  else what = from ? tr("ein Dokument von {0}", from) : tr("ein Dokument");
  switch (e.action) {
    case "create": return d.source === "mail" ? tr("{0} hat {1} erfasst (E-Mail-Import)", who, what)
      : d.source === "share" ? tr("{0} hat {1} erfasst (geteilt)", who, what) : tr("{0} hat {1} erfasst", who, what);
    case "update": return d.fields ? tr("{0} hat {1} geändert: {2}", who, what, esc(d.fields.map((f) => trMsg(f)).join(", "))) : tr("{0} hat {1} geändert", who, what);
    case "visibility": return d.to === "shared" ? tr("{0} hat {1} auf „Für alle“ gestellt", who, what) : tr("{0} hat {1} auf „Nur für mich“ gestellt", who, what);
    case "delete": return tr("{0} hat {1} in den Papierkorb gelegt", who, what);
    case "restore": return tr("{0} hat {1} wiederhergestellt", who, what);
    case "purge": return d.auto ? tr("{0} wurde nach 30 Tagen im Papierkorb endgültig gelöscht", `${what[0].toUpperCase()}${what.slice(1)}`) : tr("{0} hat {1} endgültig gelöscht", who, what);
    case "user_delete": return d.private_docs ? tr("{1} hat den Benutzer {2} gelöscht ({0} private Dokumente entfernt)", d.private_docs, who, esc(d.user || "?"))
      : tr("{0} hat den Benutzer {1} gelöscht", who, esc(d.user || "?"));
    default: return `${who}: ${esc(e.action)}`;
  }
}

async function viewAudit() {
  setTabs("settings");
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Protokoll")}</div></div></div>
    <main><div id="log"><div class="empty"><span class="spinner"></span></div></div>
    <div class="section-foot">${tr("Wer hat wann welches Dokument erfasst, geändert oder gelöscht. Inhalte privater Dokumente werden nicht protokolliert. Einträge werden nach einem Jahr gelöscht.")}</div></main>`);
  const all = [];
  const draw = (more) => {
    const days = new Map();
    for (const e of all) { const k = fmtDate(e.at.slice(0, 10)); if (!days.has(k)) days.set(k, []); days.get(k).push(e); }
    $("#log").innerHTML = all.length ? [...days].map(([k, items]) => `<div class="section-title">${esc(k)}</div><div class="group">${items.map((e) => {
      const [ic, bg] = AUDIT_ICON[e.action] || ["doc", "bg-gray"];
      const tag = e.doc && !e.doc.deleted ? "a" : "div";
      return `<${tag} class="cell indent audit"${tag === "a" ? ` href="#/dokument/${e.doc.id}"` : ""}><span class="badge-ico ${bg}">${icon(ic)}</span>
        <span class="grow">${auditText(e)}</span><span class="sub nowrap">${fmtTime(e.at)}</span></${tag}>`;
    }).join("")}</div>`).join("") + (more ? `<div class="group"><button class="cell action" id="more">${tr("Ältere laden")}</button></div>` : "")
      : `<div class="empty">${icon("list")}<div>${tr("Noch keine Einträge.")}</div></div>`;
    const m = $("#more");
    if (m) m.onclick = () => busy(m, load);
  };
  const load = async () => {
    const r = await api(`/api/audit${all.length ? `?before=${all[all.length - 1].id}` : ""}`);
    all.push(...r.entries); draw(r.more);
  };
  await load();
}

async function viewTrash() {
  setTabs("settings");
  const { docs, keep_days } = await api("/api/docs/trash");
  const daysLeft = (d) => Math.max(0, Math.ceil((new Date(d.purge_at) - Date.now()) / 86400000));
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Papierkorb")}</div></div></div><main>
    ${docs.length ? `<div class="section-title"></div><div class="group">${docs.map((d) => `
      <button class="cell doc-cell indent" data-id="${d.id}">${thumbHtml(d)}
        <div class="grow"><div class="row-between"><span class="title ellipsis">${esc(docTitle(d))}</span><span class="amount${d.meta.uncounted ? " uncounted" : ""}">${fmtAmount(d.meta.amount, d.meta.currency)}</span></div>
        <div class="meta">${d.visibility === "private" ? icon("lock") : icon("people")}<span class="ellipsis">${daysLeft(d) === 1 ? tr("noch 1 Tag") : tr("noch {0} Tage", daysLeft(d))}${d.deleted_by ? ` · ${tr("gelöscht von {0}", esc(d.deleted_by))}` : ""}</span></div></div></button>`).join("")}</div>`
      : `<div class="empty">${icon("trash")}<div>${tr("Der Papierkorb ist leer.")}</div></div>`}
    <div class="section-foot">${tr("Gelöschte Dokumente werden nach {0} Tagen endgültig entfernt.", keep_days)} ${state.user.is_admin
      ? tr("Du siehst deine eigenen und als Admin alle Dokumente „für alle“.") : tr("Du siehst deine eigenen.")}</div></main>`);
  $$("[data-id]").forEach((b) => (b.onclick = () => {
    const d = docs.find((x) => x.id === b.dataset.id);
    openSheet(`<main><p></p><div class="group"><div class="cell sub">${esc(docTitle(d))}</div>
        <button class="cell action" id="rs">${tr("Wiederherstellen")}</button><button class="cell destructive" id="pg">${tr("Endgültig löschen")}</button></div>
        <p></p><div class="group"><button class="cell action" data-close>${tr("Abbrechen")}</button></div></main>`, (el, close) => {
      $("#rs", el).onclick = (e) => busy(e.currentTarget, async () => {
        await api(`/api/docs/${d.id}/restore`, { method: "POST" }); state.docs = null; close(); toast(tr("Wiederhergestellt")); viewTrash();
      });
      const pg = $("#pg", el);
      pg.onclick = () => {
        if (pg.dataset.confirm !== "1") { pg.dataset.confirm = "1"; pg.textContent = tr("Wirklich endgültig löschen?"); return; }
        busy(pg, async () => { await api(`/api/docs/${d.id}/purge`, { method: "DELETE" }); close(); toast(tr("Endgültig gelöscht")); viewTrash(); });
      };
    });
  }));
}

async function viewDocTypes() {
  setTabs("settings");
  const { types } = await api("/api/doctypes");
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Arten")}</div>
    <button class="navbtn right" id="add" aria-label="${tr("Art hinzufügen")}">${icon("plus")}</button></div></div><main>
    <div class="section-title">${tr("Für die ganze Familie")}</div><div class="group">${types.map((t) => `
      <button class="cell" data-id="${t.id}"><span class="grow">${esc(trName(t.name))}</span>${icon("chev", "chev")}</button>`).join("")}</div>
    <div class="section-foot">${tr("Die Art wird nach der Texterkennung automatisch vorgeschlagen. Umbenennen wirkt auf alle Dokumente dieser Art.")}</div></main>`);
  $("#add").onclick = () => docTypeSheet(null);
  $$("[data-id]").forEach((b) => (b.onclick = () => docTypeSheet(types.find((t) => t.id === +b.dataset.id))));
}

function docTypeSheet(t) {
  openSheet(`${sheetNav(t ? tr("Art") : tr("Neue Art"), tr("Abbrechen"), `<button class="navbtn right" id="ok">${tr("Sichern")}</button>`)}<main>
    <div class="section-title"></div><div class="group"><div class="cell"><input id="tn" class="left" placeholder="${tr("Name")}" maxlength="40" value="${esc(t ? trName(t.name) : "")}"></div></div>
    ${t && !t.fixed ? `<div class="section-title"></div><div class="group"><button class="cell destructive" id="del">${tr("Art löschen")}</button></div><div class="section-foot">${tr("Dokumente dieser Art gelten danach als „Sonstiges“.")}</div>` : ""}
    </main>`, (el, close) => {
    $("#ok", el).onclick = (e) => busy(e.currentTarget, async () => {
      const body = { name: nameIn($("#tn", el).value.trim(), t?.name) };
      if (t) await api(`/api/doctypes/${t.id}`, { method: "PATCH", json: body });
      else await api("/api/doctypes", { method: "POST", json: body });
      state.types = null; state.docs = null; close(); viewDocTypes();
    });
    const del = $("#del", el);
    if (del) del.onclick = async () => {
      if (del.dataset.confirm !== "1") { del.dataset.confirm = "1"; del.textContent = tr("Wirklich löschen?"); return; }
      try { await api(`/api/doctypes/${t.id}`, { method: "DELETE" }); state.types = null; state.docs = null; close(); viewDocTypes(); } catch (e) { toast(e.message); }
    };
  });
}

function categorySheet(cat) {
  let color = cat ? cat.color : PALETTE[0];
  openSheet(`${sheetNav(cat ? tr("Kategorie") : tr("Neue Kategorie"), tr("Abbrechen"), `<button class="navbtn right" id="ok">${tr("Sichern")}</button>`)}<main>
    <div class="section-title"></div><div class="group"><div class="cell"><input id="cn" class="left" placeholder="${tr("Name")}" value="${esc(cat ? trName(cat.name) : "")}"></div></div>
    <div class="section-title">${tr("Farbe")}</div><div class="group"><div class="cell palette">${PALETTE.map((c) => `<button class="swatch" data-c="${c}" aria-label="${c}"></button>`).join("")}</div></div>
    ${cat ? `<div class="section-title"></div><div class="group"><button class="cell destructive" id="del">${tr("Kategorie löschen")}</button></div><div class="section-foot">${tr("Dokumente dieser Kategorie gelten danach als „ohne Kategorie“.")}</div>` : ""}
    </main>`, (el, close) => {
    const paint = () => $$(".swatch", el).forEach((s) => { s.style.background = s.dataset.c; s.classList.toggle("on", s.dataset.c.toUpperCase() === color.toUpperCase()); });
    paint();
    $$(".swatch", el).forEach((s) => (s.onclick = () => { color = s.dataset.c; paint(); }));
    $("#ok", el).onclick = (e) => busy(e.currentTarget, async () => {
      const body = { name: nameIn($("#cn", el).value.trim(), cat?.name), color };
      if (cat) await api(`/api/categories/${cat.id}`, { method: "PATCH", json: body });
      else await api("/api/categories", { method: "POST", json: body });
      close(); viewCategories();
    });
    const del = $("#del", el);
    if (del) del.onclick = async () => {
      if (del.dataset.confirm !== "1") { del.dataset.confirm = "1"; del.textContent = tr("Wirklich löschen?"); return; }
      try { await api(`/api/categories/${cat.id}`, { method: "DELETE" }); close(); viewCategories(); } catch (e) { toast(e.message); }
    };
  });
}

// ---------------------------------------------------------------- Dokumentansicht
const blobUrls = [];
function revokeBlobs() { while (blobUrls.length) URL.revokeObjectURL(blobUrls.pop()); }

// Felder der Dokumentansicht: Element, Wert aus dem Dokument, Wert für die API (falls anders als im Feld).
// „Sichern“ schickt nur, was hier jemand geändert hat: sonst würde es die Vorschläge der Texterkennung abschalten
// und überschreiben, was jemand anderer inzwischen eingetragen hat.
const DOC_FIELDS = {
  title: ["#t", (d) => d.meta.title],
  merchant: ["#mer", (d) => d.meta.merchant ?? d.meta.title],
  doc_date: ["#dt", (d) => d.meta.doc_date, (v) => v || null],
  amount: ["#am", (d) => amountIn(d.meta.plain_amount ?? d.meta.amount), (v) => amountOut(v.trim()) || null],
  currency: ["#cu", (d) => d.meta.currency || "EUR"],
  uncounted: ["#cnt", (d) => !d.meta.uncounted, (v) => !v],
  doc_type: ["#ty", (d) => d.meta.doc_type],
  category_id: ["#ca", (d) => d.meta.category_id, (v) => (v ? Number(v) : null)],
  origin: ["#or", (d) => d.origin],
  visibility: ["#vis", (d) => d.visibility],
  tags: ["#tg", (d) => (d.meta.tags || []).join(", "), (v) => v.split(",").map((t) => t.trim()).filter(Boolean)],
  notes: ["#n", (d) => d.meta.notes],
};
// plain: Betrag ohne das Minus, das ein Pfandbon immer bekommt (siehe showAmount)
const readField = (el) => (el.type === "checkbox" ? el.checked : el.matches(".segmented") ? $(".on", el).dataset.v : el.plain ?? el.value);
function setField(el, v) {
  if (el.type === "checkbox") el.checked = v;
  else if (el.matches(".segmented")) $$("button", el).forEach((b) => b.classList.toggle("on", b.dataset.v === v));
  else { el.value = v ?? ""; if ("plain" in el) el.plain = el.value; }
}
// Eintrag ergänzen, den es beim Öffnen des Dokuments noch nicht gab
function needOption(sel, value, label) {
  if (value && ![...sel.options].some((o) => o.value === String(value))) sel.add(new Option(label, value));
}

// Inhalt tauschen, ohne dass am Bildschirm verrutscht, was gerade getippt oder gelesen wird (Safari gleicht das nicht aus)
function steady(change) {
  const act = document.activeElement, y = act.getBoundingClientRect().top;
  const at = scrollY > 0 && document.elementFromPoint(innerWidth / 2, innerHeight / 2);
  const ref = act.matches(".doc-side :is(input, textarea, select)") && y > 0 && y < innerHeight ? act : at && at.closest(".doc-side .cell, .doc-side");
  const before = ref && ref.getBoundingClientRect().top;
  change();
  if (ref && ref.getClientRects().length) scrollBy(0, ref.getBoundingClientRect().top - before);
}

// Seite erst fertig laden und dann einsetzen: So steht ihre Höhe schon fest
async function pageImage(blob, no) {
  const img = new Image();
  img.alt = tr("Seite {0}", no); img.src = URL.createObjectURL(blob);
  blobUrls.push(img.src);
  await img.decode().catch(() => {});
  return img;
}

const docsUp = () => (state.fromStart ? "#/" : "#/dokumente");

async function viewDoc(id) {
  clearTimeout(viewDoc._t);
  setTabs("docs");
  revokeBlobs();
  const url = `/api/docs/${encodeURIComponent(id)}`; // id kommt aus der Adresszeile
  let d;
  try { d = await api(url); } catch (e) { if (e.status !== 404) throw e; toast(e.message); location.hash = docsUp(); return; }
  const types = await loadTypes();
  // neu laden, wenn jemand anderer inzwischen eine Kategorie angelegt hat
  await loadCategories(!!d.category && !(state.categories || []).some((c) => c.id === d.category.id));
  if (location.hash !== `#/dokument/${id}`) return; // inzwischen weiternavigiert
  const sugg = suggestionChips(d), photo = d.pages.some((p) => p.mime !== "application/pdf");
  render(`<div class="navbar doc-nav"><div class="row"><a class="navbtn" href="${docsUp()}">${icon("back")} ${state.fromStart ? tr("Start") : tr("Dokumente")}</a>
      <div class="title-inline ellipsis">${esc(docTitle(d))}</div><button class="navbtn right" id="save">${tr("Sichern")}</button></div></div>
    <main class="doc-main"><div class="doc-split"><div class="doc-preview">${pagesHtml(d)}</div>
    <div class="doc-side">${d.duplicates && d.duplicates.length ? `<div class="section-title">${tr("Gleiche Datei gespeichert")}</div><div class="group">${d.duplicates.map((x) => `
      <a class="cell indent" href="#/dokument/${esc(x.id)}"><span class="badge-ico bg-orange">${icon("doc")}</span><div class="grow"><div class="ellipsis">${esc(docTitle({ meta: x }))}</div><div class="sub">${esc(fmtDate(x.date))}</div></div>${icon("chev", "chev")}</a>`).join("")}</div>
      <div class="section-foot">${tr("Die Datei ist byte-gleich zweimal gespeichert (gleicher Hash). Lösche eines der beiden. Neue Kopien legt SlipSnap nicht mehr an.")}</div>` : ""}
    <div class="doc-actions${photo ? " six" : ""}">
      <a href="${esc(pdfUrl(id, "download=true"))}" data-file>${icon("share")}<span>${tr("Teilen")}</span></a>
      <a href="${esc(pdfUrl(id))}" data-file="print">${icon("printer")}<span>${tr("Drucken")}</span></a>
      <a href="${esc(pdfUrl(id, "download=true"))}" data-file="save">${icon("download")}<span>${tr("Als PDF")}</span></a>
      <button id="reocr"></button>
      ${photo ? `<button id="crop">${icon("crop")}<span>${tr("Zuschneiden")}</span></button>` : ""}
      ${d.is_owner || state.user.is_admin ? `<button id="del" class="danger">${icon("trash")}<span>${tr("Löschen")}</span></button>` : ""}
    </div>
    <div class="doc-state warn" id="ocrState" role="status"></div>
    <div class="group">
      <div class="cell"><label for="t">${tr("Titel")}</label><input id="t" value="${esc(d.meta.title)}" placeholder="${esc(trName(d.meta.doc_type))}"></div>${sugg.title || ""}
      <div class="cell"><label for="mer">${tr("Händler")}</label><input id="mer" value="${esc(d.meta.merchant ?? d.meta.title ?? "")}" placeholder="${tr("z. B. BILLA")}"></div>${sugg.merchant || ""}
      <div class="cell"><label for="dt">${tr("Datum")}</label><input id="dt" type="date" value="${esc(d.meta.doc_date || "")}"></div>${sugg.doc_date || ""}
      <div class="cell"><label for="am">${tr("Betrag")}</label><input id="am" inputmode="decimal" placeholder="${amountIn("0.00")}" value="${esc(amountIn(d.meta.amount) || "")}"><button type="button" class="sign" id="neg" aria-label="${tr("Vorzeichen wechseln (Gutschrift)")}">±</button><select id="cu" class="cur" aria-label="${tr("Währung")}">${currencyOptions(d.meta)}</select></div>${sugg.amount || ""}
      <div class="cell"><span class="grow">${tr("In Summen und Statistiken mitzählen")}</span><label class="switch"><input type="checkbox" id="cnt" ${d.meta.uncounted ? "" : "checked"}><span></span></label></div>
      <div class="cell"><label for="ty">${tr("Art")}</label><select id="ty">${typeOptions(types, d.meta.doc_type)}</select></div>${sugg.doc_type || ""}
      <div class="cell"><label for="ca">${tr("Kategorie")}</label><select id="ca">${categoryOptions(d.meta.category_id)}</select></div>
      <div class="cell"><label for="or">${tr("Herkunft")}</label><select id="or">${originOptions(d.origin)}</select></div>
      <div class="cell">${d.is_owner ? `<div class="segmented grow" id="vis"><button data-v="private">${icon("lock")} ${tr("Nur für mich")}</button><button data-v="shared">${icon("people")} ${tr("Für alle")}</button></div>`
        : `<span class="grow">${tr("Sichtbar für alle")}</span><span class="value">${tr("von {0}", esc(d.owner.name))}</span>`}</div>
    </div>
    <div class="group">
      <div class="cell"><label for="tg">${tr("Schlagwörter")}</label><input id="tg" placeholder="${tr("z. B. Steuer 2026")}" value="${esc((d.meta.tags || []).join(", "))}"></div>
      <div class="cell stack"><textarea id="n" class="compact" placeholder="${tr("Notizen")}">${esc(d.meta.notes)}</textarea></div>
    </div>
    <div id="found">${foundHtml(d)}</div>
    <div class="footer-note">${ORIGINS[d.origin] ? tr("Erfasst am {0} {1}", esc(fmtDate(d.created_at)), ORIGINS[d.origin].label()) : tr("Erfasst am {0}", esc(fmtDate(d.created_at)))}${d.meta.original_names && d.meta.original_names[0] ? ` · ${esc(d.meta.original_names.join(", "))}` : ""}</div></div></div></main>`);
  $$("#vis button").forEach((b) => {
    b.classList.toggle("on", b.dataset.v === d.visibility);
    b.onclick = () => setField($("#vis"), b.dataset.v);
  });
  // Die Zifferntastatur des iPhones hat kein Minus
  $("#neg").onclick = () => {
    const a = $("#am"), v = a.value.trim();
    a.value = /^[-−]/.test(v) ? v.slice(1).trim() : `-${v}`;
    a.dispatchEvent(new Event("input", { bubbles: true }));
    if (!v) a.focus();
  };
  // Pfandbon: Geld zurück, der Betrag zählt immer als Minus. Dafür sorgt der Server, hier ist es schon vor dem Sichern zu
  // sehen. Gesichert wird der Betrag ohne dieses Minus, damit er mit einer anderen Art wieder stimmt.
  const am = $("#am");
  const isDeposit = () => ($("#ty").value === d.meta.doc_type ? "plain_amount" in d.meta : state.deposits.includes($("#ty").value));
  const bare = (v) => v.replace(/^\s*[-−]\s*/, "");
  const showAmount = (force) => { // force: Der Wert kommt nicht vom Tippen, dann auch im aktiven Feld zeigen
    $("#neg").disabled = isDeposit();
    if (force === true || document.activeElement !== am) am.value = isDeposit() && /[1-9]/.test(am.plain) ? `-${bare(am.plain)}` : am.plain;
  };
  setField(Object.assign(am, { plain: "" }), DOC_FIELDS.amount[1](d));
  am.addEventListener("input", () => { am.plain = isDeposit() ? bare(am.value) : am.value; });
  am.addEventListener("blur", showAmount);
  $("#ty").addEventListener("change", showAmount);
  const view = $(".doc-main");
  const fields = Object.entries(DOC_FIELDS).map(([k, [sel, from, to]]) => ({ k, el: $(sel), from, to: to || ((v) => v) })).filter((f) => f.el);
  const saved = Object.fromEntries(fields.map((f) => [f.k, readField(f.el)])); // Stand am Server, wie ihn das Feld zeigt
  const mine = () => Object.fromEntries(fields.map((f) => [f.k, readField(f.el)]).filter(([k, v]) => v !== saved[k]));
  viewDoc.mine = () => (view.isConnected ? { ...mine(), ...(mine().amount && { beside: readField($("#cu")) }) } : {});
  // Selbst eingetippter Betrag, der nicht der aufgedruckte ist (etwa in Euro umgerechnet)? Zahl wie am Server lesen: „1.234,56“
  const converted = () => {
    const a = mine().amount, n = a && amountOut(a).replace(/[\s€]|\.(?=\d{3}(\D|$))/g, "").replace("−", "-").replace(",", ".");
    return !!a && Math.abs(n) !== Math.abs(d.meta.amount);
  };
  if (state.draft && state.draft.id === id) {
    // Sitzung war beim Bearbeiten abgelaufen
    for (const f of fields) if (f.k in state.draft.mine) setField(f.el, state.draft.mine[f.k]);
    if (state.draft.mine.beside && converted()) setField($("#cu"), state.draft.mine.beside); // Währung neben dem eigenen Betrag
    toast(tr("Nicht gesicherte Eingaben sind wieder da"));
  }
  state.draft = null;
  showAmount();
  $("#save").onclick = (e) => busy(e.currentTarget, async () => {
    document.activeElement.blur(); // Safari lässt das Feld aktiv: erst nachfüllen, was update() dafür aufgeschoben hat
    if (d.ocr_status === "pending" && mine().amount) {
      // Vielleicht ist die Erkennung eben fertig geworden: neuen Stand holen, sonst käme deren Währung zum eigenen Betrag
      const r = await request(url), n = r.ok && await r.json().catch(() => null);
      if (n && n.ocr_status !== "pending" && view.isConnected) update(n);
    }
    const now = mine(), body = {};
    for (const f of fields) if (f.k in now) body[f.k] = f.to(now[f.k]);
    if (Object.keys(body).length) await api(url, { method: "PATCH", json: body, wait: 60000 });
    hud(tr("Gesichert"));
    // zurück zur Liste, der gesicherte Beleg wird dort kurz hervorgehoben (außer man ist schon woanders)
    if (location.hash === `#/dokument/${id}`) { if (!state.fromStart) state.flash = id; location.hash = docsUp(); } else if ($("#list")) loadDocs();
  });
  // Stand der Texterkennung zeigt der Knopf selbst, darunter steht nur ein Fehler
  const ocrState = () => {
    const on = d.ocr_status === "pending", b = $("#reocr");
    if (!b.disabled) b.innerHTML = on ? `<span class="spinner"></span><span>${tr("Läuft…")}</span>` : `${icon("search")}<span>${tr("Text neu")}</span>`;
    b.classList.toggle("working", on);
    if (on) b.setAttribute("aria-label", tr("Text wird erkannt…")); else b.removeAttribute("aria-label");
    if ($("#crop")) $("#crop").classList.toggle("off", on);
    $("#ocrState").textContent = d.ocr_status === "failed" ? tr("Texterkennung fehlgeschlagen") : "";
  };
  ocrState();
  let reading = false; // hier angestoßen: am Ende kurz melden
  $("#reocr").onclick = async (e) => {
    await busy(e.currentTarget, async () => { await api(`${url}/ocr`, { method: "POST" }); reading = true; await refresh(true); });
    if (view.isConnected) ocrState();
  };
  // „Zuschneiden“ (nur bei Fotos). Danach holt derselbe Knopf das alte Foto zurück, solange die Ansicht offen ist
  const crop = $("#crop");
  let cropped = [];
  if (crop) crop.onclick = async () => {
    const undo = cropped;
    await busy(crop, async () => {
      cropped = [];
      const post = (no, what) => api(`${url}/pages/${no}/${what}`, { method: "POST", wait: 60000 });
      try {
        for (const no of undo) await post(no, "uncrop");
        if (!undo.length) for (const p of d.pages) if (p.mime !== "application/pdf" && (await post(p.page_no, "crop")).changed) cropped.push(p.page_no);
      } finally { await refresh(true).catch(() => {}); }
      if (!view.isConnected) return;
      if (undo.length) hud(tr("Altes Foto ist zurück"));
      else if (cropped.length) hud(tr("Zugeschnitten"));
      else toast(tr("Nichts geändert: schon zugeschnitten oder Papierrand nicht klar erkennbar"));
    });
    crop.innerHTML = cropped.length ? `${icon("undo")}<span>${tr("Rückgängig")}</span>` : `${icon("crop")}<span>${tr("Zuschneiden")}</span>`;
  };
  const wireSuggestions = () => $$("[data-apply]").forEach((b) => (b.onclick = () => {
    const [field, value] = [b.dataset.apply, b.dataset.value];
    if (field === "title") $("#t").value = value;
    if (field === "merchant") $("#mer").value = value;
    if (field === "doc_date") $("#dt").value = value;
    if (field === "amount") { setField(am, amountIn(value)); $("#cu").value = d.meta.extracted.currency || "EUR"; }
    if (field === "doc_type") $("#ty").value = value;
    showAmount(field === "amount");
    b.closest(".sugg-row").remove();
    haptic();
    toast(tr("Übernommen – zum Speichern auf „Sichern“ tippen"));
  }));
  wireSuggestions();
  // QR-Code der Registrierkasse nachträglich fotografieren (lange Bons passen oft nicht auf ein Foto)
  const wireQr = () => {
    const qrIn = $("#qrIn");
    if (!qrIn) return;
    let qrBtn = null;
    $$("[data-rksv]").forEach((b) => (b.onclick = () => { qrBtn = b; qrIn.click(); }));
    qrIn.onchange = () => {
      const f = qrIn.files[0];
      qrIn.value = "";
      if (!f || !qrBtn) return;
      busy(qrBtn, async () => {
        const fd = new FormData();
        fd.append("file", f, f.name || "qr.jpg");
        await api(`${url}/rksv`, { method: "POST", form: fd });
        hud(tr("Code übernommen")); // hud() löst selbst haptic() aus
        await refresh(true);
      });
    };
  };
  wireQr();
  // Neuer Stand vom Server (Text erkannt, Bild zugeschnitten): an Ort und Stelle einsetzen. Eingaben, Tastatur und
  // Position bleiben, nur unberührte Felder werden nachgefüllt.
  const images = (x) => x.pages.map((p) => `${x.updated_at || ""}-${p.size}`); // Bild-Adressen: neu nach Drehen und Zuschneiden
  const newImages = (n) => String(images(n)) !== String(images(d));
  const update = (n) => {
    const newPages = newImages(n), old = d;
    d = n;
    steady(() => {
      $(".doc-nav .title-inline").textContent = docTitle(d);
      $("#t").placeholder = trName(d.meta.doc_type);
      ocrState();
      needOption($("#ty"), d.meta.doc_type, trName(d.meta.doc_type));
      for (const c of [d.meta.currency, (d.meta.extracted || {}).currency]) needOption($("#cu"), c, c);
      if (d.category) needOption($("#ca"), d.category.id, trName(d.category.name));
      for (const f of fields) {
        const v = f.from(d), was = saved[f.k];
        const fill = () => {
          // Neben einem umgerechneten Betrag bleibt die Währung stehen und wird mitgesichert, sonst gilt die erkannte
          if (f.k === "currency" && converted()) {
            saved.currency = v;
            // Betrag danach doch noch geändert: neu entscheiden
            $("#am").addEventListener("blur", () => { if (!converted() && readField(f.el) === was) saved.currency = was; fill(); }, { once: true });
          } else if (readField(f.el) === saved[f.k]) {
            setField(f.el, v);
            saved[f.k] = readField(f.el);
            return showAmount(f.k === "amount");
          } else if (f.k !== "currency" && String(v) !== String(f.from(old))) saved[f.k] = null; // selbst gewählt: immer mitsichern
          showAmount();
        };
        // gerade angetippt: nichts unter dem Finger ändern, erst beim Verlassen des Feldes (Währung: auch des Betrags)
        const act = [f.el, f.k === "currency" && $("#am")].find((el) => el === document.activeElement);
        if (act && act.type !== "checkbox") act.addEventListener("blur", fill, { once: true }); else fill();
      }
      $$(".sugg-row").forEach((r) => r.remove());
      for (const [k, html] of Object.entries(suggestionChips(d))) $(DOC_FIELDS[k][0]).closest(".cell").insertAdjacentHTML("afterend", html);
      $("#found").innerHTML = foundHtml(d);
    });
    wireSuggestions(); wireQr();
    if (newPages) loadPages(true);
    if (reading && d.ocr_status !== "pending") {
      reading = false;
      if (d.ocr_status !== "failed") hud(tr("Text erkannt"));
    }
  };
  const refresh = async (always = false) => {
    const n = await api(url);
    if (!view.isConnected) return;
    if (always || n.ocr_status !== d.ocr_status || newImages(n)) update(n);
    if (n.ocr_status === "pending") poll();
  };
  const poll = () => {
    clearTimeout(viewDoc._t);
    viewDoc._t = setTimeout(() => refresh().catch((e) => { if (!e.status && view.isConnected) poll(); }), 3000);
  };
  if (d.ocr_status === "pending") poll();
  const del = $("#del");
  if (del) del.onclick = () => openSheet(`<main><p></p><div class="group"><div class="cell sub">${tr("Das Dokument kommt in den Papierkorb und kann 30 Tage lang wiederhergestellt werden.")}</div>
      <button class="cell destructive" id="really">${tr("Löschen")}</button></div><p></p><div class="group"><button class="cell action" data-close>${tr("Abbrechen")}</button></div></main>`,
    (el, close) => { $("#really", el).onclick = async () => { try { await api(url, { method: "DELETE" }); close(); state.docs = state.docs && state.docs.filter((x) => x.id !== id); toast(tr("In den Papierkorb verschoben")); if (location.hash === `#/dokument/${id}`) location.hash = docsUp(); else if ($("#list")) loadDocs(true); } catch (err) { toast(err.message); } }; });
  // Seiten laden (bei mehreren Dateien je Karte: Kopfzeile oben, Inhalt darunter)
  const pages = $$("#pages .page-body");
  const heads = $$("#pages .page-head .cnt");
  const loadPages = (again = false) => d.pages.forEach(async (p, i) => {
    const v = images(d)[i];
    try {
      if (p.mime === "application/pdf") {
        if (again) return; // nur Fotos werden nach dem Speichern noch gedreht und zugeschnitten
        // PDFs als Bilder anzeigen – iOS Safari stellt PDFs in iframes nicht zuverlässig dar
        const load = async (n) => {
          const r = await request(`/api/docs/${encodeURIComponent(id)}/pages/${p.page_no}/render?p=${n}`, { credentials: "same-origin" }, 60000);
          if (!r.ok) throw new Error();
          return [await pageImage(await r.blob(), n), Number(r.headers.get("X-Page-Count") || 1)];
        };
        const [first, count] = await load(1);
        pages[i].classList.add("pdf");
        steady(() => pages[i].replaceChildren(first));
        for (let n = 2; n <= Math.min(count, 30); n++) {
          if (!pages[i].isConnected) return;
          const [img] = await load(n);
          steady(() => pages[i].append(img));
        }
        if (heads[i]) heads[i].textContent = count === 1 ? tr("1 Seite") : tr("{0} Seiten", count);
        const open = `<a class="linkbtn" href="/api/docs/${esc(id)}/pages/${p.page_no}" data-file="print">${count > 30 ? tr("PDF öffnen ({0} Seiten)", count) : tr("PDF öffnen")}</a>`;
        // mehrere Dateien: „Öffnen“ steht in der Kopfzeile; unten nur, wenn nicht alle Seiten gezeigt werden
        if (!heads[i] || count > 30) pages[i].insertAdjacentHTML("beforeend", open);
        return;
      }
      // v: nach dem Drehen („Text neu“) nicht das zwischengespeicherte alte Bild zeigen
      const res = await request(`/api/docs/${encodeURIComponent(id)}/pages/${p.page_no}?v=${encodeURIComponent(v)}`, { credentials: "same-origin" }, 60000);
      if (!res.ok) throw new Error();
      const img = await pageImage(await res.blob(), p.page_no);
      if (view.isConnected && v === images(d)[i]) steady(() => pages[i].replaceChildren(img));
    } catch { if (!again || !$("img", pages[i])) pages[i].textContent = tr("Seite konnte nicht geladen werden"); }
  });
  loadPages();
}

// Was die Erkennung gefunden hat (wird nach der Texterkennung an Ort und Stelle erneuert)
function foundHtml(d) {
  const pending = d.ocr_status === "pending"; // das zeigt schon der Knopf „Text neu“
  return `${itemsHtml(d.meta)}
    ${rksvHtml(d.meta.rksv, pending)}
    ${pending && !d.meta.ai ? "" : `<div class="group">
      ${pending ? ""
        : d.ocr_status === "failed" ? `<div class="cell sub warn">${tr("Texterkennung fehlgeschlagen")}</div>`
        : d.text && d.text.trim() ? `<details class="cell stack"><summary>${tr("Erkannter Text")} <span class="sub">· ${tr("{0} Zeilen", esc(d.text.trim().split("\n").length))}</span></summary><pre class="ocr">${esc(d.text.trim())}</pre></details>`
        : `<div class="cell sub">${tr("Kein Text gefunden")}</div>`}
      ${d.meta.ai ? `<div class="cell sub">${tr("KI: {0} · {1}", esc(trMsg(d.meta.ai.provider)), esc(d.meta.ai.model))}</div>` : ""}</div>`}`;
}

// Vorschau: eine Karte je Datei. Bei mehreren Dateien (z. B. Mail-Anhänge) trägt jede Karte
// eine Kopfzeile (Nummer, Dateiname, Seitenzahl, „PDF öffnen“), die Karten behalten ihre eigene
// Höhe und lange PDFs scrollen innerhalb der Karte – so verschiebt eine mehrseitige Datei nicht
// die Darstellung der einseitigen daneben.
function pagesHtml(d) {
  const n = d.pages.length;
  if (n <= 1) return `<div class="pages" id="pages">${d.pages.map(() => '<div class="page"><div class="page-body"><span class="spinner"></span></div></div>').join("")}</div>`;
  const names = d.meta.original_names || [];
  const anyPdf = d.pages.some((p) => p.mime === "application/pdf");
  const cards = d.pages.map((p, i) => {
    const pdf = p.mime === "application/pdf";
    const name = names[i] || (anyPdf ? tr("Datei {0}", i + 1) : tr("Seite {0}", i + 1));
    return `<div class="page"><div class="page-head"><span class="no">${i + 1}/${n}</span>
      <span class="name ellipsis">${esc(name)}</span><span class="cnt"></span>
      ${pdf ? `<a href="/api/docs/${esc(d.id)}/pages/${p.page_no}" data-file="print">${tr("Öffnen")}</a>` : ""}</div>
      <div class="page-body"><span class="spinner"></span></div></div>`;
  }).join("");
  return `<div class="pages multi" id="pages">${cards}</div>
    <div class="section-foot">${anyPdf ? tr("{0} Dateien – seitlich wischen", n) : tr("{0} Seiten – seitlich wischen", n)}</div>`;
}

// „Erkannt“-Vorschläge als Chip direkt unter dem jeweiligen Feld
function suggestionChips(d) {
  const ex = d.meta.extracted;
  const out = {};
  if (!ex) return out;
  [
    ["merchant", ex.merchant, d.meta.merchant ?? d.meta.title, ex.merchant],
    ["doc_date", ex.date, d.meta.doc_date, fmtDate(ex.date)],
    ["amount", ex.amount, d.meta.amount, fmtAmount(ex.amount, ex.currency), ex.plain_amount],
    ["doc_type", ex.doc_type, d.meta.doc_type, trName(ex.doc_type)],
  ].filter(([f, v, cur]) => v && (v !== cur || (f === "amount" && (ex.currency || "EUR") !== (d.meta.currency || "EUR")))).forEach(([f, v, , shown, plain]) => {
    out[f] = `<div class="sugg-row"><button class="chip sugg" data-apply="${f}" data-value="${esc(plain ?? v)}">${icon("check")}<span>${tr("Erkannt: <b>{0}</b>", esc(shown))}</span></button></div>`;
  });
  return out;
}

// Einzelposten des Kassenbons
function itemsHtml({ items, amount, currency, extracted: ex }) {
  if (!items || !items.length) return "";
  if (ex && ex.currency && ex.amount !== amount) currency = ex.currency; // Betrag umgerechnet eingetragen, Posten wie aufgedruckt
  const qty = (q) => q && q !== 1 ? `${fmtNum(q, 3)} × ` : "";
  return `<div class="group">
    <details class="cell stack"><summary>${tr("Einzelposten")} <span class="sub">· ${tr("{0} Artikel", items.length)}</span></summary>${items.map((it) => `
      <div class="row-between item-row"><span class="ellipsis">${qty(it.qty)}${esc(it.name)}</span><span class="value">${fmtAmount(it.price, currency)}</span></div>`).join("")}</details></div>`;
}

// QR- oder Strichcode der Registrierkasse (RKSV): exakte Werte vom Beleg
function rksvHtml(r, pending) {
  const input = '<input id="qrIn" type="file" accept="image/*" capture="environment" class="hidden">';
  if (!r) return pending ? "" : `<div class="group"><button class="cell indent" data-rksv><span class="badge-ico bg-green">${icon("shield")}</span>
    <div class="grow"><div class="ellipsis">${tr("QR-/Strichcode ergänzen")}</div><div class="sub">${tr("Bon zu lang? QR- oder Strichcode der Kasse separat fotografieren.")}</div></div>${icon("camera", "chev")}</button>${input}</div>`;
  const t = r.datetime ? fmtTime(r.datetime) : "";
  return `<div class="group"><details class="cell stack rksv"><summary>${icon("shield")} ${tr("Code der Registrierkasse")} <span class="sub">· ${fmtAmount(r.amount, "EUR")}</span></summary>
    <div class="cell"><span class="grow">${tr("Datum, Uhrzeit")}</span><span class="value">${esc(fmtDate(r.date))}${t ? `, ${esc(t)}` : ""}</span></div>
    <div class="cell"><span class="grow">${tr("Gesamt")}</span><span class="value">${fmtAmount(r.amount, "EUR")}</span></div>
    ${Object.entries(r.vat || {}).map(([k, v]) => `<div class="cell indent"><span class="grow sub">${tr("MwSt-Satz {0}", esc(trMsg(k)))}</span><span class="value">${fmtAmount(v, "EUR")}</span></div>`).join("")}
    <div class="cell"><span class="grow">${tr("Belegnummer")}</span><span class="value">${esc(r.receipt_no)}</span></div>
    <div class="cell"><span class="grow">${tr("Kasse")}</span><span class="value ellipsis">${esc(r.cash_register)}</span></div>
    <div class="sub small-note">${tr("Datum und Betrag stammen aus dem QR- bzw. Strichcode und sind genauer als die Texterkennung. Beträge brutto je Steuersatz.")}</div>
    <button class="linkbtn" data-rksv>${tr("Anderen Code fotografieren")}</button>${input}</details></div>`;
}

const CURRENCIES = ["EUR", "CHF", "CZK", "DKK", "GBP", "HUF", "NOK", "PLN", "SEK", "TRY", "USD"];
function currencyOptions(meta) {
  const cur = meta.currency || "EUR";
  const all = new Set([...CURRENCIES, cur, (meta.extracted || {}).currency || "EUR"]);
  return [...all].map((c) => `<option value="${esc(c)}" ${c === cur ? "selected" : ""}>${c === "EUR" ? "€" : esc(c)}</option>`).join("");
}

function typeOptions(types, current) {
  const all = types.includes(current) || !current ? types : [...types, current];
  return all.map((t) => `<option value="${esc(t)}" ${t === current ? "selected" : ""}>${esc(trName(t))}</option>`).join("");
}

// ---------------------------------------------------------------- Erfassen
// Über das Teilen-Menü (Android) empfangene Dateien vom Service Worker abholen. Auch eine fremde Webseite
// kann an /share senden, ohne dass sich das unterscheiden lässt: erst nach „Übernehmen“ werden es Seiten.
async function loadShared() {
  try {
    if (window.caches && await caches.has("slipsnap-share")) {
      const cache = await caches.open("slipsnap-share");
      const files = [];
      for (const req of await cache.keys()) {
        const res = await cache.match(req);
        const blob = await res.blob(), sent = res.headers.get("X-Type"); // bis Version 5 des Service Workers stand der Typ in Content-Type
        files.push(withOrigin(new File([blob], decodeURIComponent(res.headers.get("X-Name") || "datei"), { type: sent === null ? blob.type : decodeURIComponent(sent) }), "share"));
      }
      await caches.delete("slipsnap-share");
      state.shared.push(...files);
    }
  } catch (e) { toast(tr("Geteilte Dateien konnten nicht übernommen werden")); }
}

async function viewCapture() {
  setTabs("capture");
  await loadShared(); // z. B. wenn vor dem Teilen erst angemeldet werden musste
  const types = await loadTypes();
  await loadCategories();
  if (location.hash !== "#/erfassen") return; // inzwischen weiternavigiert
  render(`<div class="navbar large"><h1>${tr("Erfassen")}</h1></div><main><div id="uploads"></div>
    <div id="shared"></div>
    <div class="stack-gap"><button class="btn" id="cam">${icon("camera")} ${tr("Foto aufnehmen")}</button>
    <button class="btn secondary" id="pick">${icon("folder")} ${tr("Fotos oder PDFs wählen")}</button></div>
    <input id="camIn" type="file" accept="image/*" capture="environment" class="hidden">
    <input id="pickIn" type="file" accept="image/*,application/pdf" multiple class="hidden">
    <div class="section-title" id="pagesTitle">${tr("Seiten")}</div><div class="capture-pages" id="cp"></div>
    <div class="section-foot" id="pagesHint">${tr("Mehrseitige Dokumente: einfach weitere Fotos aufnehmen – sie werden als Seiten angehängt.")}</div>
    <div class="section-title">${tr("Sichtbarkeit")}</div>
    <div class="segmented" id="vis"><button data-v="private">${tr("Nur für mich")}</button><button data-v="shared">${tr("Für alle")}</button></div>
    <div class="section-foot" id="visHint"></div>
    <div class="section-title">${tr("Details")}</div><div class="group">
      <div class="cell"><label for="ty">${tr("Art")}</label><select id="ty"><option value="" selected>${tr("Automatisch")}</option>${typeOptions(types, "")}</select></div>
      <div class="cell"><label for="ca">${tr("Kategorie")}</label><select id="ca">${categoryOptions("", tr("Automatisch"), "")}</select></div>
      <div class="cell"><label for="t">${tr("Titel")}</label><input id="t" placeholder="${tr("Automatisch (Händler)")}"></div>
      <div class="cell"><label for="dt">${tr("Datum")}</label><input id="dt" type="date"></div>
    </div>
    <div class="section-foot">${tr("Leere Felder füllt SlipSnap nach der Texterkennung automatisch aus. Fotos bekommen das heutige Datum.")}</div>
    <div class="stack-gap"><p></p><button class="btn" id="save" disabled>${tr("Dokument sichern")}</button></div></main>`);
  // Eingaben gehören zu den Fotos: Wie diese überstehen sie einen Wechsel der Ansicht und eine neue Anmeldung
  const form = state.form;
  const drawVis = () => {
    $$("#vis button").forEach((b) => b.classList.toggle("on", b.dataset.v === form.vis));
    $("#visHint").textContent = form.vis === "private"
      ? tr("Wird mit deinem persönlichen Schlüssel verschlüsselt. Niemand sonst kann es sehen – auch kein Admin.")
      : tr("Alle Familienmitglieder können dieses Dokument sehen.");
  };
  drawVis();
  $$("#vis button").forEach((b) => (b.onclick = () => { form.vis = b.dataset.v; drawVis(); }));
  for (const k of ["ty", "ca", "t", "dt"]) {
    const el = $(`#${k}`), keep = () => { form[k] = el.value; };
    el.value = form[k]; el.oninput = el.onchange = keep;
    if (el.selectedIndex < 0) { el.selectedIndex = 0; keep(); } // gemerkte Art oder Kategorie gibt es nicht mehr
  }
  state.picking = false;
  for (const [btn, sel, from] of [["#cam", "#camIn", "camera"], ["#pick", "#pickIn", "pick"]]) {
    const input = $(sel);
    $(btn).onclick = () => { state.picking = true; input.click(); };
    input.addEventListener("cancel", () => { state.picking = false; });
    input.onchange = () => { state.picking = false; for (const f of input.files) state.capture.push(withOrigin(f, from)); input.value = ""; drawCapture(); };
  }
  drawCapture();
  drawUploads();
  $("#save").onclick = () => {
    if (!state.capture.length) return;
    const u = { files: state.capture, form: state.form, error: "", retry: false };
    state.capture = []; state.form = { ...CAPTURE_FORM }; // sofort frei für den nächsten Beleg
    state.uploads.push(u);
    viewCapture();
    upload(u);
  };
}

// Belege gehen im Hintergrund an den Server und bleiben samt Eingaben erhalten, bis er sie bestätigt hat
async function upload(u) {
  u.error = ""; drawUploads();
  const fd = new FormData();
  u.files.forEach((f) => fd.append("files", f, f.name || "foto.jpg"));
  fd.append("visibility", u.form.vis);
  fd.append("origin", captureOrigin(u.files[0]));
  fd.append("doc_type", u.form.ty);
  fd.append("title", u.form.t);
  fd.append("doc_date", u.form.dt);
  fd.append("category_id", u.form.ca);
  let id, msg = "";
  try {
    // nach 5 Minuten aufgeben, bei großen Dateien später (für eine langsame Leitung mit 50 KB/s)
    const d = await api("/api/docs", { method: "POST", form: fd, wait: 300000 + u.files.reduce((n, f) => n + f.size, 0) / 50 });
    id = d.id;
    if (d.left_out || (d.duplicates && d.duplicates.length)) msg = trMsg(d.left_out) || tr("Gesichert – diesen Beleg gibt es vermutlich schon");
  } catch (err) {
    if (err.status !== 409 || !err.detail || !err.detail.id) {
      // ohne Verbindung oder Anmeldung: später von selbst wiederholen (resend), sonst entscheidet der Benutzer
      u.error = err.message; u.retry = !err.status || err.status === 401;
      drawUploads(); toast(tr("Beleg noch nicht gesichert: {0}", err.message)); return;
    }
    // gleiche Datei gibt es schon: nicht nochmals anlegen, vorhandenes Dokument zeigen
    id = err.detail.id; msg = err.message;
  }
  state.uploads = state.uploads.filter((x) => x !== u);
  drawUploads();
  if (msg) { haptic(); toast(msg); } else hud(tr("Gesichert"));
  // Fertiges Dokument nur öffnen, wenn hier niemand schon den nächsten Beleg begonnen hat
  const next = state.uploads.length || state.capture.length || state.shared.length || state.picking || Object.keys(CAPTURE_FORM).some((k) => state.form[k] !== CAPTURE_FORM[k]);
  if (location.hash === "#/erfassen" && !next) location.hash = `#/dokument/${id}`;
  else if ($("#list") && !state.sel) loadDocs(true);
  else if ($("#home")) loadHome();
}
function resend() { state.uploads.filter((u) => u.error && u.retry).forEach(upload); }

function drawUploads() {
  const cta = $("#tabbar .cta"), failed = state.uploads.some((u) => u.error), el = $("#uploads");
  cta.classList.toggle("failed", failed);
  cta.setAttribute("aria-label", failed ? tr("Erfassen, ein Beleg ist noch nicht gesichert") : tr("Erfassen"));
  if (!el) return;
  el.innerHTML = state.uploads.length ? `<div class="group">${state.uploads.map((u, i) => `<div class="cell">${u.error ? "" : '<span class="spinner dark"></span>'}
    <div class="grow"><div class="ellipsis">${esc(u.form.t || (u.files.length === 1 ? tr("1 Seite") : tr("{0} Seiten", u.files.length)))}${u.form.vis === "private" ? ` · ${tr("Nur für mich")}` : ""}</div>
    <div class="sub">${u.error ? tr("Noch nicht gesichert: {0}", esc(u.error)) : tr("Wird gesichert…")}</div></div></div>
    ${u.error ? `<div class="cell"><button class="navbtn" data-again="${i}">${tr("Nochmal versuchen")}</button><span class="grow"></span><button class="navbtn destructive-text" data-drop="${i}">${tr("Verwerfen")}</button></div>` : ""}`).join("")}</div><p></p>` : "";
  $$("[data-again]", el).forEach((b) => (b.onclick = () => upload(state.uploads[+b.dataset.again])));
  $$("[data-drop]", el).forEach((b) => (b.onclick = () => {
    if (b.dataset.confirm !== "1") { b.dataset.confirm = "1"; b.textContent = tr("Wirklich?"); return; }
    state.uploads.splice(+b.dataset.drop, 1); drawUploads();
  }));
}

// Herkunft je Datei merken; fürs Dokument zählt die erste Seite
function withOrigin(f, from) { f.slipOrigin = from; return f; }
function captureOrigin(f) {
  if (!f) return "";
  if (f.slipOrigin === "camera" || f.slipOrigin === "share") return f.slipOrigin;
  return f.type === "application/pdf" ? "pdf" : "photo";
}

function drawCapture() {
  const cp = $("#cp");
  if (!cp) return;
  revokeBlobs();
  const preview = (f) => {
    if (!f.type.startsWith("image/")) return icon("pdf");
    if (/hei[cf]/.test(f.type)) return icon("photo");
    const u = URL.createObjectURL(f); blobUrls.push(u);
    return `<img src="${u}" alt="">`;
  };
  const sh = $("#shared"), n = state.shared.length;
  sh.innerHTML = n ? `<div class="section-title">${n === 1 ? tr("Geteilte Datei") : tr("{0} geteilte Dateien", n)}</div>
    <div class="group">${state.shared.map((f) => `<div class="cell shared-file"><span class="thumb">${preview(f)}</span>
      <div class="grow"><div class="ellipsis">${esc(f.name)}</div><div class="sub">${fmtSize(f.size)}</div></div></div>`).join("")}</div>
    <div class="section-foot">${n === 1 ? tr("Hast du diese Datei gerade selbst geteilt? Wenn nicht, bitte verwerfen.") : tr("Hast du diese Dateien gerade selbst geteilt? Wenn nicht, bitte verwerfen.")}</div>
    <div class="stack-gap shared-ask"><button class="btn" id="shOk">${tr("Übernehmen")}</button><button class="btn secondary" id="shNo">${tr("Verwerfen")}</button></div>` : "";
  if (n) {
    $("#shOk").onclick = () => { state.capture.push(...state.shared); state.shared = []; drawCapture(); };
    $("#shNo").onclick = () => { state.shared = []; drawCapture(); toast(tr("Verworfen")); };
  }
  cp.innerHTML = state.capture.map((f, i) =>
    `<div class="cp">${preview(f)}<span class="no">${i + 1}</span><button class="rm" data-i="${i}" aria-label="${tr("Entfernen")}">${icon("x")}</button></div>`).join("");
  $$(".rm", cp).forEach((b) => (b.onclick = () => { state.capture.splice(+b.dataset.i, 1); drawCapture(); }));
  const has = state.capture.length > 0;
  $("#save").disabled = !has;
  $("#pagesTitle").classList.toggle("hidden", !has);
  $("#cam").innerHTML = `${icon("camera")} ${has ? tr("Weitere Seite fotografieren") : tr("Foto aufnehmen")}`;
}

// ---------------------------------------------------------------- Einstellungen
function viewSettings() {
  setTabs("settings");
  const u = state.user;
  render(`<div class="navbar large"><h1>${tr("Einstellungen")}</h1></div><main>
    <div class="section-title"></div><div class="group"><div class="cell"><span class="badge-ico bg-gray">${icon("person")}</span>
      <div class="grow"><div>${esc(u.display_name)}</div><div class="sub">${esc(u.username)}${u.is_admin ? ` · ${tr("Administrator")}` : ""}</div></div></div></div>
    <div class="section-title">${tr("Sicherheit")}</div><div class="group">
      <a class="cell indent" href="#/passkeys"><span class="badge-ico bg-blue">${icon("key")}</span><span class="grow">${tr("Passkeys")}</span>${icon("chev", "chev")}</a>
      <button class="cell indent" id="rc"><span class="badge-ico bg-green">${icon("shield")}</span><span class="grow">${tr("Neuer Wiederherstellungsschlüssel")}</span>${icon("chev", "chev")}</button>
      <button class="cell indent" id="pp"><span class="badge-ico bg-indigo">${icon("lock")}</span><span class="grow">${tr("Passphrase festlegen")}</span>${icon("chev", "chev")}</button>
    </div>
    <div class="section-title">${tr("Erfassen")}</div><div class="group">
      <a class="cell indent" href="#/teilen"><span class="badge-ico bg-green">${icon("share")}</span><span class="grow">${tr("Vom iPhone teilen")}</span>${icon("chev", "chev")}</a></div>
    <div class="section-title">${tr("Ordnung")}</div><div class="group">
      <a class="cell indent" href="#/kategorien"><span class="badge-ico bg-orange">${icon("folderTag")}</span><span class="grow">${tr("Kategorien")}</span>${icon("chev", "chev")}</a>
      <a class="cell indent" href="#/arten"><span class="badge-ico bg-indigo">${icon("doc")}</span><span class="grow">${tr("Arten")}</span>${icon("chev", "chev")}</a>
      <a class="cell indent" href="#/papierkorb"><span class="badge-ico bg-gray">${icon("trash")}</span><span class="grow">${tr("Papierkorb")}</span>${icon("chev", "chev")}</a>
      ${u.is_admin ? "" : `<a class="cell indent" href="#/virenscan"><span class="badge-ico bg-green">${icon("shield")}</span><span class="grow">${tr("Virenscan")}</span>${icon("chev", "chev")}</a>`}</div>
    ${u.is_admin ? `<div class="section-title">${tr("Verwaltung")}</div><div class="group">
      <a class="cell indent" href="#/benutzer"><span class="badge-ico bg-orange">${icon("people")}</span><span class="grow">${tr("Benutzer")}</span>${icon("chev", "chev")}</a>
      <a class="cell indent" href="#/backup"><span class="badge-ico bg-blue">${icon("cloud")}</span><span class="grow">${tr("Backup")}</span>${icon("chev", "chev")}</a>
      <a class="cell indent" href="#/email-import"><span class="badge-ico bg-indigo">${icon("mail")}</span><span class="grow">${tr("E-Mail-Import")}</span>${icon("chev", "chev")}</a>
      <a class="cell indent" href="#/ki-erkennung"><span class="badge-ico bg-orange">${icon("sparkle")}</span><span class="grow">${tr("KI-Erkennung")}</span>${icon("chev", "chev")}</a>
      <a class="cell indent" href="#/virenscan"><span class="badge-ico bg-green">${icon("shield")}</span><span class="grow">${tr("Virenscan")}</span>${icon("chev", "chev")}</a>
      <a class="cell indent" href="#/protokoll"><span class="badge-ico bg-gray">${icon("list")}</span><span class="grow">${tr("Protokoll")}</span>${icon("chev", "chev")}</a></div>` : ""}
    <div class="section-title">${tr("Anzeige")}</div><div class="group"><div class="cell indent"><span class="badge-ico bg-blue">${icon("globe")}</span><label for="lang">${tr("Sprache")}</label>
      <select id="lang">${[["", tr("Wie das Gerät")], ["de", "Deutsch"], ["en", "English"]].map(([v, l]) => `<option value="${v}" ${v === savedLang() ? "selected" : ""}>${l}</option>`).join("")}</select></div></div>
    <div class="section-title"></div><div class="group"><button class="cell destructive" id="lo">${tr("Abmelden")}</button></div>
    <div class="footer-note">SlipSnap ${esc(state.version)}${state.built ? ` · ${tr("Stand {0}", esc(fmtDate(state.built)))}` : ""}</div></main>`);
  $("#lang").onchange = (e) => {
    const y = window.scrollY;
    chosen = e.target.value;
    try { if (chosen) localStorage.setItem(LANG_KEY, chosen); else localStorage.removeItem(LANG_KEY); } catch { /* gesperrt: gilt bis zum Schließen */ }
    setLang(); drawUploads(); viewSettings();
    window.scrollTo(0, y); $("#lang").focus({ preventScroll: true }); // Auswahl bleibt, wo sie war
  };
  $("#rc").onclick = () => openSheet(`<main><p></p><div class="group"><div class="cell sub">${tr("Der bisherige Wiederherstellungsschlüssel wird ungültig.")}</div>
      <button class="cell action" id="go">${tr("Neuen Schlüssel erzeugen")}</button></div><p></p><div class="group"><button class="cell action" data-close>${tr("Abbrechen")}</button></div></main>`,
    (el, close) => { $("#go", el).onclick = async () => { try { const r = await api("/api/recovery-code", { method: "POST" }); close(); await showRecoveryCode(r.recovery_code); tokenRevoked(r); } catch (e) { toast(e.message); } }; });
  $("#pp").onclick = async () => { const p = await askPassphrase(); if (p) { try { const r = await api("/api/passphrase", { method: "POST", json: { passphrase: p } }); toast(tr("Passphrase gespeichert")); tokenRevoked(r); } catch (e) { toast(e.message); } } };
  $("#lo").onclick = async (ev) => { // neu laden: verwirft Fotos, Suche und Filter im Speicher
    const b = ev.currentTarget;
    await loadShared(); // Geteiltes, das noch nicht abgeholt ist, soll der nächste Benutzer nicht vorfinden
    if ((state.capture.length || state.shared.length || state.uploads.length) && b.dataset.confirm !== "1") {
      b.dataset.confirm = "1"; b.textContent = tr("Nicht gesicherte Belege verwerfen?"); return;
    }
    try { await api("/api/logout", { method: "POST" }); location.replace("/"); } catch (e) { toast(e.message); }
  };
}

// ---------------------------------------------------------------- E-Mail-Import (Admin)
function mailStatus(a) {
  const lr = a.last_result;
  const when = a.last_run ? `${fmtDate(a.last_run)} ${fmtTime(a.last_run)}` : "";
  const what = lr ? (lr.ok ? tr("{0} übernommen, {1} nicht übernommen", lr.imported, lr.skipped) : (trMsg(lr.error) || tr("Fehler"))) : tr("Noch nie abgerufen");
  return { what, when };
}

async function viewMailAccounts() {
  if (location.hash !== "#/email-import") return; // während eines langen Abrufs weiternavigiert
  setTabs("settings");
  const [{ accounts }, { users }] = await Promise.all([api("/api/mail-import"), api("/api/users")]);
  const owner = (id) => (users.find((u) => u.id === id) || {}).display_name || "";
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("E-Mail-Import")}</div></div></div><main>
    <p class="section-foot">${tr("SlipSnap holt regelmäßig ungelesene E-Mails aus einem oder mehreren Postfächern und übernimmt PDF- und Bild-Anhänge als Dokument. Tipp: ein eigenes Postfach oder eine Weiterleitung nur für Rechnungen verwenden.")}</p>
    <div class="section-title">${tr("Postfächer")}</div><div class="group">
      ${accounts.map((a) => { const st = mailStatus(a); return `<a class="cell indent" href="#/email-import/${esc(a.id)}"><span class="badge-ico ${a.enabled ? "bg-indigo" : "bg-gray"}">${icon("mail")}</span>
        <div class="grow"><div class="ellipsis">${esc(a.name || a.username || a.host || tr("Postfach"))}</div>
        <div class="sub ellipsis">${a.enabled ? "" : `${tr("Aus")} · `}${esc(st.what)}${st.when ? ` · ${esc(st.when)}` : ""}${a.owner_id ? ` · ${tr("für {0}", esc(owner(a.owner_id)))}` : ""}</div></div>${icon("chev", "chev")}</a>`; }).join("")}
      <a class="cell action" href="#/email-import/neu">${tr("Postfach hinzufügen")}</a></div>
    ${accounts.some((a) => a.enabled) ? `<div class="section-title"></div><div class="group"><button class="cell action" id="runall">${tr("Alle jetzt abrufen")}</button></div>` : ""}</main>`);
  const r = $("#runall");
  if (r) r.onclick = (e) => busy(e.currentTarget, async () => {
    const res = await api("/api/mail-import/run", { method: "POST" });
    toast(res.ok ? tr("{0} Dokument(e) übernommen", res.imported) : trMsg(res.error)); state.docs = null; viewMailAccounts();
  });
}

async function viewMailImport(id) {
  if (location.hash !== `#/email-import/${id}`) return; // während eines langen Abrufs weiternavigiert
  setTabs("settings");
  const isNew = id === "neu";
  const [{ accounts, intervals }, { users }] = await Promise.all([api("/api/mail-import"), api("/api/users")]);
  const cfg = isNew ? { name: "", enabled: true, interval: 15, host: "", security: "ssl", port: 993, username: "", has_password: false,
    folder: "INBOX", include_junk: false, skip_extras: true, body_pdf: true, owner_id: state.user.id, skipped_log: [] } : accounts.find((a) => a.id === id);
  if (!cfg) { location.hash = "#/email-import"; return; }
  cfg.intervals = intervals;
  const active = users.filter((u) => u.status === "active");
  const lr = cfg.last_result;
  const last = cfg.last_run ? `${fmtDate(cfg.last_run)} ${fmtTime(cfg.last_run)}` : "";
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/email-import">${icon("back")} ${tr("E-Mail-Import")}</a><div class="title-inline">${isNew ? tr("Neues Postfach") : esc(cfg.name || cfg.username || tr("Postfach"))}</div><button class="navbtn right" id="save">${tr("Sichern")}</button></div></div><main>
    <div class="section-title"></div><div class="group">
      <div class="cell"><label for="nm">${tr("Name")}</label><input id="nm" placeholder="${tr("z. B. Rechnungen Rene")}" value="${esc(cfg.name)}"></div>
      <div class="cell"><span class="grow">${tr("Automatisch abrufen")}</span><label class="switch"><input type="checkbox" id="en" ${cfg.enabled ? "checked" : ""}><span></span></label></div>
      <div class="cell"><label for="iv">${tr("Alle|Intervall")}</label><select id="iv">${cfg.intervals.map((m) => `<option value="${m}" ${m === cfg.interval ? "selected" : ""}>${tr("{0} Minuten", m)}</option>`).join("")}</select></div></div>
    <div class="section-title">${tr("Postfach (IMAP)")}</div><div class="group">
      <div class="cell"><label for="ho">${tr("Server")}</label><input id="ho" autocapitalize="none" placeholder="imap.example.com" value="${esc(cfg.host)}"></div>
      <div class="cell"><label for="se">${tr("Sicherheit")}</label><select id="se"><option value="ssl" ${cfg.security === "ssl" ? "selected" : ""}>SSL/TLS</option><option value="starttls" ${cfg.security === "starttls" ? "selected" : ""}>STARTTLS</option></select></div>
      <div class="cell"><label for="po">${tr("Port")}</label><input id="po" inputmode="numeric" value="${esc(cfg.port)}"></div>
      <div class="cell"><label for="us">${tr("Benutzer|Postfach")}</label><input id="us" autocapitalize="none" autocomplete="off" value="${esc(cfg.username)}"></div>
      <div class="cell"><label for="pw">${tr("Passwort")}</label><input id="pw" type="password" autocomplete="new-password" placeholder="${cfg.has_password ? tr("gespeichert") : ""}"></div>
      <div class="cell"><label for="fo">${tr("Ordner")}</label><input id="fo" autocapitalize="none" placeholder="INBOX" value="${esc(cfg.folder)}"></div>
      <div class="cell"><span class="grow">${tr("Auch Spam/Junk durchsuchen")}</span><label class="switch"><input type="checkbox" id="jk" ${cfg.include_junk ? "checked" : ""}><span></span></label></div></div>
    <div class="section-foot">${tr("Mehrere Ordner durch Komma trennen, z. B. „INBOX, Rechnungen“. Spam/Junk wird automatisch gefunden. Bei Gmail, Outlook & Co. ein App-Passwort verwenden. Das Passwort wird verschlüsselt gespeichert.")}</div>
    <div class="section-title">${tr("Anhänge")}</div><div class="group">
      <div class="cell"><span class="grow">${tr("AGB, Widerruf, Datenschutz weglassen")}</span><label class="switch"><input type="checkbox" id="sx" ${cfg.skip_extras !== false ? "checked" : ""}><span></span></label></div>
      <div class="cell"><span class="grow">${tr("Rechnung im Mailtext als PDF")}</span><label class="switch"><input type="checkbox" id="bp" ${cfg.body_pdf !== false ? "checked" : ""}><span></span></label></div></div>
    <div class="section-foot">${tr("Beilagen werden am Dateinamen oder an der Überschrift auf der ersten Seite erkannt und in der Notiz des Dokuments genannt. Mails ohne Anhang werden als PDF übernommen, wenn der Text nach Rechnung aussieht (Betrag und z. B. Rechnungsnummer, Summe oder Zahlungsbestätigung; bei Weitergeleitetem genügt ein passendes Wort); Bilder aus dem Internet werden dabei nicht geladen. Fotos aus der iPhone-Mail-App werden auch übernommen, wenn sie im Text stecken.")}</div>
    <div class="section-title">${tr("Importierte Dokumente")}</div><div class="group">
      <div class="cell"><label for="ow">${tr("Gehören")}</label><select id="ow"><option value="">${tr("Bitte wählen")}</option>${active.map((u) => `<option value="${u.id}" ${u.id === cfg.owner_id ? "selected" : ""}>${esc(u.display_name)}</option>`).join("")}</select></div></div>
    <div class="section-foot">${tr("Importe sind immer „Für alle“ sichtbar, weil der Server ohne Anmeldung keine privaten Dokumente verschlüsseln kann. Der Besitzer kann sie danach auf „Nur für mich“ stellen.")}</div>
    ${isNew ? "" : `<div class="section-title">${tr("Letzter Abruf")}</div><div class="group">
      <div class="cell"><span class="grow">${lr ? (lr.ok ? tr("{0} übernommen, {1} nicht übernommen", lr.imported, lr.skipped) : esc(trMsg(lr.error) || tr("Fehler"))) : tr("Noch nie")}</span><span class="value">${esc(last)}</span></div>
      <button class="cell action" id="run">${tr("Jetzt abrufen")}</button></div>`}
    ${cfg.skipped_log.length ? `<div id="skipped"><div class="section-title">${tr("Nicht übernommen")}</div><div class="group">${cfg.skipped_log.map((s) => `
      <details class="cell stack" data-key="${esc(s.key)}"><summary><div class="grow"><div class="ellipsis">${esc(s.subject || tr("(ohne Betreff)"))}</div>
        <div class="sub ellipsis">${esc(s.from || tr("unbekannt"))} · ${esc(fmtDate(s.at))}${s.folder ? ` · ${esc(s.folder)}` : ""}</div></div></summary>
        <div class="sub">${esc(trMsg(s.reason))}</div>${(s.parts || []).length ? `<div class="sub">${tr("Inhalt: {0}", esc(s.parts.map((p) => trMsg(p)).join(", ")))}</div>` : ""}
        <div class="row-links"><button class="btn-link retry">${tr("Neu einlesen")}</button>
        <button class="btn-link raw">${tr("Original sichern (.eml)")}</button>
        <button class="btn-link destructive-text drop">${tr("Löschen")}</button></div></details>`).join("")}</div>
      <div class="section-foot">${tr("Jede neue E-Mail wird einmal geprüft, egal ob gelesen oder ungelesen. „Neu einlesen“ prüft eine E-Mail nochmals, z. B. nach einem Update. „Löschen“ entfernt den Eintrag aus dieser Liste. Die E-Mail bleibt im Postfach, wird aber nicht nochmals versucht.")}</div></div>` : ""}
    ${isNew ? "" : `<div class="section-title"></div><div class="group"><button class="cell destructive" id="del">${tr("Postfach entfernen")}</button></div>
      <div class="section-foot">${tr("Bereits übernommene Dokumente bleiben erhalten.")}</div>`}</main>`);
  const body = () => ({ name: $("#nm").value.trim(), enabled: $("#en").checked, interval: Number($("#iv").value), host: $("#ho").value.trim(), security: $("#se").value,
    port: Number($("#po").value) || 993, username: $("#us").value.trim(), password: $("#pw").value || null,
    folder: $("#fo").value.trim() || "INBOX", include_junk: $("#jk").checked, skip_extras: $("#sx").checked, body_pdf: $("#bp").checked, owner_id: $("#ow").value ? Number($("#ow").value) : null });
  $("#se").onchange = () => { $("#po").value = $("#se").value === "ssl" ? 993 : 143; };
  const save = async () => {
    const r = isNew ? await api("/api/mail-import/accounts", { method: "POST", json: body() })
      : await api(`/api/mail-import/accounts/${encodeURIComponent(id)}`, { method: "PUT", json: body() });
    return r;
  };
  $("#save").onclick = (e) => busy(e.currentTarget, async () => {
    const r = await save(); toast(tr("Gesichert"));
    if (isNew) location.hash = `#/email-import/${r.id}`; else viewMailImport(id);
  });
  const run = $("#run");
  if (run) run.onclick = (e) => busy(e.currentTarget, async () => {
    await save();
    const r = await api(`/api/mail-import/accounts/${encodeURIComponent(id)}/run`, { method: "POST" });
    toast(r.ok ? tr("{0} Dokument(e) übernommen", r.imported) : trMsg(r.error)); state.docs = null; viewMailImport(id);
  });
  const key = (b) => b.closest("details").dataset.key;
  document.querySelectorAll("button.retry").forEach((b) => { b.onclick = (e) => busy(e.currentTarget, async () => {
    const r = await api(`/api/mail-import/accounts/${encodeURIComponent(id)}/retry`, { method: "POST", json: { key: key(b) } });
    toast(!r.ok ? trMsg(r.error) : r.imported ? tr("Übernommen") : tr("Wieder nicht übernommen, Grund siehe Liste")); state.docs = null; viewMailImport(id);
  }); });
  document.querySelectorAll("button.raw").forEach((b) => { b.onclick = (e) => busy(e.currentTarget, async () => {
    const f = await fetchFile(`/api/mail-import/accounts/${encodeURIComponent(id)}/raw?key=${key(b)}`);
    offerFile(new File([f], "mail.eml", { type: "message/rfc822" }), false, true);
  }); });
  const skipped = $("#skipped");
  document.querySelectorAll("button.drop").forEach((b) => { b.onclick = () => {
    if (b.dataset.confirm !== "1") { b.dataset.confirm = "1"; b.textContent = tr("Wirklich?"); return; }
    busy(b, async () => {
      const { skipped_log: left } = await api(`/api/mail-import/accounts/${encodeURIComponent(id)}/skipped/${key(b)}`, { method: "DELETE" });
      b.closest("details").remove(); // nur der Eintrag: Eingaben oben im Formular und die Stelle am Bildschirm bleiben
      const shown = $$("details", skipped).map((d) => d.dataset.key);
      if (!shown.length) skipped.remove();
      // Hinweis auf der Startseite: rückt eine ältere E-Mail nach, die hier schon zu sehen war, gilt sie als gesehen
      if (left.every((s) => shown.includes(s.key))) await refreshStatus().then(markNotices).catch(() => {});
      else state.statusAt = 0;
    });
  }; });
  const del = $("#del");
  if (del) del.onclick = () => openSheet(`<main><p></p><div class="group"><div class="cell sub">${tr("Das Postfach wird nicht mehr abgerufen. Übernommene Dokumente bleiben.")}</div>
      <button class="cell destructive" id="go">${tr("Postfach entfernen")}</button></div><p></p><div class="group"><button class="cell action" data-close>${tr("Abbrechen")}</button></div></main>`,
    (el, close) => { $("#go", el).onclick = async () => { try { await api(`/api/mail-import/accounts/${encodeURIComponent(id)}`, { method: "DELETE" }); close(); location.hash = "#/email-import"; } catch (e) { toast(e.message); } }; });
}

// ---------------------------------------------------------------- KI-Erkennung (Admin)
async function viewAiSettings(results = null) {
  if (location.hash !== "#/ki-erkennung") return; // während eines langen Tests weiternavigiert
  setTabs("settings");
  const cfg = await api("/api/ai-settings");
  const sw = (id, label, on) => `<div class="cell"><span class="grow">${label}</span><label class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""}><span></span></label></div>`;
  const provs = cfg.providers;
  const prov = (p, i) => `<div class="section-title">${esc(trMsg(p.name))}</div><div class="group" data-pid="${esc(p.id)}">
      <div class="cell"><span class="grow">${tr("Verwenden")}</span><label class="switch"><input type="checkbox" class="pen" ${p.enabled ? "checked" : ""}><span></span></label></div>
      <div class="cell"><label>${tr("Adresse")}</label><input class="purl" autocapitalize="none" placeholder="https://…/v1" value="${esc(p.base_url)}" ${p.id === "custom" ? "" : "readonly"}></div>
      ${p.has_key || !p.needs_key ? `<div class="cell"><label>${tr("Modell")}</label><select class="psel"><option value="">${tr("Liste wird geladen …")}</option></select></div>` : ""}
      <div class="cell"><label>${tr("Modelle")}</label><input class="pmod" autocapitalize="none" autocomplete="off" placeholder="${tr("Modell-ID, weitere durch Komma")}" value="${esc(p.models.join(", "))}"></div>
      <div class="cell"><label>${tr("API-Schlüssel")}</label><input class="pkey" type="password" autocomplete="new-password" placeholder="${p.has_key ? tr("gespeichert") : p.needs_key ? tr("nötig") : tr("nicht nötig")}"></div>
      ${p.has_key ? `<div class="cell"><span class="grow">${tr("Gespeicherten Schlüssel löschen")}</span><label class="switch"><input type="checkbox" class="pclr"><span></span></label></div>` : ""}
      ${p.last ? `<div class="cell sub ${p.last.error ? "warn" : ""}">${tr("Zuletzt ({0}): {1}", esc(p.last.model), esc(trMsg(p.last.error) || tr("erfolgreich")))} · ${esc(fmtDate(p.last.at))}</div>` : ""}
      <div class="cell"><span class="grow sub">${tr("Reihenfolge")}</span>
        <button class="navbtn pup" ${i === 0 ? "disabled" : ""} aria-label="${tr("Nach oben")}">${icon("up")}</button>
        <button class="navbtn pdown" ${i === provs.length - 1 ? "disabled" : ""} aria-label="${tr("Nach unten")}">${icon("down")}</button></div></div>
    <div class="section-foot">${esc(trMsg(p.note))}</div>`;
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("KI-Erkennung")}</div><button class="navbtn right" id="save">${tr("Sichern")}</button></div></div><main>
    <p class="section-foot">${tr("Zusätzlich zur lokalen Texterkennung liest ein KI-Modell eines EU-Anbieters Händler, Datum, Betrag, Art und Einzelposten. Gültige KI-Werte haben Vorrang, der QR-Code der Registrierkasse bleibt maßgeblich.")}</p>
    <div class="section-title"></div><div class="group">${sw("en", tr("KI-Erkennung"), cfg.enabled)}${sw("pr", tr("Auch „Nur für mich“-Belege senden"), cfg.include_private)}</div>
    <div class="section-foot">${tr("Das Belegbild wird an den gewählten Anbieter gesendet. Lokale Texterkennung läuft immer zusätzlich. „Nur für mich“-Belege werden nur gesendet, wenn das oben eingeschaltet ist. Gesendet wird jedes Format: Fotos und PDFs (bis 4 Seiten), beim Erfassen und bei jedem „Text neu“.")}</div>
    ${provs.map(prov).join("")}
    <div class="section-foot">${tr("Die Anbieter werden der Reihe nach probiert, je Anbieter die Modelle von links nach rechts. Bei Limit (429), Fehler oder Kosten (402) kommt das nächste. Modell-IDs können sich beim Anbieter ändern.")}</div>
    <div class="section-title">${tr("Verbrauch")}</div><div class="group">
      ${(cfg.usage || []).length ? cfg.usage.slice(0, 24).map((u) => `<div class="cell"><div class="grow"><div class="ellipsis">${esc(trMsg(u.provider))} · ${esc(u.model)}</div>
        <div class="sub">${esc(u.month.slice(5))}/${esc(u.month.slice(0, 4))} · ${tr("{0} Anfragen", fmtNum(u.requests))}</div></div>
        <span class="value">${tr("{0} Tokens", fmtNum(u.prompt + u.completion))}</span></div>`).join("")
        : `<div class="cell sub">${tr("Noch keine Anfragen")}</div>`}</div>
    <div class="section-foot">${tr("Zählt SlipSnap selbst mit (Tokens laut Antwort des Anbieters). Das Guthaben gibt Mistral über die API nicht heraus: Du siehst es im Mistral Admin Panel unter Billing → Credits, den Verbrauch unter API → Usage. Ist das Guthaben aufgebraucht, antwortet Mistral mit Fehler 402 und SlipSnap nimmt den nächsten Anbieter.")}</div>
    <div class="section-title">${tr("Test")}</div><div class="group">
      ${(results || []).map((r) => `<div class="cell"><div class="grow"><div class="ellipsis">${esc(trMsg(r.provider))}${r.model ? ` · ${esc(r.model)}` : ""}</div>
        <div class="sub ${r.ok ? "" : "warn"}">${r.ok ? (r.read_ok ? tr("Funktioniert, Testbetrag richtig gelesen") : tr("Antwortet, gelesener Betrag: {0}", esc(r.amount || tr("keiner")))) : esc(trMsg(r.error))}</div></div><span class="value">${r.ms ? `${(r.ms / 1000).toFixed(1)} s` : ""}</span></div>`).join("")}
      <button class="cell action" id="test">${tr("Verbindung testen")}</button></div>
    <div class="section-foot">${tr("Sichert die Einstellungen und schickt ein kleines Testbild („TESTBON 12,34 EUR“) an jedes Modell der eingeschalteten Anbieter.")}</div></main>`);
  const order = provs.map((p) => p.id);
  const body = () => ({ enabled: $("#en").checked, include_private: $("#pr").checked,
    providers: order.map((pid) => {
      const g = $(`[data-pid="${pid}"]`); const clr = $(".pclr", g);
      return { id: pid, enabled: $(".pen", g).checked, base_url: $(".purl", g).value.trim(),
        models: $(".pmod", g).value.split(",").map((m) => m.trim()).filter(Boolean),
        api_key: $(".pkey", g).value || null, clear_key: !!(clr && clr.checked) };
    }) });
  const save = () => api("/api/ai-settings", { method: "PUT", json: body() });
  $$("[data-pid]").forEach((g) => {
    const move = (btn, delta) => busy(btn, async () => {
      const b = body(); const i = b.providers.findIndex((p) => p.id === g.dataset.pid);
      const [p] = b.providers.splice(i, 1); b.providers.splice(i + delta, 0, p);
      await api("/api/ai-settings", { method: "PUT", json: b }); viewAiSettings(results);
    });
    $(".pup", g).onclick = (e) => move(e.currentTarget, -1);
    $(".pdown", g).onclick = (e) => move(e.currentTarget, 1);
  });
  // Auswahlliste mit allen Modellen des Anbieters (Modelle mit Bildverständnis zuerst); die Wahl
  // wird erstes Modell der Liste, die übrigen bleiben als Ausweichmodelle dahinter
  $$("[data-pid]").forEach(async (g) => {
    const sel = $(".psel", g);
    if (!sel || !$(".purl", g).value) { if (sel) sel.closest(".cell").remove(); return; }
    try {
      const { models } = await api(`/api/ai-settings/models/${encodeURIComponent(g.dataset.pid)}`, { wait: 60000 });
      const cur = $(".pmod", g).value.split(",").map((m) => m.trim()).filter(Boolean);
      const label = (m) => `${m.id}${m.vision === true ? ` · ${tr("Bild|Modell")}` : m.vision === false ? ` · ${tr("nur Text")}` : ""}`;
      sel.innerHTML = `<option value="">${models.length ? tr("Modell wählen …") : tr("Keine Modelle gefunden")}</option>` +
        models.map((m) => `<option value="${esc(m.id)}" ${m.id === cur[0] ? "selected" : ""}>${esc(label(m))}</option>`).join("");
      sel.onchange = () => {
        if (!sel.value) return;
        const rest = $(".pmod", g).value.split(",").map((m) => m.trim()).filter((m) => m && m !== sel.value);
        $(".pmod", g).value = [sel.value, ...rest].join(", ");
      };
    } catch (err) { sel.innerHTML = `<option value="">${esc(err.message || tr("Liste nicht ladbar"))}</option>`; }
  });
  $("#save").onclick = (e) => busy(e.currentTarget, async () => { await save(); toast(tr("Gesichert")); viewAiSettings(results); });
  $("#test").onclick = (e) => busy(e.currentTarget, async () => {
    await save();
    const r = await api("/api/ai-settings/test", { method: "POST" });
    if (!r.results.length) toast(tr("Kein Anbieter eingeschaltet"));
    viewAiSettings(r.results);
  });
}

// ---------------------------------------------------------------- Virenscan
function scanAllSection(st) {
  const j = st.job;
  let status = tr("Noch nicht geprüft");
  if (j && j.running) status = tr("Läuft … {0} von {1} Dokumenten", j.done, j.total || "?");
  else if (j && j.error) status = trMsg(j.error);
  else if (j) status = j.found.length ? tr("{0} Fund(e) in {1} Dokumenten", j.found.length, j.done) : tr("Keine Funde in {0} Dokumenten ({1} Dateien)", j.done, j.pages);
  const when = j && j.finished_at && !j.running ? `${fmtDate(j.finished_at)} ${fmtTime(j.finished_at)}` : "";
  return `<div class="section-title">${tr("Bestand prüfen")}</div><div class="group">
      <div class="cell"><span class="grow">${esc(status)}</span><span class="value">${esc(when)}</span></div>
      ${j && !j.running ? j.found.map((f) => `<a class="cell" href="${f.in_trash ? "#/papierkorb" : `#/dokument/${esc(f.id)}`}"><div class="grow"><div class="ellipsis">${esc(f.title || tr("Dokument"))}${f.in_trash ? ` (${tr("Papierkorb")})` : ""}</div>
        <div class="sub ellipsis">${esc(fmtDate(f.date))} · ${tr("Seite {0}", f.page)} · ${esc(f.signature)}</div></div>${icon("chev", "chev")}</a>`).join("") : ""}
      <button class="cell action" id="scanall" ${!st.enabled || (j && j.running) ? "disabled" : ""}>${tr("Alle Dokumente prüfen")}</button></div>
    <div class="section-foot">${st.enabled ? `${tr("Prüft alle Dokumente, die du sehen kannst, auch im Papierkorb.")} ${tr("Private Dokumente anderer Benutzer sind bei dieser Prüfung nicht dabei.")} ${tr("Funde werden nicht automatisch gelöscht.")}` : tr("Der Virenscan ist nicht eingeschaltet.")}${j && j.unreadable ? ` ${tr("{0} Datei(en) konnten nicht gelesen werden.", j.unreadable)}` : ""}${j && j.own_pending ? ` <span class="warn">${tr("{0} deiner privaten Dokumente wurden noch nie geprüft.", j.own_pending)}</span>` : ""}</div>`;
}

/** Zeichnet nur diesen Abschnitt neu, solange geprüft wird: Eingaben daneben und die Stelle auf der Seite bleiben */
function drawScanAll(st) {
  clearTimeout(drawScanAll.timer);
  const box = $("#scan");
  if (!box) return;
  box.innerHTML = scanAllSection(st);
  $("#scanall").onclick = (e) => busy(e.currentTarget, async () => {
    try { drawScanAll(await api("/api/virus-scan/all", { method: "POST" })); }
    catch (err) { if (err.status === 409) poll(); throw err; } // läuft schon, z. B. nach Zeitplan: deren Stand zeigen
  });
  const poll = async () => {
    if (location.hash !== "#/virenscan") return;
    try { drawScanAll(await api("/api/virus-scan/all")); }
    catch (e) { if (e.status !== 401) drawScanAll.timer = setTimeout(poll, 5000); } // kurz keine Verbindung
  };
  if (st.job && st.job.running) drawScanAll.timer = setTimeout(poll, 1000);
}

async function viewVirusScan() {
  setTabs("settings");
  if (!state.user.is_admin) {
    const st = await api("/api/virus-scan/all");
    render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Virenscan")}</div></div></div><main>
      <p class="section-foot">${tr("Neue Dokumente werden beim Erfassen mit ClamAV geprüft. Hier kannst du alle bestehenden Dokumente nachträglich prüfen lassen.")}${st.enabled && st.schedule.enabled ? ` ${tr("Automatische Prüfung: {0}.", describeTiming(st.schedule))}` : ""}</p>
      <div id="scan"></div></main>`);
    drawScanAll(st);
    return;
  }
  const [cfg, st] = await Promise.all([api("/api/virus-scan"), api("/api/virus-scan/all")]);
  const sw = (id, label, on) => `<div class="cell"><span class="grow">${label}</span><label class="switch"><input type="checkbox" id="${id}" ${on ? "checked" : ""}><span></span></label></div>`;
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Virenscan")}</div><button class="navbtn right" id="save">${tr("Sichern")}</button></div></div><main>
    <p class="section-foot">${tr("Neue Dokumente werden mit ClamAV geprüft, bevor sie gespeichert werden. Funde werden nicht gespeichert. Anzeigen, Suchen und Blättern bleiben unverändert schnell.")}</p>
    <div class="section-title"></div><div class="group">${sw("en", tr("Virenscan"), cfg.enabled)}</div>
    <div class="section-title">${tr("Prüfen beim")}</div><div class="group">
      ${sw("sa", tr("Erfassen in der App"), cfg.scan_app)}
      ${sw("ss", tr("Teilen vom iPhone"), cfg.scan_share)}
      ${sw("sm", tr("E-Mail-Import"), cfg.scan_mail)}</div>
    <div class="section-foot">${tr("Beim E-Mail-Import gilt: Ist ClamAV nicht erreichbar, wird nichts abgeholt. Die E-Mails bleiben ungelesen und werden beim nächsten Abruf geprüft. Aus Spam/Junk wird nur mit eingeschalteter Prüfung übernommen.")}</div>
    <div class="section-title">${tr("ClamAV-Dienst")}</div><div class="group">
      <div class="cell"><label for="ho">${tr("Server")}</label><input id="ho" autocapitalize="none" placeholder="${tr("z. B. 192.168.1.10")}" value="${esc(cfg.host)}"></div>
      <div class="cell"><label for="po">${tr("Port")}</label><input id="po" inputmode="numeric" value="${esc(cfg.port)}"></div>
      <button class="cell action" id="test">${tr("Verbindung testen")}</button></div>
    <div class="section-foot">${tr("In Unraid den Container „clamav/clamav“ installieren (Port 3310) und hier die Adresse des Unraid-Servers eintragen. Ist der Dienst nicht erreichbar, nimmt SlipSnap bei eingeschalteter Prüfung keine neuen Dokumente an.")}</div>
    <div id="scan"></div>
    <div class="section-title">${tr("Zeitplan")}</div><div class="group">
      ${sw("sen", tr("Automatisch prüfen"), cfg.schedule.enabled)}
      ${timingCells(cfg.schedule)}</div>
    <div class="section-foot">${tr("Prüft zur gewählten Zeit alle Dokumente, auch im Papierkorb. Private kann SlipSnap nur entschlüsseln, solange ihr Besitzer angemeldet ist, sonst folgen sie nach seiner nächsten Anmeldung. Bei einem Fund sehen Administratoren einen Hinweis über der Belegliste.")}</div>
    <div class="section-title">${tr("Immer aktiv")}</div><div class="group">
      <div class="cell stack"><div>${tr("PDFs entschärfen")}</div><div class="sub">${tr("JavaScript, automatische Aktionen, Programmstarts, eingebettete Dateien und Multimedia werden aus PDFs entfernt. PDFs ohne solche Inhalte bleiben unverändert, digitale Signaturen bleiben gültig.")}</div></div>
      <div class="cell stack"><div>${tr("Spam-Ordner")}</div><div class="sub">${tr("Aus Spam/Junk werden nur PDFs übernommen, nur mit Prüfung beim E-Mail-Import, mit dem Schlagwort „Spam“.")}</div></div></div></main>`);
  const body = () => ({ enabled: $("#en").checked, host: $("#ho").value.trim(), port: Number($("#po").value) || 3310,
    scan_app: $("#sa").checked, scan_share: $("#ss").checked, scan_mail: $("#sm").checked,
    schedule: readTiming(document) });
  wireTiming(document, true);
  $("#save").onclick = (e) => busy(e.currentTarget, async () => { await api("/api/virus-scan", { method: "POST", json: body() }); toast(tr("Gesichert")); viewVirusScan(); });
  $("#test").onclick = (e) => busy(e.currentTarget, async () => {
    const r = await api("/api/virus-scan/test", { method: "POST", json: body() });
    toast(r.ok ? tr("Funktioniert: {0}", r.version.split("/")[0]) : trMsg(r.error));
  });
  drawScanAll(st);
}

// ---------------------------------------------------------------- Teilen vom iPhone (Kurzbefehl)
async function viewShareSetup(token = null) {
  setTabs("settings");
  const st = await api("/api/upload-token");
  const url = `${location.origin}/api/inbox`;
  const step = (n, html) => `<div class="cell"><span class="badge-ico bg-gray step">${n}</span><div class="grow">${html}</div></div>`;
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Vom iPhone teilen")}</div><span class="navbtn"></span></div></div><main>
    <p class="section-foot">${tr("Am iPhone kann eine Web-App nicht direkt im Teilen-Menü erscheinen. Mit einem Kurzbefehl schickst du Fotos und PDFs (z.&nbsp;B. aus Mail oder der Banking-App) trotzdem mit einem Tipp an SlipSnap. Unter Android erscheint SlipSnap direkt im Teilen-Menü.")}</p>
    <div class="section-title">${tr("Dein Upload-Schlüssel")}</div><div class="group">
      ${token ? `<div class="cell"><div class="grow"><div class="code small" id="tok">${esc(token)}</div><div class="sub">${tr("Nur jetzt sichtbar. Kopiere ihn in den Kurzbefehl.")}</div></div></div>
        <button class="cell action" id="cpt">${tr("Schlüssel kopieren")}</button>`
        : `<div class="cell"><span class="grow">${st.exists ? tr("Vorhanden") : tr("Noch keiner")}</span>${st.exists ? `<span class="value">${tr("seit {0}", esc(fmtDate(st.created_at)))}</span>` : ""}</div>`}
      <button class="cell action" id="new">${st.exists ? tr("Neuen Schlüssel erzeugen") : tr("Schlüssel erzeugen")}</button>
      ${st.exists && !token ? `<button class="cell destructive" id="del">${tr("Schlüssel löschen")}</button>` : ""}</div>
    <div class="section-foot">${tr("Wer den Schlüssel hat, kann Dokumente in deinem Namen hochladen, aber keine ansehen. Ein neuer Schlüssel macht den alten ungültig.")}</div>
    <div class="section-title">${tr("Kurzbefehl einrichten (einmalig)")}</div><div class="group">
      ${step(1, tr("App <b>Kurzbefehle</b> öffnen → <b>+</b> (neuer Kurzbefehl)."))}
      ${step(2, tr("Unten auf <b>ⓘ</b> → <b>Im Share-Sheet anzeigen</b> einschalten. Oben bei „Empfängt“: <b>Bilder</b>, <b>PDFs</b> und <b>Dateien</b>."))}
      ${step(3, `${tr("Aktion <b>Inhalte von URL abrufen</b> hinzufügen. URL:")}<div class="code small sel">${esc(url)}</div>${tr("Im URL-Feld darf nur diese Adresse stehen, keine Variable. Für „Nur für mich“ statt „Für alle“ an die URL <b>?visibility=private</b> anhängen.")}`)}
      ${step(4, tr("Bei der Aktion auf den Pfeil neben „abrufen“ tippen: Methode <b>POST</b>. Bei Header <b>neue Überschrift hinzufügen</b>: Schlüssel <b>Authorization</b>, Wert <b>Bearer </b> + dein Upload-Schlüssel (mit Leerzeichen dazwischen)."))}
      ${step(5, tr("Haupttext anfordern: <b>Formular</b>. <b>neues Feld hinzufügen</b> → Typ <b>Datei</b>, Schlüssel <b>files</b>, Wert <b>Kurzbefehleingabe</b>."))}
      ${step(6, tr("Optional: Aktion <b>Mitteilung anzeigen</b> mit „In SlipSnap gesichert“. Kurzbefehl z.&nbsp;B. „An SlipSnap“ nennen."))}
    </div>
    <div class="section-foot">${tr("Danach im Teilen-Menü einer Datei „An SlipSnap“ wählen. Funktioniert im Heimnetz. Die Texterkennung läuft wie beim Erfassen automatisch.")}</div>
    <div class="stack-gap"><p></p><button class="btn secondary" id="cpu">${tr("URL kopieren")}</button></div></main>`);
  const copy = async (text) => { try { await navigator.clipboard.writeText(text); toast(tr("Kopiert")); } catch { toast(tr("Kopieren nicht möglich")); } };
  $("#cpu").onclick = () => copy(url);
  const cpt = $("#cpt"); if (cpt) cpt.onclick = () => copy(token);
  $("#new").onclick = (e) => busy(e.currentTarget, async () => { const r = await api("/api/upload-token", { method: "POST" }); viewShareSetup(r.token); });
  const del = $("#del");
  if (del) del.onclick = async () => {
    if (del.dataset.confirm !== "1") { del.dataset.confirm = "1"; del.textContent = tr("Wirklich löschen?"); return; }
    try { await api("/api/upload-token", { method: "DELETE" }); viewShareSetup(); } catch (e) { toast(e.message); }
  };
}

// Upload-Schlüssel wurde aus Sicherheitsgründen widerrufen: Kurzbefehl muss neu eingerichtet werden
function tokenRevoked(r) {
  if (r && r.upload_token_revoked) toast(tr("Upload-Schlüssel für den Kurzbefehl wurde ungültig – bitte unter „Teilen vom iPhone“ neu einrichten"));
}

async function viewPasskeys() {
  setTabs("settings");
  const data = await api("/api/passkeys");
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Passkeys")}</div><span class="navbtn"></span></div></div><main>
    <div class="section-title">${tr("Deine Passkeys")}</div><div class="group">${data.passkeys.map((p) => `
      <div class="cell"><div class="grow"><div>${esc(p.name)}</div><div class="sub">${tr("Erstellt {0}", esc(fmtDate(p.created_at)))}${p.last_used_at ? ` · ${tr("zuletzt {0}|Passkey", esc(fmtDate(p.last_used_at)))}` : ""}${p.prf ? "" : ` · ${tr("mit Passphrase")}`}</div></div>
      ${data.passkeys.length > 1 ? `<button class="navbtn right" data-del="${esc(p.id)}">${tr("Entfernen")}</button>` : ""}</div>`).join("")}</div>
    <div class="section-foot">${tr("Füge für jedes Gerät (z.&nbsp;B. iPad) einen eigenen Passkey hinzu. Passkeys im iCloud-Schlüsselbund oder Google Passwortmanager werden automatisch auf deine anderen Geräte übertragen.")}</div>
    <div class="stack-gap"><p></p><button class="btn" id="add">${icon("plus")} ${tr("Passkey hinzufügen")}</button></div></main>`);
  $("#add").onclick = (e) => busy(e.currentTarget, async () => {
    await registerPasskey(addPasskey);
    toast(tr("Passkey hinzugefügt"));
    if (location.hash === "#/passkeys") viewPasskeys();
  });
  $$("[data-del]").forEach((b) => (b.onclick = () => busy(b, async () => { const r = await api(`/api/passkeys/${b.dataset.del}`, { method: "DELETE" }); tokenRevoked(r); viewPasskeys(); })));
}

async function viewUsers() {
  setTabs("settings");
  const { users } = await api("/api/users");
  const statusText = (u) => u.status === "invited" ? tr("Eingeladen") : u.status === "disabled" ? tr("Gesperrt") : u.is_admin ? tr("Administrator") : tr("Aktiv");
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Benutzer")}</div>
    <button class="navbtn right" id="add" aria-label="${tr("Benutzer hinzufügen")}">${icon("plus")}</button></div></div><main>
    <div class="section-title">${tr("Familie")}</div><div class="group">${users.map((u) => `
      <button class="cell indent" data-u="${u.id}"><span class="badge-ico ${u.status === "active" ? "bg-orange" : "bg-gray"}">${icon("person")}</span>
      <div class="grow"><div>${u.id === state.user.id ? tr("{0} (du)", esc(u.display_name)) : esc(u.display_name)}</div><div class="sub">${esc(u.username)} · ${statusText(u)}</div></div>${icon("chev", "chev")}</button>`).join("")}</div>
    <div class="section-foot">${tr("Neue Benutzer erhalten einen Einladungslink. Damit erstellen sie auf ihrem Handy ihren eigenen Passkey.")}</div></main>`);
  $("#add").onclick = () => newUserSheet();
  $$("[data-u]").forEach((b) => (b.onclick = () => userSheet(users.find((u) => u.id === +b.dataset.u))));
}

function newUserSheet() {
  openSheet(`${sheetNav(tr("Neuer Benutzer"), tr("Abbrechen"), `<button class="navbtn right" id="ok">${tr("Einladen")}</button>`)}<main>
    <div class="section-title"></div><div class="group">
      <div class="cell"><label for="dn">${tr("Name")}</label><input id="dn" placeholder="Anna"></div>
      <div class="cell"><label for="un">${tr("Benutzername")}</label><input id="un" autocapitalize="none" placeholder="anna"></div>
      <div class="cell"><span class="grow">${tr("Administrator")}</span><label class="switch"><input type="checkbox" id="adm"><span></span></label></div>
    </div></main>`, (el, close) => {
    $("#dn", el).oninput = () => { if (!$("#un", el).dataset.t) $("#un", el).value = $("#dn", el).value.toLowerCase().replace(/[^a-z0-9._-]/g, ""); };
    $("#un", el).oninput = () => ($("#un", el).dataset.t = "1");
    $("#ok", el).onclick = (e) => busy(e.currentTarget, async () => {
      const r = await api("/api/users", { method: "POST", json: { display_name: $("#dn", el).value.trim(), username: $("#un", el).value.trim(), is_admin: $("#adm", el).checked } });
      close(); inviteSheet(r.invite_url, r.invite_days); viewUsers();
    });
  });
}

function inviteSheet(url, days) {
  openSheet(`${sheetNav(tr("Einladung"), tr("Fertig"))}<main>
    <p class="section-foot">${tr("Schicke diesen Link an das Familienmitglied. Er ist {0} Tage gültig und funktioniert nur einmal. Öffnen im Heimnetz auf dem eigenen Handy.", days)}</p>
    <div class="section-title">${tr("Link")}</div><div class="group"><div class="cell sub ellipsis">${esc(url)}</div></div>
    <div class="stack-gap"><p></p><button class="btn" id="sh">${icon("share")} ${tr("Teilen")}</button><button class="btn secondary" id="cp">${tr("Kopieren")}</button></div></main>`, (el) => {
    $("#sh", el).onclick = async () => { try { if (navigator.share) await navigator.share({ title: tr("Einladung zu SlipSnap"), url }); else { await navigator.clipboard.writeText(url); toast(tr("Kopiert")); } } catch (e) { /* */ } };
    $("#cp", el).onclick = async () => { try { await navigator.clipboard.writeText(url); toast(tr("Kopiert")); } catch { toast(tr("Kopieren nicht möglich")); } };
  });
}

function userSheet(u) {
  const me = u.id === state.user.id;
  openSheet(`${sheetNav(u.display_name, tr("Fertig"))}<main>
    <div class="section-title"></div><div class="group">
      <div class="cell"><span class="grow">${tr("Benutzername")}</span><span class="value">${esc(u.username)}</span></div>
      ${u.status === "invited" ? `<div class="cell"><span class="grow">${tr("Passkeys")}</span><span class="value">${u.passkeys}</span></div>`
        : `<button class="cell" id="pks"><span class="grow">${tr("Passkeys")}</span><span class="value">${u.passkeys}</span>${icon("chev", "chev")}</button>`}
      <div class="cell"><span class="grow">${tr("Administrator")}</span><label class="switch"><input type="checkbox" id="adm" ${u.is_admin ? "checked" : ""}><span></span></label></div>
    </div>
    ${u.status === "invited" ? `<div class="section-title"></div><div class="group"><button class="cell action" id="inv">${tr("Neuen Einladungslink erstellen")}</button></div>` : ""}
    ${!me && u.status !== "invited" ? `<div class="section-title"></div><div class="group"><button class="cell action" id="dis">${u.status === "disabled" ? tr("Entsperren") : tr("Sperren")}</button></div>` : ""}
    ${!me ? `<div class="section-title"></div><div class="group"><button class="cell destructive" id="del">${tr("Benutzer löschen")}</button></div>
    <div class="section-foot">${tr("Beim Löschen werden die privaten Dokumente dieses Benutzers endgültig gelöscht. Dokumente „für alle“ bleiben erhalten und gehören dann dir.")}</div>` : ""}
    </main>`, (el, close) => {
    $("#adm", el).onchange = async (e) => { try { await api(`/api/users/${u.id}`, { method: "PATCH", json: { is_admin: e.target.checked } }); viewUsers(); } catch (err) { e.target.checked = !e.target.checked; toast(err.message); } };
    const pks = $("#pks", el); if (pks) pks.onclick = () => { close(); userPasskeysSheet(u); };
    const inv = $("#inv", el); if (inv) inv.onclick = async () => { try { const r = await api(`/api/users/${u.id}/invite`, { method: "POST" }); close(); inviteSheet(r.invite_url, r.invite_days); } catch (e) { toast(e.message); } };
    const dis = $("#dis", el); if (dis) dis.onclick = async () => { try { await api(`/api/users/${u.id}`, { method: "PATCH", json: { disabled: u.status !== "disabled" } }); close(); viewUsers(); } catch (e) { toast(e.message); } };
    const del = $("#del", el); if (del) del.onclick = async () => {
      if (del.dataset.confirm !== "1") { del.dataset.confirm = "1"; del.textContent = tr("Wirklich löschen?"); return; }
      try { const r = await api(`/api/users/${u.id}`, { method: "DELETE" }); close(); toast(tr("Gelöscht ({0} private Dokumente)", r.deleted_private_documents)); viewUsers(); } catch (e) { toast(e.message); }
    };
  });
}


async function userPasskeysSheet(u) {
  const me = u.id === state.user.id;
  let data;
  try { data = await api(`/api/users/${u.id}/passkeys`); } catch (e) { toast(e.message); return; }
  const n = data.passkeys.length;
  const foot = me
    ? tr("Deinen letzten Passkey kannst du hier nicht entfernen.")
    : `${tr("Entfernte Passkeys funktionieren sofort nicht mehr, {0} wird auf allen Geräten abgemeldet. Private Dokumente bleiben verschlüsselt erhalten – auch du kannst sie nicht öffnen.", esc(u.display_name))} `
      + (data.has_recovery
        ? tr("Ohne Passkey meldet sich {0} mit dem Wiederherstellungsschlüssel an und legt einen neuen Passkey an.", esc(u.display_name))
        : tr("Achtung: {0} hat keinen Wiederherstellungsschlüssel. Ohne Passkey sind die privaten Dokumente nicht mehr erreichbar.", esc(u.display_name)));
  openSheet(`${sheetNav(tr("Passkeys von {0}", u.display_name), tr("Fertig"))}<main>
    <div class="section-title"></div><div class="group">${n ? data.passkeys.map((p) => `
      <div class="cell"><div class="grow"><div>${esc(p.name)}</div><div class="sub">${tr("Erstellt {0}", esc(fmtDate(p.created_at)))}${p.last_used_at ? ` · ${tr("zuletzt {0}|Passkey", esc(fmtDate(p.last_used_at)))}` : ""}</div></div>
      ${me && n <= 1 ? "" : `<button class="navbtn right destructive-text" data-del="${esc(p.id)}">${tr("Entfernen")}</button>`}</div>`).join("")
      : `<div class="cell sub">${tr("Keine Passkeys")}</div>`}</div>
    <div class="section-foot">${foot}</div></main>`, (el, close) => {
    $$("[data-del]", el).forEach((b) => (b.onclick = async () => {
      if (b.dataset.confirm !== "1") { b.dataset.confirm = "1"; b.textContent = tr("Wirklich?"); return; }
      try {
        const r = await api(`/api/users/${u.id}/passkeys/${b.dataset.del}`, { method: "DELETE" });
        toast(r.remaining ? tr("Passkey entfernt") : tr("Letzter Passkey von {0} entfernt", u.display_name));
        close(); userPasskeysSheet({ ...u, passkeys: r.remaining }); viewUsers();
      } catch (e) { toast(e.message); }
    }));
  });
}

// ---------------------------------------------------------------- Dateien teilen / herunterladen
// Als Home-Bildschirm-App gibt es keine Zurück-Taste: Downloads dürfen die App nicht verlassen.
function fileNameFrom(res, fallback) {
  const cd = res.headers.get("content-disposition") || "";
  const star = cd.match(/filename\*=UTF-8''([^;]+)/i);
  if (star) { try { return decodeURIComponent(star[1]); } catch { /* */ } }
  const plain = cd.match(/filename="?([^";]+)"?/i);
  return plain ? plain[1] : fallback;
}

async function fetchFile(url) {
  const res = await request(url, { credentials: "same-origin" }, 1800000); // ein großer Export darf dauern
  if (res.status === 401) throw loginNeeded();
  if (!res.ok) {
    let msg = tr("Fehler {0}", res.status);
    try { const j = await res.json(); if (typeof j.detail === "string") msg = trMsg(j.detail); } catch { /* */ }
    throw new Error(msg);
  }
  // Eine ZIP entsteht erst beim Laden: Der Abbruch kann auch am Server liegen, nicht nur am WLAN
  const blob = await res.blob().catch(() => { throw new Error(tr("Der Download wurde unterbrochen. Bitte nochmals versuchen.")); });
  return new File([blob], fileNameFrom(res, url.split("/").pop().split("?")[0]), { type: blob.type || "application/octet-stream" });
}

const touch = () => matchMedia("(pointer: coarse)").matches;

function saveFile(file) {
  // Desktop: direkt herunterladen. Handy/Tablet: Blatt mit „In Dateien sichern“ und „Herunterladen“,
  // weil iOS/Android einen Download nur nach einem eigenen Tippen zuverlässig erlauben.
  if (touch()) return offerFile(file, false, true);
  const url = URL.createObjectURL(file);
  const a = document.createElement("a");
  a.href = url; a.download = file.name; a.classList.add("hidden");
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
  toast(tr("{0} gespeichert", file.name));
}

/** Fertige Datei anbieten. „Herunterladen“ steht immer da: canShare sagt in Chrome und Edge auch bei ZIP und Backup ja,
 *  das Teilen selbst lehnen sie dann ab. Am Mac und unter Windows ist es dort deshalb der Hauptknopf. */
function offerFile(file, print, save = false) {
  const canShare = !!(navigator.canShare && navigator.canShare({ files: [file] }));
  const url = URL.createObjectURL(file), pdf = file.type === "application/pdf";
  const size = file.size > 1048576 ? `${fmtNum(file.size / 1048576, 1)} MB` : `${Math.max(1, Math.round(file.size / 1024))} KB`;
  const share = canShare ? `<button class="btn" id="fshare">${icon(save ? "download" : "share")} ${save ? tr("In Dateien sichern") : print ? tr("Teilen / Sichern / Drucken") : tr("Teilen / Sichern")}</button>` : "";
  const open = print && !canShare ? `<button class="btn" id="fopen">${icon("printer")} ${tr("Öffnen und drucken")}</button>` : "";
  const load = `<a class="btn" id="fdl" href="${url}" download="${esc(file.name)}">${icon("download")} ${tr("Herunterladen")}</a>`;
  const buttons = (touch() || pdf ? [share, open, load] : [load, share]).filter(Boolean);
  const close = openSheet(`${sheetNav(tr("Datei bereit"), tr("Fertig"))}<main>
    <div class="section-title"></div><div class="group"><div class="cell"><span class="badge-ico bg-gray">${icon(pdf ? "pdf" : "archive")}</span>
      <div class="grow"><div class="ellipsis">${esc(file.name)}</div><div class="sub">${esc(size)}</div></div></div></div>
    <div class="section-foot">${canShare && touch() ? (save ? tr("„In Dateien sichern“ öffnet das Teilen-Menü – dort „In Dateien sichern“ wählen.") : print ? tr("Im Teilen-Menü: „In Dateien sichern“, „Drucken“ oder an eine App senden.") : tr("Im Teilen-Menü: „In Dateien sichern“ oder an eine App senden.")) : ""}</div>
    <div class="stack-gap"><p></p>${buttons.map((b, i) => (i ? b.replace('class="btn"', 'class="btn secondary"') : b)).join("")}</div></main>`, (el) => {
    const sh = $("#fshare", el);
    if (sh) sh.onclick = async () => {
      try { await navigator.share({ files: [file], title: file.name }); }
      catch (e) { if (e.name !== "AbortError") toast(tr("Teilen ist mit dieser Datei hier nicht möglich. Bitte „Herunterladen“ verwenden.")); }
    };
    const op = $("#fopen", el);
    if (op) op.onclick = () => window.open(url, "_blank", "noopener");
    onSheetGone(el, () => setTimeout(() => URL.revokeObjectURL(url), 60000));
  });
  return close;
}

document.addEventListener("click", (e) => {
  const a = e.target.closest("a[data-file]");
  if (!a) return;
  e.preventDefault();
  // Mit der Maus: gleich in einem neuen Tab, dort druckt der Browser. Das Teilen-Menü am Mac und unter Windows kann das nicht
  if (a.dataset.file === "print" && !touch()) return window.open(a.href, "_blank", "noopener");
  if (a.dataset.busy) return;
  a.dataset.busy = "1";
  a.classList.add("loading");
  toast(a.id === "dl" ? tr("Backup wird erstellt…") : a.dataset.file === "save" ? tr("PDF wird erstellt…") : tr("Datei wird vorbereitet…"));
  fetchFile(a.getAttribute("href"))
    .then((f) => (a.dataset.file === "save" ? saveFile(f) : offerFile(f, a.dataset.file === "print")))
    .catch((err) => toast(err.message))
    .finally(() => { delete a.dataset.busy; a.classList.remove("loading"); });
});

// ---------------------------------------------------------------- Backup
const fmtSize = (n) => n > 1048576 ? `${fmtNum(n / 1048576, 1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`;
const fmtDateTime = (iso) => iso ? `${fmtDate(iso)} ${iso.slice(11, 16)}` : "";
const TARGET_HELP = {
  onedrive: () => tr("Im <b>Azure-Portal</b> (portal.azure.com) → „App-Registrierungen“ → „Neue Registrierung“. Unterstützte Kontotypen: „Beliebiger Entra ID-Mandant + persönliche Microsoft-Konten“, nicht „Nur persönliche Konten“. Umleitungs-URI: Plattform „Web“ mit der Adresse unten. Danach unter „Zertifikate &amp; Geheimnisse“ einen geheimen Clientschlüssel erstellen. Berechtigungen: Files.ReadWrite.AppFolder, User.Read, offline_access."),
  gdrive: () => tr("In der <b>Google Cloud Console</b> (console.cloud.google.com) ein Projekt anlegen, „Google Drive API“ aktivieren, den OAuth-Zustimmungsbildschirm einrichten (Bereich …/auth/drive.file) und unter „Anmeldedaten“ eine OAuth-Client-ID vom Typ „Webanwendung“ mit der Weiterleitungs-URI unten erstellen."),
};

function backupPassphraseSheet(onDone) {
  openSheet(`${sheetNav(tr("Backup-Passphrase"))}<main>
    <p class="section-foot">${tr("Backups werden mit dieser Passphrase verschlüsselt (AES-256). Ohne sie lässt sich ein Backup nicht wiederherstellen – auch nicht von uns. Bewahre sie getrennt vom Backup auf, z.&nbsp;B. im Passwort-Manager.")}</p>
    <div class="section-title">${tr("Passphrase (mind. 12 Zeichen)")}</div>
    <div class="group"><div class="cell"><input id="b1" class="left" type="password" autocomplete="new-password" placeholder="${tr("Passphrase")}"></div>
    <div class="cell"><input id="b2" class="left" type="password" autocomplete="new-password" placeholder="${tr("Wiederholen")}"></div></div>
    <div class="section-foot">${tr("Ändern wirkt nur auf neue Backups. Ältere Backups brauchen weiterhin ihre alte Passphrase.")}</div>
    <div class="stack-gap"><p></p><button class="btn" id="bok">${tr("Festlegen")}</button></div></main>`, (el, close) => {
    $("#bok", el).onclick = (e) => busy(e.currentTarget, async () => {
      const a = $("#b1", el).value, b = $("#b2", el).value;
      if (a.length < 12) throw new Error(tr("Mindestens 12 Zeichen"));
      if (a !== b) throw new Error(tr("Die Eingaben stimmen nicht überein"));
      await api("/api/backup/passphrase", { method: "POST", json: { passphrase: a } });
      close(); toast(tr("Passphrase gespeichert")); onDone();
    });
  });
}

function restoreSheet({ file = null, target = null, fresh = false, onDone }) {
  openSheet(`${sheetNav(tr("Wiederherstellen"))}<main>
    <p class="section-foot">${fresh ? tr("Spielt ein SlipSnap-Backup auf diese neue Installation ein. Danach meldest du dich mit deinem bisherigen Passkey an.")
      : tr("<b>Achtung:</b> Alle aktuellen Daten werden durch den Stand des Backups ersetzt. Die bisherigen Daten werden vorher auf dem Server zur Seite gelegt. Danach müssen sich alle neu anmelden.")}</p>
    ${file ? `<div class="section-title">${tr("Backup")}</div><div class="group"><div class="cell sub ellipsis">${esc(file.name)}</div></div>`
      : `<div class="section-title">${tr("Backup-Datei")}</div><div class="group"><div class="cell"><input id="rf" type="file" accept=".slipsnap,application/octet-stream" class="left"></div></div>`}
    <div class="section-title">${tr("Backup-Passphrase")}</div><div class="group"><div class="cell"><input id="rp" class="left" type="password" autocomplete="off" placeholder="${tr("Passphrase")}"></div></div>
    <div class="stack-gap"><p></p><button class="btn ${fresh ? "" : "danger"}" id="rok">${tr("Wiederherstellen")}</button></div></main>`, (el, close) => {
    $("#rok", el).onclick = (e) => busy(e.currentTarget, async () => {
      const pass = $("#rp", el).value;
      if (!pass) throw new Error(tr("Bitte die Passphrase eingeben"));
      if (target) {
        await api(`/api/backup/targets/${target}/restore`, { method: "POST", json: { file_id: file.id, passphrase: pass }, allow401: true });
      } else {
        const f = $("#rf", el).files[0];
        if (!f) throw new Error(tr("Bitte eine Backup-Datei wählen"));
        const form = new FormData(); form.append("file", f); form.append("passphrase", pass);
        await api("/api/backup/restore", { method: "POST", form, allow401: true });
      }
      close();
      toast(tr("Wiederhergestellt – bitte neu anmelden"));
      onDone && onDone();
      state.user = null; state.docs = null; state.categories = null; state.favs = null;
      await refreshStatus(); location.hash = "#/"; route();
    });
  });
}

function viewRestoreFresh() {
  setTabs(null);
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/">${icon("back")} ${tr("Zurück")}</a><div class="title-inline">${tr("Backup einspielen")}</div><span class="navbtn"></span></div></div>
    <main>${hero(tr("Stelle SlipSnap aus einem verschlüsselten Backup wieder her – z. B. aus iCloud Drive, OneDrive oder Google Drive."))}
    <div class="stack-gap"><button class="btn" id="go">${icon("folder")} ${tr("Backup-Datei wählen")}</button></div></main>`);
  $("#go").onclick = () => restoreSheet({ fresh: true });
}

const LAN_HELP = {
  smb: () => tr("Freigabe auf einem NAS oder Windows-PC. Der Benutzer braucht Schreibrechte. SlipSnap legt nur Dateien „SlipSnap-Backup-…“ an und löscht nur solche."),
  sftp: () => tr("Ein SSH-Server, z. B. ein NAS. Anmeldung mit Passwort oder privatem Schlüssel (Ed25519, ECDSA oder RSA ohne Passphrase). Der Host-Schlüssel wird beim ersten Verbinden gemerkt."),
  folder: () => tr("Für NFS: Die Freigabe in Unraid einbinden (Plugin „Unassigned Devices“) und im Container-Template als Pfad, z. B. /backup, zuordnen. Hier dann diesen Pfad eintragen."),
};
const WEEKDAYS = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"];

function describeTiming(s) {
  const h = `${String(s.hour).padStart(2, "0")}:00`;
  return s.freq === "weekly" ? tr("jeden {0} um {1}", tr(WEEKDAYS[s.weekday]), h)
    : s.freq === "monthly" ? tr("am {0}. jedes Monats um {1}", s.day, h) : tr("täglich um {0}", h);
}

function describeSchedule(s) {
  return s && s.enabled ? tr("{0} · {1} behalten", describeTiming(s), s.keep) : tr("Kein Zeitplan");
}

/** Felder für den Termin, unter einem Schalter #sen (Backup und Virenscan) */
function timingCells(s) {
  const opt = (v, label, cur) => `<option value="${v}" ${v === cur ? "selected" : ""}>${label}</option>`;
  const hours = Array.from({ length: 24 }, (_, h) => opt(h, `${String(h).padStart(2, "0")}:00`, s.hour)).join("");
  const days = Array.from({ length: 28 }, (_, i) => opt(i + 1, tr("{0}.|Tag im Monat", i + 1), s.day)).join("");
  return `<div class="cell" id="rf"><label for="sf">${tr("Häufigkeit")}</label><select id="sf">${opt("daily", tr("Täglich"), s.freq)}${opt("weekly", tr("Wöchentlich"), s.freq)}${opt("monthly", tr("Monatlich"), s.freq)}</select></div>
      <div class="cell" id="rw"><label for="sw">${tr("Wochentag")}</label><select id="sw">${WEEKDAYS.map((_, i) => opt(i, tr(WEEKDAYS[i]), s.weekday)).join("")}</select></div>
      <div class="cell" id="rd"><label for="sd">${tr("Tag im Monat")}</label><select id="sd">${days}</select></div>
      <div class="cell" id="rh"><label for="sh">${tr("Uhrzeit")}</label><select id="sh">${hours}</select></div>`;
}

/** Zeigt nur die Felder, die zur Häufigkeit passen; mit fold keine, solange der Schalter aus ist */
function wireTiming(el, fold) {
  const sync = () => {
    const on = !fold || $("#sen", el).checked, freq = $("#sf", el).value;
    for (const [id, show] of [["#rf", on], ["#rw", on && freq === "weekly"], ["#rd", on && freq === "monthly"], ["#rh", on]])
      $(id, el).style.display = show ? "" : "none";
  };
  $("#sen", el).onchange = $("#sf", el).onchange = sync; sync();
}

const readTiming = (el) => ({ enabled: $("#sen", el).checked, freq: $("#sf", el).value, weekday: +$("#sw", el).value,
  day: +$("#sd", el).value, hour: +$("#sh", el).value });

function lanSetupSheet(pid, t, onDone) {
  const val = (f) => (t.settings && t.settings[f.name] != null ? t.settings[f.name] : "");
  const isSecret = (f) => f.type === "password" || !!f.secret;
  const isSet = (f) => !!(t.secrets_set && t.secrets_set[f.name]);
  const field = (f) => f.type === "textarea"
    ? `<div class="cell stack"><label for="f-${f.name}" class="sub">${esc(trMsg(f.label))}</label><textarea id="f-${f.name}" autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="${esc(isSecret(f) && isSet(f) ? tr("gespeichert – leer lassen = unverändert") : (trMsg(f.placeholder) || ""))}">${isSecret(f) ? "" : esc(val(f))}</textarea></div>`
    : `<div class="cell"><label for="f-${f.name}">${esc(trMsg(f.label))}</label><input id="f-${f.name}" ${f.type === "password" ? 'type="password"' : f.type === "number" ? 'inputmode="numeric"' : ""} autocomplete="off" autocapitalize="none" spellcheck="false"
        placeholder="${esc(isSecret(f) && isSet(f) ? tr("unverändert") : ((trMsg(f.placeholder) || "") + (f.required ? "" : " (optional)")).trim())}" value="${isSecret(f) ? "" : esc(val(f))}"></div>`;
  openSheet(`${sheetNav(`${trMsg(t.name)}`, tr("Abbrechen"), `<button class="navbtn right" id="ok">${tr("Sichern")}</button>`)}<main>
    <p class="section-foot">${esc(LAN_HELP[pid] ? LAN_HELP[pid]() : "")}</p>
    <div class="section-title">${tr("Verbindung")}</div><div class="group">${t.fields.map(field).join("")}</div>
    <div class="section-foot">${tr("Zugangsdaten werden verschlüsselt auf deinem Server gespeichert. Nach dem Sichern prüft SlipSnap die Verbindung mit einer Testdatei.")}${t.host_key ? `<br>${tr("Gemerkter Host-Schlüssel: {0}", esc(t.host_key))}` : ""}</div></main>`, (el, close) => {
    $("#ok", el).onclick = (e) => busy(e.currentTarget, async () => {
      const body = {};
      t.fields.forEach((f) => { body[f.name] = $(`#f-${f.name}`, el).value; });
      await api(`/api/backup/targets/${pid}/settings`, { method: "POST", json: body });
      close(); onDone();
      try {
        const r = await api(`/api/backup/targets/${pid}/test`, { method: "POST" });
        toast(r.host_key ? tr("Verbindung OK · Host-Schlüssel {0}…", r.host_key.slice(0, 20)) : tr("Verbindung OK"));
      } catch (err) { toast(err.message); }
      onDone();
    });
  });
}

function scheduleSheet(pid, name, s, onDone) {
  const opt = (v, label, cur) => `<option value="${v}" ${v === cur ? "selected" : ""}>${label}</option>`;
  const keeps = [1, 2, 3, 5, 7, 10, 14, 30, 60, 90, 365];
  if (!keeps.includes(s.keep)) keeps.push(s.keep);
  openSheet(`${sheetNav(tr("Zeitplan · {0}", name), tr("Abbrechen"), `<button class="navbtn right" id="ok">${tr("Sichern")}</button>`)}<main>
    <div class="section-title"></div><div class="group">
      <div class="cell"><span class="grow">${tr("Automatisch sichern")}</span><label class="switch"><input type="checkbox" id="sen" ${s.enabled ? "checked" : ""}><span></span></label></div>
      ${timingCells(s)}</div>
    <div class="section-title">${tr("Aufbewahrung")}</div><div class="group">
      <div class="cell"><label for="sk">${tr("Behalten")}</label><select id="sk">${keeps.sort((a, b) => a - b).map((k) => opt(k, String(k), s.keep)).join("")}</select><span class="value">${tr("Backups")}</span></div></div>
    <div class="section-foot">${tr("Nach jedem Backup löscht SlipSnap an diesem Ziel die ältesten SlipSnap-Backups, bis nur noch so viele übrig sind. Andere Dateien bleiben unberührt.")}</div></main>`, (el, close) => {
    wireTiming(el);
    $("#ok", el).onclick = (e) => busy(e.currentTarget, async () => {
      await api(`/api/backup/targets/${pid}/schedule`, { method: "POST", json: { ...readTiming(el), keep: +$("#sk", el).value } });
      close(); toast(tr("Gespeichert")); onDone();
    });
  });
}

function targetSetupSheet(pid, t, redirect, onDone) {
  openSheet(`${sheetNav(tr("{0} einrichten", trMsg(t.name)), tr("Abbrechen"), `<button class="navbtn right" id="ok">${tr("Sichern")}</button>`)}<main>
    <p class="section-foot">${TARGET_HELP[pid]()}</p>
    <div class="section-title">${tr("Weiterleitungs-URI")}</div><div class="group"><button class="cell sub wrap" id="cpy">${esc(redirect)}</button></div>
    <div class="section-foot">${tr("Antippen zum Kopieren. Die Adresse muss exakt so eingetragen werden.")}</div>
    <div class="section-title">${tr("Zugangsdaten der App")}</div><div class="group">
      <div class="cell"><input id="cid" class="left" autocomplete="off" autocapitalize="none" placeholder="${tr("Client-ID (Anwendungs-ID)")}"></div>
      <div class="cell"><input id="sec" class="left" type="password" autocomplete="off" placeholder="${tr("Geheimer Clientschlüssel")}"></div></div>
    <div class="section-foot">${tr("Wird verschlüsselt auf deinem Server gespeichert.")}</div></main>`, (el, close) => {
    $("#cpy", el).onclick = async () => { try { await navigator.clipboard.writeText(redirect); toast(tr("Kopiert")); } catch { toast(tr("Kopieren nicht möglich")); } };
    $("#ok", el).onclick = (e) => busy(e.currentTarget, async () => {
      await api(`/api/backup/targets/${pid}/config`, { method: "POST", json: { client_id: $("#cid", el).value.trim(), client_secret: $("#sec", el).value.trim() } });
      close(); toast(tr("Gespeichert")); onDone();
    });
  });
}

async function targetFilesSheet(pid, t) {
  const { files } = await api(`/api/backup/targets/${pid}/files`, { wait: 120000 });
  openSheet(`${sheetNav(tr("Backups in {0}", trMsg(t.name)), tr("Fertig"))}<main>
    <div class="section-title"></div><div class="group">${files.length ? files.map((f, i) => `
      <button class="cell" data-i="${i}"><div class="grow"><div class="ellipsis">${esc(f.name.replace("SlipSnap-Backup-", "").replace(".slipsnap", "").replace("_", " "))}</div>
      <div class="sub">${fmtSize(f.size)}</div></div>${icon("chev", "chev")}</button>`).join("") : `<div class="cell sub">${tr("Noch keine Backups vorhanden")}</div>`}</div>
    <div class="section-foot">${tr("Zum Wiederherstellen ein Backup antippen.")}</div></main>`, (el, close) => {
    $$("[data-i]", el).forEach((b) => (b.onclick = () => { close(); restoreSheet({ file: files[+b.dataset.i], target: pid }); }));
  });
}

async function viewBackup(params) {
  setTabs("settings");
  if (params && (params.get("verbunden") || params.get("fehler"))) {
    toast(params.get("verbunden") ? tr("Verbunden") : tr("Nicht verbunden: {0}", trMsg(params.get("fehler"))));
    history.replaceState(null, "", "#/backup");
  }
  const st = await api("/api/backup/status");
  const last = st.last_run;
  const lastGood = (l) => l.ok_at && l.ok_at !== l.started ? ` · ${tr("Letztes gutes Backup {0}", esc(fmtDateTime(l.ok_at)))}` : "";
  const targetRow = ([pid, t]) => {
    const lan = t.kind === "lan";
    const status = t.connected ? `${lan ? tr("Eingerichtet") : tr("Verbunden")}${t.account ? ` · ${esc(t.account)}` : ""}` : t.configured ? tr("Nicht verbunden") : tr("Nicht eingerichtet");
    const lastT = t.last ? (t.last.ok ? tr("Zuletzt {0}", esc(fmtDateTime(t.last.at))) : `${tr("Fehler {0}: {1}", esc(fmtDateTime(t.last.at)), esc(trMsg(t.last.error)))}${lastGood(t.last)}`) : "";
    const sched = t.connected ? `<div class="sub">${esc(describeSchedule(t.schedule))}</div>` : "";
    return `<div class="cell indent"><span class="badge-ico ${t.connected ? "bg-blue" : "bg-gray"}">${icon(lan ? "folder" : "cloud")}</span>
      <div class="grow"><div>${esc(trMsg(t.name))}</div><div class="sub ${t.last && !t.last.ok ? "warn" : ""}">${status}${lastT ? ` · ${lastT}` : ""}</div>${sched}</div></div>
      ${lan ? (t.connected ? `<button class="cell action" data-sched="${pid}">${tr("Zeitplan und Aufbewahrung…")}</button>
        <button class="cell action" data-runone="${pid}">${tr("Jetzt hierhin sichern")}</button>
        <button class="cell action" data-files="${pid}">${tr("Backups anzeigen / wiederherstellen")}</button>
        <button class="cell action" data-lan="${pid}">${tr("Verbindung ändern…")}</button>
        <button class="cell destructive" data-disc="${pid}">${tr("Entfernen")}</button>`
        : `<button class="cell action" data-lan="${pid}">${tr("Einrichten")}</button>`)
      : t.connected ? `<button class="cell action" data-sched="${pid}">${tr("Zeitplan und Aufbewahrung…")}</button>
        <button class="cell action" data-files="${pid}">${tr("Backups anzeigen / wiederherstellen")}</button>
        <button class="cell destructive" data-disc="${pid}">${tr("Trennen")}</button>`
      : t.configured ? `<button class="cell action" data-conn="${pid}">${tr("Mit {0} verbinden", esc(trMsg(t.name)))}</button><button class="cell action" data-setup="${pid}">${tr("Zugangsdaten ändern")}</button>`
      : `<button class="cell action" data-setup="${pid}">${tr("Einrichten")}</button>`}`;
  };
  render(`<div class="navbar"><div class="row"><a class="navbtn" href="#/einstellungen">${icon("back")} ${tr("Einstellungen")}</a><div class="title-inline">${tr("Backup")}</div><span class="navbtn"></span></div></div><main>
    <div class="section-title">${tr("Verschlüsselung")}</div><div class="group">
      <button class="cell indent" id="pp"><span class="badge-ico ${st.passphrase_set ? "bg-green" : "bg-red"}">${icon("lock")}</span>
      <div class="grow"><div>${tr("Backup-Passphrase")}</div><div class="sub">${st.passphrase_set ? tr("Festgelegt am {0}", esc(fmtDate(st.passphrase_set_at))) : tr("Noch nicht festgelegt")}</div></div>${icon("chev", "chev")}</button></div>
    <div class="section-foot">${tr("Backups verlassen den Server nur verschlüsselt. Sie enthalten alle Dokumente, Benutzer und den Hauptschlüssel.")}</div>
    ${st.passphrase_set ? `
    <div class="section-title">${tr("Jetzt sichern")}</div><div class="group">
      <a class="cell indent" href="/api/backup/download" data-file id="dl"><span class="badge-ico bg-gray">${icon("download")}</span><span class="grow">${tr("Backup herunterladen")}</span></a>
      <button class="cell indent" id="run" ${Object.values(st.targets).some((t) => t.connected) ? "" : "disabled"}><span class="badge-ico bg-blue">${icon("cloud")}</span><span class="grow">${st.running ? tr("Backup läuft…") : tr("Jetzt zu allen Zielen sichern")}</span></button></div>
    <div class="section-foot">${tr("iCloud Drive: „Backup herunterladen“ und in der Dateien-App unter iCloud Drive sichern.")}${last ? ` ${tr("Letztes Backup: {0}", esc(fmtDateTime(last.started)))}${last.ok ? "" : ` – <span class="warn">${esc(trMsg(last.error) || tr("nicht alle Ziele erreicht"))}</span>${lastGood(last)}`}.` : ""}</div>
    <div class="section-title">${tr("Im Heimnetz")}</div><div class="group">${Object.entries(st.targets).filter(([, t]) => t.kind === "lan").map(targetRow).join("")}</div>
    <div class="section-foot">${tr("SMB-Freigabe, SFTP-Server oder ein eingebundener Ordner (z. B. NFS über Unraid).")}</div>
    <div class="section-title">${tr("Cloud")}</div><div class="group">${Object.entries(st.targets).filter(([, t]) => t.kind !== "lan").map(targetRow).join("")}</div>
    <div class="section-title">${tr("Auf dem Server")}</div><div class="group">
      <button class="cell indent" data-sched="server"><span class="badge-ico bg-gray">${icon("download")}</span>
      <div class="grow"><div>${tr("Kopie im Datenordner")}</div><div class="sub">${esc(describeSchedule(st.server_schedule))}</div></div>${icon("chev", "chev")}</button></div>
    <div class="section-foot">${tr("Jedes Ziel hat einen eigenen Zeitplan und eine eigene Aufbewahrung. Fällig gewordene Ziele werden gemeinsam in einem Lauf gesichert.")}</div>` : ""}
    <div class="section-title">${tr("Wiederherstellen")}</div><div class="group"><button class="cell action" id="rest">${tr("Aus Backup-Datei wiederherstellen…")}</button></div>
    </main>`);
  const reload = () => viewBackup();
  $("#pp").onclick = () => backupPassphraseSheet(reload);
  $("#rest").onclick = () => restoreSheet({});
  const run = $("#run");
  if (run) run.onclick = () => busy(run, async () => {
    await api("/api/backup/run", { method: "POST" });
    toast(tr("Backup gestartet"));
    const poll = async () => {
      if (location.hash !== "#/backup") return;
      const s = await api("/api/backup/status");
      if (s.running) setTimeout(poll, 2000); else { toast(s.last_run && s.last_run.ok ? tr("Backup fertig") : tr("Backup mit Fehlern")); reload(); }
    };
    setTimeout(poll, 1500);
  });
  $$("[data-sched]").forEach((b) => (b.onclick = () => {
    const pid = b.dataset.sched;
    scheduleSheet(pid, pid === "server" ? tr("Server") : trMsg(st.targets[pid].name), pid === "server" ? st.server_schedule : st.targets[pid].schedule, reload);
  }));
  $$("[data-lan]").forEach((b) => (b.onclick = () => lanSetupSheet(b.dataset.lan, st.targets[b.dataset.lan], reload)));
  $$("[data-runone]").forEach((b) => (b.onclick = () => busy(b, async () => {
    await api("/api/backup/run", { method: "POST", json: { target: b.dataset.runone } });
    toast(tr("Backup gestartet"));
    const poll = async () => {
      if (location.hash !== "#/backup") return;
      const s = await api("/api/backup/status");
      if (s.running) setTimeout(poll, 2000); else { const r = s.targets[b.dataset.runone].last; toast(r && r.ok ? tr("Backup fertig") : tr("Fehler: {0}", r ? trMsg(r.error) : tr("unbekannt"))); reload(); }
    };
    setTimeout(poll, 1500);
  })));
  $$("[data-setup]").forEach((b) => (b.onclick = () => targetSetupSheet(b.dataset.setup, st.targets[b.dataset.setup], st.redirect_uri, reload)));
  $$("[data-conn]").forEach((b) => (b.onclick = () => busy(b, async () => {
    const { url } = await api(`/api/backup/targets/${b.dataset.conn}/connect`, { method: "POST" });
    location.href = url;
  })));
  $$("[data-disc]").forEach((b) => (b.onclick = () => {
    if (b.dataset.confirm !== "1") { b.dataset.confirm = "1"; b.textContent = tr("Wirklich trennen?"); return; }
    busy(b, async () => { await api(`/api/backup/targets/${b.dataset.disc}/disconnect`, { method: "POST" }); reload(); });
  }));
  $$("[data-files]").forEach((b) => (b.onclick = () => busy(b, () => targetFilesSheet(b.dataset.files, st.targets[b.dataset.files]))));
}

// ---------------------------------------------------------------- Start
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
async function start() {
  setLang();
  const slow = setTimeout(() => { if (!$("#app").innerHTML) $("#app").innerHTML = `<div class="empty"><span class="spinner dark"></span> ${tr("Verbinde…")}</div>`; }, 700);
  try { await refreshStatus(); } catch (e) { return showFail($("#app"), e, start); } finally { clearTimeout(slow); }
  return route();
}
start();
