/* Widgets der Startseite. Jedes liefert mit html(h, size) den Inhalt seiner Kachel aus der Antwort von /api/home,
   die Seite selbst (Raster, Monatswechsel, Bearbeiten, Tippen) steht in start.js. Die Helfer aus app.js gibt es erst beim Zeichnen.
   Die CSP verbietet style="…" im HTML: Maße und Farben stehen in data-css, paint() überträgt sie. */
"use strict";
const WIDGETS = (() => {
  // ---------------------------------------------------------------- Hilfen
  const num = (v) => Math.round(Number(v || 0) * 100) / 100;
  const eur = (v) => fmtAmount(num(v).toFixed(2), "EUR").replace(/ /g, "\u00a0");
  const money = (d) => fmtAmount(d.amount, d.currency).replace(/ /g, "\u00a0"); // leer ohne Betrag
  const round = (v) => (lang === "en" ? `€${fmtNum(v, 2)}` : `${fmtNum(v, 2)}\u00a0€`);
  const add = (list) => num(list.reduce((s, x) => s + num(x.total), 0));
  const color = (c) => (/^#[0-9a-f]{3,8}$/i.test(c || "") ? c : "#C7C7CC");
  const css = (rules) => ` data-css="${esc(rules)}"`;
  const paintCss = (el) => $$("[data-css]", el).forEach((x) => { x.style.cssText = x.dataset.css; });
  /** Länge eines Betrags für --n: lange Beträge werden kleiner statt abgeschnitten */
  const len = (...texts) => css(`--n:${Math.max(...texts.map((t) => t.length))}`);
  const receipts = (n) => (n === 1 ? tr("1 Beleg") : n ? tr("{0} Belege", fmtNum(n)) : tr("keine Belege"));
  const nothing = (h) => (h.count ? tr("Keine Beträge") : tr("Keine Belege in diesem Monat"));
  const dayOf = (d, m) => tr("{0}. {1}", d, monthName(m - 1));
  const docName = (d) => esc(trName(d.name) || tr("Dokument"));
  const head = (title, extra = "") => `<header class="w-head"><h2>${title}</h2>${extra}</header>`;
  const ALERT = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 4l9.5 16.5h-19z"/><path d="M12 10.5v4.5M12 17.8v.1"/></svg>`;

  /** Zerlegt den angezeigten Monat */
  function span(h) {
    const [y, m] = h.month.split("-").map(Number), current = h.today.slice(0, 7) === h.month;
    return { y, m, name: monthName(m - 1), current, today: current ? +h.today.slice(8, 10) : 0, last: h.days_in_month,
      until: Math.min(h.until || h.days_in_month, h.days_in_month) };
  }
  const monthGo = (h, more = "") => { const s = span(h); return esc(`year=${s.y}&month=${s.m}${more}`); };
  /** Unterschied zum Vorjahr bis zum selben Tag, null ohne Belege im Vorjahr */
  // Laufender Monat gegen denselben Tag, ein vergangener gegen den ganzen Monat (Februar: samt 29.)
  const before = (h) => num(h.month === h.today.slice(0, 7) ? h.prev.same : h.prev.total);
  const compare = (h) => (h.prev && h.prev.count ? num(num(h.total) - before(h)) : null);
  const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  /** „heute, 17:42“, „gestern“, „Montag“ oder das Datum */
  function when(iso, today) {
    const d = new Date(iso), days = Math.round((Date.parse(today) - Date.parse(isoDay(d))) / 864e5);
    if (days === 0) return tr("heute, {0}", fmtTime(iso));
    if (days === 1) return tr("gestern");
    return days < 7 && days > 1 ? tr(WEEKDAYS[(d.getDay() + 6) % 7]) : fmtDate(isoDay(d));
  }

  // ---------------------------------------------------------------- Suche
  const search = () => `<form data-search role="search"><label>${icon("search")}<span class="w-sr">${tr("Dokumente durchsuchen")}</span>
    <input name="q" type="search" enterkeyhint="search" autocomplete="off" placeholder="${tr("Suchen, z. B. Spar Dezember über 50 €")}"></label></form>`;

  // ---------------------------------------------------------------- Monatskurve
  function sums(days, n) {
    const by = new Map((days || []).map((d) => [d.day, num(d.total)])), out = [0];
    for (let d = 1; d <= n; d++) out.push(num(out[d - 1] + (by.get(d) || 0)));
    return out;
  }
  function nice(v) { // nächste runde Zahl darunter: 1, 2 oder 5 mal Zehnerpotenz
    const e = 10 ** Math.floor(Math.log10(v)), f = v / e;
    return (f >= 5 ? 5 : f >= 2 ? 2 : 1) * e;
  }
  function curve(h) {
    const s = span(h), cur = sums(h.days, s.until), prev = compare(h) == null ? null : sums(h.prev.days, s.last);
    if (prev) prev[s.last] = num(h.prev.total); // Februar: Der 29. zählt zum Monatsende mit
    const all = [...cur, ...(prev || [])], lo = Math.min(0, ...all), hi = Math.max(...all) || (lo < 0 ? 0 : 1);
    return { s, cur, prev, lo, hi, x: (d) => d / s.last * 100, y: (v) => (v - lo) / (hi - lo) * 100 };
  }
  function verdict(h) {
    const s = span(h), diff = compare(h), b = `<b>${eur(Math.abs(diff))}</b>`;
    if (diff == null) return "";
    if (s.current) {
      return diff < 0 ? tr("{0} weniger als {1} bis zum selben Tag", b, h.prev.year) : diff > 0 ? tr("{0} mehr als {1} bis zum selben Tag", b, h.prev.year)
        : tr("Genau so viel wie {0} bis zum selben Tag", h.prev.year);
    }
    return diff > 0 ? tr("{0} mehr als im {1} {2}", b, s.name, h.prev.year) : diff < 0 ? tr("{0} weniger als im {1} {2}", b, s.name, h.prev.year)
      : tr("Genau so viel wie im {0} {1}", s.name, h.prev.year);
  }
  function kurve(h) {
    const { s, cur, prev, lo, hi, x, y } = curve(h), zero = 1000 - y(0) * 10;
    const pts = (a) => a.map((v, d) => `${(x(d) * 10).toFixed(1)},${(1000 - y(v) * 10).toFixed(1)}`).join(" ");
    const step = nice((hi - lo) / 3), ticks = [];
    // Hilfslinien nur im unteren Teil; ohne Beschriftung, wo rechts eine Linie durch die Zahl liefe
    for (let v = step; v < hi && y(v) < 72 && (num(h.total) || prev || h.days.length); v += step) {
      const busy = [cur, prev].some((a) => a && a.some((w, d) => x(d) > 80 && y(w) > y(v) - 3 && y(w) < y(v) + 12));
      ticks.push(`<div class="ku-grid"${css(`bottom:${y(v).toFixed(2)}%`)}>${busy ? "" : `<span>${round(v)}</span>`}</div>`);
    }
    const end = x(s.until), top = y(cur[s.until]);
    const mark = s.current && s.today === s.until ? tr("{0}. heute", s.until) : tr("{0}.", s.until);
    const axis = [1, 8, 15, 22].filter((d) => Math.abs(d - s.until) > 4 && d < s.last - 3).map((d) => `<span${css(`left:${x(d).toFixed(2)}%`)}>${tr("{0}.", d)}</span>`);
    axis.push(`<span class="now${s.until < 4 ? " first" : s.until > s.last - 4 ? " end" : ""}"${css(`left:${end.toFixed(2)}%`)}>${mark}</span>`);
    if (s.last - s.until > 4) axis.push(`<span class="end"${css("left:100%")}>${tr("{0}.", s.last)}</span>`);
    const label = tr("Ausgaben im {0} {1}, Tag für Tag zusammengezählt: {2} bis zum {3}.", s.name, s.y, eur(h.total), dayOf(s.until, s.m))
      + (prev ? ` ${tr("{0}: {1} bis zum selben Tag, {2} im ganzen Monat.", h.prev.year, eur(h.prev.same), eur(h.prev.total))}` : "");
    const hits = cur.map((v, d) => (d ? `<rect x="${(x(d - 0.5) * 10).toFixed(1)}" y="0" width="${(1000 / s.last).toFixed(1)}" height="1000" fill="transparent"><title>${dayOf(d, s.m)}: ${eur(v)}${prev ? ` (${h.prev.year}: ${eur(prev[d])})` : ""}</title></rect>` : "")).join("");
    const say = verdict(h);
    return `<div class="ku-say"><h2>${s.current ? tr("Bisher ausgegeben") : tr("Ausgegeben")}</h2>${say ? `<p>${say}</p>` : ""}</div>
      <div class="ku-plot">${ticks.join("")}<div class="ku-zero"${css(`bottom:${y(0).toFixed(2)}%`)}></div>
        <div class="ku-stem"${css(`left:${end.toFixed(2)}%`)}></div>
        <svg role="img" aria-label="${label}" viewBox="0 0 1000 1000" preserveAspectRatio="none">
          <polygon points="0,${zero} ${pts(cur)} ${(end * 10).toFixed(1)},${zero}" fill="#FF9F0A" fill-opacity=".13"/>
          ${prev ? `<polyline points="${pts(prev)}" fill="none" stroke="#C7C7CC" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>` : ""}
          <polyline points="${pts(cur)}" fill="none" stroke="#FF9F0A" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>${hits}</svg>
        <i class="ku-dot"${css(`left:${end.toFixed(2)}%;bottom:${top.toFixed(2)}%`)}></i>
        <strong class="ku-amt" aria-hidden="true">${eur(h.total)}</strong>
        ${prev ? `<div class="ku-prev" aria-hidden="true"><b>${h.prev.year}</b> <span>${eur(h.prev.total)}</span></div>` : ""}</div>
      <div class="ku-axis" aria-hidden="true">${axis.join("")}</div>`;
  }
  /** Betrag und Vorjahr so setzen, dass sie weder aneinander stoßen noch auf einer Linie liegen */
  function fitCurve(el, h) {
    const plot = $(".ku-plot", el), amt = $(".ku-amt", el), old = $(".ku-prev", el), stem = $(".ku-stem", el);
    if (!plot || !plot.clientWidth) return;
    el.classList.remove("free");
    if (old) old.classList.remove("row");
    const { s, cur, prev, x, y } = curve(h), W = plot.clientWidth, H = plot.clientHeight;
    const px = (d) => x(d) / 100 * W, py = (v) => y(v) / 100 * H;
    // höchster und niedrigster Punkt einer Linie zwischen zwei Stellen, auch zwischen den Tagen
    const range = (a, from, to) => {
      const at = (p) => { const d = Math.max(0, Math.min(a.length - 1, p / W * s.last)), i = Math.floor(d); return py(a[i] + ((a[i + 1] ?? a[i]) - a[i]) * (d - i)); };
      const v = [at(from), at(Math.min(to, px(a.length - 1))), ...a.map((_, d) => d).filter((d) => px(d) < to && px(d) > from).map((d) => py(a[d]))];
      return [Math.min(...v), Math.max(...v)];
    };
    const aw = amt.offsetWidth, ah = amt.offsetHeight, end = px(s.until), dot = py(cur[s.until]);
    const left = Math.max(0, Math.min(W - aw, end - aw + 6)), right = left + aw;
    let bottom = dot + 14;
    for (const a of [cur, prev]) if (a && px(a.length - 1) > left) bottom = Math.max(bottom, range(a, left, right)[1] + 8);
    amt.style.left = `${left}px`; amt.style.bottom = `${bottom}px`;
    stem.style.height = `${Math.max(dot, bottom - 2)}px`;
    let top = bottom + ah;
    if (old) {
      const pw = old.offsetWidth, ph = old.offsetHeight, hits = (b) => (right + 10 > W - pw && b < bottom + ah && b + ph > bottom)
        || (end > W - pw && (([a, z]) => a < b + ph && z > b - 2)(range(cur, W - pw, end)));
      let pb = range(prev, W - pw, W)[1] + 6;
      if (hits(pb)) { old.classList.add("row"); pb = bottom + ah + 2; }
      old.style.bottom = `${pb}px`;
      $$(".ku-grid", el).forEach((g) => { const at = H - g.offsetTop; g.classList.toggle("mute", at + 18 > pb && at < pb + ph); }); // Zahl läge unter dem Vorjahr
      top = Math.max(top, pb + old.offsetHeight);
    }
    // Breit steht der Satz links neben dem Betrag, wenn dort Platz ist
    const over = Math.max(0, Math.ceil(top - H));
    if (el.dataset.size === "l" && innerWidth >= 700) {
      const width = innerWidth < 1180 ? 262 : 302, clear = H + 36 - 92 - 12; // Höhe, bis zu der die Linien unter dem Satz bleiben müssen
      const lines = [cur, prev].every((a) => !a || clear > range(a, 0, width)[1]);
      if (lines && left > width) { el.classList.add("free"); plot.style.marginTop = `${Math.max(36, over + 4)}px`; return; }
    }
    plot.style.marginTop = `${Math.max(20, over + 12)}px`;
  }
  const watching = new WeakMap(); // Kachel → ResizeObserver
  function paintCurve(el, h) {
    paintCss(el);
    fitCurve(el, h);
    if (typeof ResizeObserver === "undefined") return;
    let last = el.clientWidth;
    if (watching.has(el)) watching.get(el).disconnect();
    const watch = new ResizeObserver(() => { if (el.clientWidth !== last) { last = el.clientWidth; requestAnimationFrame(() => fitCurve(el, h)); } });
    watch.observe(el);
    watching.set(el, watch);
  }

  // ---------------------------------------------------------------- Monatssumme
  function summe(h) {
    const diff = compare(h), year = h.prev && h.prev.year, d = eur(Math.abs(diff));
    return `<h2>${tr("Ausgaben")}</h2><strong class="w-big"${len(eur(h.total))}>${eur(h.total)}</strong>
      <p>${diff == null ? receipts(h.count) : diff < 0 ? tr("{0} weniger als {1}", d, year) : diff > 0 ? tr("{0} mehr als {1}", d, year) : tr("So viel wie {0}", year)}</p>`;
  }

  // ---------------------------------------------------------------- Kassenbon
  /** Ein Balken je Tag, aus zwei Strichen, damit das Bild wie ein Strichcode aussieht. Gutschriften hängen unter der Linie. */
  function barcode(h) {
    const s = span(h), by = new Map(h.days.map((d) => [d.day, num(d.total)])), all = [...by.values()];
    const hi = Math.max(0, ...all), lo = Math.min(0, ...all), unit = 80 / (hi - lo || 1), zero = hi > 0 || lo < 0 ? hi * unit : 80;
    let bars = "";
    for (let d = 1; d <= s.last; d++) {
      const v = by.get(d) || 0, x = (d - 1) * 10 + 1.2, future = d > s.until;
      const size = future ? 4 : Math.max(1.5, Math.abs(v) * unit), y = v < 0 ? zero : zero - size;
      for (const [dx, w] of d % 2 ? [[0, 4.6], [5.9, 1.7]] : [[0, 1.7], [3, 4.6]]) {
        bars += `<rect class="${future ? "soon" : s.current && d === s.today ? "now" : ""}" x="${(x + dx).toFixed(1)}" y="${y.toFixed(2)}" width="${w}" height="${size.toFixed(2)}"/>`;
      }
    }
    // Die Schrift ist gleich breit: Mit der halben Textlänge bleibt jede Beschriftung im Papier
    const at = (d, text) => css(`--at:${((d - 0.5) / s.last * 100).toFixed(2)}%;--half:${(text.length * 0.3).toFixed(1)}em`);
    const best = hi > 0 ? h.days.reduce((a, b) => (num(b.total) > num(a.total) ? b : a)) : null, now = tr("{0} heute", s.today);
    const label = (best ? tr("Ausgaben pro Tag. Höchster Tag: {0} mit {1}.", dayOf(best.day, s.m), eur(best.total)) : tr("Ausgaben pro Tag"))
      + (s.current ? ` ${tr("Heute: {0}.", eur(by.get(s.today) || 0))}` : "");
    return `<figure class="bo-code" role="img" aria-label="${label}">
      <div class="bo-field">${best ? `<span class="bo-top"${at(best.day, eur(best.total))}>${eur(best.total)}</span>` : ""}
        <svg aria-hidden="true" viewBox="0 0 ${s.last * 10} 80" preserveAspectRatio="none">${bars}</svg></div>
      <div class="bo-days">${s.current && s.today < 7 ? "" : "<span>1</span>"}${s.current ? `<span class="now"${at(s.today, now)}>${now}</span>` : ""}${s.current && s.today > s.last - 6 ? "" : `<span class="end">${s.last}</span>`}</div></figure>`;
  }
  const TORN = (() => { // Abrisskante, unregelmäßig, aber immer gleich
    let r = 4, p = "0,0 0,2";
    const next = () => (r = (r * 16807) % 2147483647) / 2147483647;
    for (let i = 0; i < 37; i++) p += ` ${i * 10 + 5},${(7.2 + next() * 1.8).toFixed(1)} ${i * 10 + 10},${(1.6 + next()).toFixed(1)}`;
    return `<svg class="bo-torn" aria-hidden="true" viewBox="0 0 370 9" preserveAspectRatio="none"><polygon points="${p} 370,0"/></svg>`;
  })();
  function bon(h) {
    const s = span(h), diff = compare(h), fits = h.categories.length <= 7, top = fits ? h.categories : h.categories.slice(0, 6), rest = fits ? [] : h.categories.slice(6);
    const line = (go, count, name, total) => `<li><button data-go="${go}"><span class="bo-n">${fmtNum(count)}×</span><span class="bo-name">${name}</span><span class="bo-eur">${eur(total)}</span></button></li>`;
    const lines = top.map((c) => line(monthGo(h, `&category=${c.id ?? "none"}`), c.count, esc(trName(c.name)), c.total));
    if (rest.length) lines.push(line(monthGo(h), rest.reduce((n, c) => n + c.count, 0), tr("Übrige Kategorien"), add(rest)));
    const until = dayOf(s.until, s.m), period = s.until === 1 ? until : tr("1. bis {0}", until);
    return `<div class="bo-paper"><header><p class="bo-brand">SlipSnap</p><h2>${tr("Monatsbon")}</h2><p>${`${period}, ${receipts(h.count)}`}</p></header>
      ${lines.length ? `<ul${css(`--c:${Math.max(...lines.map((l) => /bo-n">(.*?)×/.exec(l)[1].length)) + 1}`)}>${lines.join("")}</ul>` : `<p class="bo-none">${nothing(h)}</p>`}
      <p class="bo-sum"><span>${tr("SUMME")}</span><strong${len(eur(h.total))}>${eur(h.total)}</strong></p>
      ${diff == null ? "" : `<div class="bo-prev"><p><span>${s.current ? tr("Vorjahr bis {0}", fmtDay(`${h.month}-${String(s.until).padStart(2, "0")}`)) : `${s.name} ${h.prev.year}`}</span><span>${eur(before(h))}</span></p>
        <p><span>${diff < 0 ? (s.current ? tr("Bisher weniger") : tr("Weniger")) : diff > 0 ? (s.current ? tr("Bisher mehr") : tr("Mehr")) : tr("Unterschied")}</span><span>${eur(Math.abs(diff))}</span></p></div>`}
      ${h.days.length ? barcode(h) : ""}
      <p class="bo-foot">${s.current && s.until < s.last ? tr("Wird bis {0} fortgesetzt", dayOf(s.last, s.m)) : tr("Vollständig bis {0}", dayOf(s.last, s.m))}</p></div>${TORN}`;
  }

  // ---------------------------------------------------------------- Kalender
  /** Gewählter Tag: von start.js, sonst heute oder der letzte Tag mit Belegen */
  function chosenDay(h) {
    const s = span(h), last = h.days.length ? h.days[h.days.length - 1].day : 0;
    if (h.day >= 1 && h.day <= s.until) return +h.day;
    return s.current && (!last || h.days.some((d) => d.day === s.today)) ? s.today : last;
  }
  function dayCard(h, day) {
    const s = span(h), docs = h.docs.filter((d) => d.day === day), sum = h.days.find((d) => d.day === day), max = 12;
    const weekday = tr(WEEKDAYS[(new Date(Date.UTC(s.y, s.m - 1, day)).getUTCDay() + 6) % 7]);
    const rows = docs.slice(0, max).map((d) => {
      const time = isoDay(new Date(d.created_at)) === d.date ? fmtTime(d.created_at) : "", cat = esc(d.category ? trName(d.category.name) : tr("Ohne Kategorie"));
      return `<li><a href="#/dokument/${esc(d.id)}">${leadHtml({ ...d, meta: { merchant: trName(d.name) || tr("Dokument") } })}<span class="ka-txt"><b>${docName(d)}</b><small>${[cat, time, d.counted === false ? tr("nicht mitgezählt") : ""].filter(Boolean).join(", ")}</small></span>
        <span class="ka-eur${d.counted === false ? " off" : ""}">${money(d)}</span></a></li>`;
    });
    if (docs.length > max) rows.push(`<li><button class="w-more" data-go="${monthGo(h)}">${tr("{0} weitere in den Dokumenten", docs.length - max)}</button></li>`);
    return `<section class="ka-day"><header><h3>${s.current && day === s.today ? tr("Heute, {0}", dayOf(day, s.m)) : `${weekday}, ${dayOf(day, s.m)}`}</h3>${docs.length ? `<strong>${eur(sum ? sum.total : 0)}</strong>` : ""}</header>
      ${rows.length ? `<ul>${rows.join("")}</ul>` : `<p>${s.current && day === s.today ? tr("Heute gibt es noch keine Belege.") : tr("An diesem Tag gibt es keine Belege.")}</p>`}</section>`;
  }
  function kalender(h, size) {
    const s = span(h), by = new Map(h.days.map((d) => [d.day, d])), chosen = chosenDay(h), before = (new Date(Date.UTC(s.y, s.m - 1, 1)).getUTCDay() + 6) % 7;
    const max = Math.max(0, ...h.days.map((d) => Math.abs(num(d.total)))), minus = h.days.some((d) => 0 > num(d.total));
    const disc = (v) => (num(v) ? `<i class="${num(v) < 0 ? "ring" : ""}"${css(`--r:${Math.max(0.1, Math.sqrt(Math.abs(num(v)) / max)).toFixed(3)}`)}></i>` : "");
    let cells = "";
    for (let d = 1; d <= s.last; d++) {
      const x = by.get(d), today = s.current && d === s.today, no = `<span class="ka-no">${d}</span>`;
      const cls = `ka-cell${x ? "" : " none"}${today ? " today" : ""}${d === chosen ? " on" : ""}${(before + d - 1) % 7 ? "" : " mon"}`;
      if (d > s.until) { cells += `<span class="${cls} soon">${no}</span>`; continue; }
      const docs = size === "l" && x ? h.docs.filter((y) => y.day === d) : [], names = docs.slice(0, docs.length > 2 ? 1 : 2).map((y) => `<span>${docName(y)}</span>`);
      if (docs.length > 2) names.push(`<span>${tr("{0} weitere", docs.length - 1)}</span>`);
      const label = `${dayOf(d, s.m)}, ${x ? `${receipts(x.count)}, ${eur(x.total)}` : tr("keine Belege")}${today ? `, ${tr("heute")}` : ""}`;
      cells += `<button class="${cls}" data-day="${d}" aria-label="${label}" aria-pressed="${d === chosen}"${today ? ' aria-current="date"' : ""}>${no}<span class="ka-disc">${x ? disc(x.total) : ""}</span>${
        names.length ? `<span class="ka-eur"${len(eur(x.total))}>${eur(x.total)}</span><span class="ka-who">${names.join("")}</span>` : ""}</button>`;
    }
    const free = (7 - (before + s.last) % 7) % 7, ref = max >= 1 ? nice(max / 2) : 0;
    const legend = ref ? `<div class="ka-size w${free >= 3 ? free : 7}"><p class="one">${disc(ref)}<span>${tr("So groß sind {0}. Je mehr Ausgaben, desto größer.", round(ref))}${minus ? ` ${tr("Ring: Gutschrift.")}` : ""}</span></p>
      <p class="two">${ref >= 4 ? `${disc(ref / 4)}<span>${round(ref / 4)}</span>` : ""}${disc(ref)}<span>${round(ref)}</span></p><p class="two">${tr("Je größer die Scheibe, desto mehr Ausgaben.")}${minus ? ` ${tr("Ring: Gutschrift.")}` : ""}</p></div>` : "";
    return `<h2 class="w-sr">${tr("Kalender")}</h2><div class="ka-month"><div class="ka-week" aria-hidden="true">${WEEKDAYS.map((w) => `<span><b>${tr(w)}</b><i>${tr(w).slice(0, lang === "en" ? 3 : 2)}</i></span>`).join("")}</div>
      <div class="ka-days">${before ? `<span class="ka-gap g${before}"></span>` : ""}${cells}${legend}</div></div>${chosen ? dayCard(h, chosen) : ""}`;
  }

  // ---------------------------------------------------------------- Zu erledigen
  function openItems(h) {
    const t = h.todo || {}, out = [], { uncategorized: u, mail: m, no_text: x } = t;
    if (u && u.count) {
      const names = [...new Set(u.names || [])].map((n) => esc(trName(n))), more = u.count - (u.names || []).length;
      out.push({ n: u.count, attr: 'data-go="category=none"', text: u.count === 1 ? tr("Beleg ohne Kategorie") : tr("Belege ohne Kategorie"),
        sub: names.join(", ") + (more > 0 && names.length ? ` ${tr("und {0} weitere", fmtNum(more))}` : "") });
    }
    if (m && m.count) {
      const only = (m.accounts || []).filter((a) => a.count);
      out.push({ n: m.count, attr: `href="#/email-import${only.length === 1 ? `/${esc(only[0].id)}` : ""}"`, text: m.count === 1 ? tr("E-Mail nicht übernommen") : tr("E-Mails nicht übernommen"), link: tr("Grund ansehen") });
    }
    if (x && x.count) out.push({ n: x.count, attr: 'data-list="no_text"', text: x.count === 1 ? tr("Beleg ohne erkannten Text") : tr("Belege ohne erkannten Text"), link: tr("Text neu erkennen") });
    return out;
  }
  const tap = (attr, cls, inner) => (attr.startsWith("href") ? `<a class="${cls}" ${attr}>${inner}</a>` : `<button class="${cls}" ${attr}>${inner}</button>`);
  function todo(h, size) {
    const items = openItems(h);
    if (size === "s") {
      if (!items.length) return `<div class="td-one done">${icon("check")}<span><strong>${tr("Alles erledigt")}</strong><small>${tr("Gerade ist nichts offen.")}</small></span></div>`;
      const n = items.reduce((a, i) => a + i.n, 0), first = items[0];
      return tap(first.attr, "td-one", `<b${len(fmtNum(n))}>${fmtNum(n)}</b><span><strong>${tr("Zu erledigen")}</strong><small>${items.length > 1 ? tr("Zuerst: {0} {1}", fmtNum(first.n), first.text) : first.text}</small></span>`);
    }
    if (!items.length) return `${head(tr("Zu erledigen"))}<div class="td-done">${icon("check")}<p><strong>${tr("Alles erledigt")}</strong>${tr("Jeder Beleg hat eine Kategorie, nichts wartet auf dich.")}</p></div>`;
    return `${head(tr("Zu erledigen"))}<div class="td-grid n${items.length}">${items.map((i, k) => tap(i.attr, k ? "td-small" : "td-big",
      `<b${len(fmtNum(i.n))}>${fmtNum(i.n)}</b><span><strong>${i.text}</strong>${i.link ? `<small class="go">${i.link}</small>` : i.sub ? `<small>${i.sub}</small>` : ""}</span>`)).join("")}</div>`;
  }

  // ---------------------------------------------------------------- Zuletzt erfasst
  function zuletzt(h) {
    const papers = h.recent.slice(0, 6).map((d) => {
      let r = 7;
      for (const c of String(d.id)) r = (r * 31 + c.charCodeAt(0)) >>> 0; // gleiche Zeilen für denselben Beleg
      const rows = 2 + r % 4, text = money(d) || tr("ohne Betrag");
      const lines = Array.from({ length: rows }, (_, i) => { const a = (r >>> (i * 3)) & 7; return `<rect x="0" y="${i * 8}" width="${44 + a * 4}%" height="3"/><rect x="${76 + (a % 4) * 3}%" y="${i * 8}" width="${24 - (a % 4) * 3}%" height="3"/>`; }).join("");
      return `<li><a href="#/dokument/${esc(d.id)}"><span class="zu-in"><b>${docName(d)}</b><svg class="zu-lines" height="${rows * 8 - 5}" aria-hidden="true">${lines}</svg>
        <strong${len(text)}>${text}</strong><small>${when(d.created_at, h.today)}</small></span><svg class="zu-torn" aria-hidden="true" viewBox="0 0 120 8" preserveAspectRatio="none"><path d="M0 0H120V2${Array.from({ length: 12 }, (_, i) => `L${115 - i * 10} 8L${110 - i * 10} 2`).join("")}Z"/></svg></a></li>`;
    });
    return `<div class="zu-tile">${head(tr("Zuletzt erfasst"), papers.length ? `<a href="#/dokumente" data-go="">${tr("Alle Dokumente")}</a>` : "")}${papers.length ? '<div class="zu-slot"></div>'
      : `<p>${tr("Hier erscheinen deine neuesten Belege.")}</p><a class="zu-first" href="#/erfassen">${tr("Ersten Beleg scannen")}</a>`}</div>${papers.length ? `<ul>${papers.join("")}</ul>` : ""}`;
  }

  // ---------------------------------------------------------------- Kategorien
  function kategorien(h) {
    const c = h.categories, fits = c.length <= 6, rest = fits ? [] : c.slice(5);
    const rows = (fits ? c : c.slice(0, 5)).map((x) => ({ go: `&category=${x.id ?? "none"}`, name: esc(trName(x.name)), total: num(x.total), color: color(x.color) }));
    if (rest.length) rows.push({ go: "", name: tr("Alle übrigen"), total: add(rest), color: "#8E8E93" });
    const max = Math.max(0, ...rows.map((r) => r.total)), n = Math.max(0, ...rows.map((r) => eur(r.total).length));
    return `${head(tr("Ausgaben nach Kategorie"))}${rows.length ? `<ul class="${n > 11 ? "wide" : ""}"${css(`--n:${n}`)}>${rows.map((r) => `<li><button data-go="${monthGo(h, r.go)}"><span>${r.name}</span>
      <i>${r.total > 0 ? `<u${css(`width:${(r.total / max * 100).toFixed(1)}%;background:${r.color}`)}></u>` : ""}</i><b>${eur(r.total)}</b></button></li>`).join("")}</ul>`
      : `<p class="w-calm">${nothing(h)}</p>`}`;
  }

  // ---------------------------------------------------------------- Das Jahr
  function jahr(h) {
    const { year, months } = h.year, [ty, tm] = h.today.split("-").map(Number), vals = months.map((m) => num(m.total));
    const hi = Math.max(0, ...vals), lo = Math.min(0, ...vals), all = hi - lo || 1, best = hi > 0 ? vals.indexOf(hi) : -1, running = ty === year ? tm : 0;
    const cols = months.map((m, i) => {
      const v = vals[i], id = `${year}-${String(m.month).padStart(2, "0")}`, short = monthName(i).slice(0, 3);
      const cls = [i === best && m.month !== running ? "max" : "", m.month === running ? "now" : "", id === h.month ? "on" : ""].join(" ").trim();
      const inner = `<span class="ja-bar">${v ? `<i class="${v < 0 ? "minus" : ""}"${css(`height:${(Math.abs(v) / all * 100).toFixed(2)}%;bottom:${((v < 0 ? v - lo : -lo) / all * 100).toFixed(2)}%`)}></i>` : ""}<u${css(`bottom:${(-lo / all * 100).toFixed(2)}%`)}></u></span><span class="ja-name">${short}</span>`;
      const future = year > ty || (running && m.month > running), early = h.first_month ? id < h.first_month : m.month !== running;
      if (future || (early && id !== h.month)) return `<span class="ja-col off"><span class="w-sr">${monthName(i)}</span><span aria-hidden="true">${inner}</span></span>`;
      const label = `${monthName(i)} ${year}: ${eur(v)}`;
      return `<button class="ja-col ${cls}" data-month="${id}" aria-label="${label}" title="${label}"${id === h.month ? ' aria-current="true"' : ""}>${inner}</button>`;
    });
    const notes = [running ? tr("{0} läuft noch.", monthName(running - 1)) : "", best >= 0 ? tr("Höchster Monat: {0} mit {1}.", monthName(best), eur(hi)) : ""].filter(Boolean);
    return `${head(tr("Das Jahr {0}", year), `<strong>${eur(h.year.total)}</strong>`)}<div class="ja-cols">${cols.join("")}</div>
      <p>${running ? '<i class="ja-key" aria-hidden="true"></i>' : ""}${notes.join(" ") || tr("Keine Belege in diesem Jahr")}</p>`;
  }

  // ---------------------------------------------------------------- Favoriten, Dokumente, Status
  const favoriten = (h) => head(tr("Favoriten")) + ((h.favs || []).length
    ? `<div class="fa-list">${h.favs.map((f) => `<button data-go="${esc(f.params)}"><span>${esc(f.name)}</span></button>`).join("")}</div>`
    : `<p class="w-calm">${icon("star")}<span>${tr("Suche oder filtere in den Dokumenten und tippe auf „Merken“. Dann steht die Auswahl hier.")}</span></p>`);

  function dokumente(h) {
    const n = h.status.documents, s = span(h);
    return `<a href="#/dokumente" data-go=""><h2>${n === 1 ? tr("Dokument") : tr("Dokumente")}</h2><strong class="w-big"${len(fmtNum(n))}>${fmtNum(n)}</strong><small>${tr("{0} im {1}", fmtNum(h.count), s.name)}</small></a>`;
  }

  function status(h) {
    const { backup: b, virus: v } = h.status, rows = [];
    const state = (x, bad) => (!x.on ? ["off", tr("nicht eingerichtet")] : bad ? ["bad", bad] : !x.last ? ["off", tr("noch nie gelaufen")] : ["", when(x.last, h.today)]);
    if (b) rows.push(["#/backup", "archive", tr("Backup"), ...state(b, b.last && b.ok === false ? tr("{0}, bitte ansehen", when(b.last, h.today)) : "")]);
    if (v) {
      const bad = v.found ? (v.found === 1 ? tr("1 Fund") : tr("{0} Funde", fmtNum(v.found))) : v.last && v.ok === false ? tr("{0}, bitte ansehen", when(v.last, h.today)) : "", x = state(v, bad);
      rows.push(["#/virenscan", "shield", tr("Virenscan"), x[0], x[0] || !v.last ? x[1] : tr("{0}, ohne Fund", x[1])]);
    }
    return `<h2 class="w-sr">${tr("Status")}</h2>${rows.length ? `<div class="st-list">${rows.map(([href, ic, name, cls, text]) => `<a class="${cls}" href="${href}">${cls === "bad" ? ALERT : icon(ic)}<span>${name} <b>${text}</b></span></a>`).join("")}</div>`
      : `<p class="w-calm">${tr("Backup und Virenscan sehen nur Administratoren.")}</p>`}`;
  }

  // ---------------------------------------------------------------- Liste
  return {
    suche: { name: () => tr("Suche"), about: () => tr("Belege direkt von hier aus finden"), icon: "search", sizes: ["m", "l"], month: false, html: search },
    kurve: { name: () => tr("Monatskurve"), about: () => tr("Ausgaben Tag für Tag, verglichen mit dem Vorjahr"), icon: "trend", sizes: ["m", "l"], month: true, html: kurve, paint: paintCurve },
    summe: { name: () => tr("Monatssumme"), about: () => tr("Ausgaben im Monat auf einen Blick"), icon: "tag", sizes: ["s"], month: true, html: summe, paint: paintCss },
    bon: { name: () => tr("Monatsbon"), about: () => tr("Der ganze Monat als Kassenbon"), icon: "receipt", sizes: ["m"], month: true, html: bon, paint: paintCss },
    kalender: { name: () => tr("Kalender"), about: () => tr("Jeder Tag mit seinen Belegen"), icon: "calendar", sizes: ["m", "l"], month: true, html: kalender, paint: (el) => { paintCss(el); paintMono(el); } },
    todo: { name: () => tr("Zu erledigen"), about: () => tr("Belege, die noch etwas brauchen"), icon: "check", sizes: ["s", "m"], month: false, html: todo, paint: paintCss },
    zuletzt: { name: () => tr("Zuletzt erfasst"), about: () => tr("Die neuesten Belege"), icon: "camera", sizes: ["m", "l"], month: false, html: zuletzt, paint: paintCss },
    kategorien: { name: () => tr("Kategorien"), about: () => tr("Wofür das Geld im Monat ausgegeben wurde"), icon: "folderTag", sizes: ["m", "l"], month: true, html: kategorien, paint: paintCss },
    jahr: { name: () => tr("Das Jahr"), about: () => tr("Alle Monate nebeneinander, antippen wechselt den Monat"), icon: "chart", sizes: ["m", "l"], month: true, html: jahr, paint: paintCss },
    favoriten: { name: () => tr("Favoriten"), about: () => tr("Deine gemerkten Suchen und Filter"), icon: "star", sizes: ["m", "l"], month: false, html: favoriten },
    dokumente: { name: () => tr("Dokumente"), about: () => tr("Wie viele Dokumente gespeichert sind"), icon: "doc", sizes: ["s"], month: true, html: dokumente, paint: paintCss },
    status: { name: () => tr("Status"), about: () => tr("Backup und Virenscan"), icon: "shield", sizes: ["s", "m"], month: false, html: status },
  };
})();
