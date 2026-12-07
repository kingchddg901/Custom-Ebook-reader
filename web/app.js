// The shelf. No framework and no build step -- it is served straight from disk.
import { S } from "./strings.js";

const $ = (sel, root = document) => root.querySelector(sel);

// The cover URL carries a token that changes when the art does. Covers are served with
// max-age=604800, so without it a replaced cover stays invisible for a week: the URL
// never changes, the browser never asks, and the ETag never gets to answer. A book with
// no token (a tile, or an older index) just gets the plain URL.
const coverUrl = (b, extra = "") =>
  "/api/cover/" + b.id + (b.cover_v ? "?v=" + encodeURIComponent(b.cover_v) : "") + extra;
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
};

// localStorage can be empty or throw (private window, blocked site data), and the shelf
// has to render correctly without it, so every access is guarded.
const store = {
  get(k, dflt) {
    try { const v = localStorage.getItem("shelf:" + k); return v === null ? dflt : v; }
    catch { return dflt; }
  },
  set(k, v) { try { localStorage.setItem("shelf:" + k, v); } catch { /* fine */ } },
};

const state = {
  books: [], counts: null, report: null, recent: [], byId: new Map(),
  readers: [], reader: null, readerName: "", recentTotal: 0,
  group: store.get("group", "series"),
  sort: store.get("sort", "reading"),
  genre: store.get("genre", ""),
  hideTieIns: store.get("hideTieIns", "0") === "1",
  // The order pill is drawn over the top-left of the cover art, which matters once
  // the covers are designed frames rather than publisher scans. Off by default:
  // the number is how you navigate a 270-volume reading order.
  hideOrderBadge: store.get("hideOrderBadge", "0") === "1",
  query: "",
};

/* ---------- sorting and grouping ---------- */

const collate = new Intl.Collator("en-GB", { numeric: true, sensitivity: "base" });
const primaryAuthor = (b) => (b.author || "").split("&")[0].trim() || "Unknown";

// Nulls last: an unnumbered omnibus belongs after the numbered run, not before it.
const byOrder = (a, b) => {
  const x = a.order_num, y = b.order_num;
  if (x === null && y === null) return collate.compare(a.title, b.title);
  if (x === null) return 1;
  if (y === null) return -1;
  return x - y || collate.compare(a.title, b.title);
};

const SORTS = {
  reading: (a, b) => collate.compare(a.series, b.series) || byOrder(a, b),
  title: (a, b) => collate.compare(a.title, b.title),
  author: (a, b) => collate.compare(primaryAuthor(a), primaryAuthor(b)) || byOrder(a, b),
  series: (a, b) => collate.compare(a.series, b.series) || byOrder(a, b),
  added: (a, b) => b.added - a.added,
  length: (a, b) => (b.chars || 0) - (a.chars || 0),
};

const GROUPERS = {
  // A sub-series becomes another level under its series, using the same separator the
  // folder tree already uses. Star Wars is seven era folders holding 268 books, and
  // the era is where a book sits on disk rather than how it is read; the titles carry
  // the finer grouping, so the shelf can show it without anything moving.
  //
  // Books with no sub-series keep the bare series as their key, which sorts before the
  // longer ones -- so an era's loose novels come first, then its named runs.
  series: (b) => (b.subseries ? b.series + "\\" + b.subseries : b.series),
  genre: (b) => b.genre,
  author: (b) => primaryAuthor(b),
  none: () => null,
};

function visible() {
  const q = state.query.trim().toLowerCase();
  return state.books.filter((b) => {
    if (state.genre && b.genre !== state.genre) return false;
    if (state.hideTieIns && b.tags.includes("tie-in")) return false;
    if (!q) return true;
    return (b.title + " " + b.author + " " + b.series + " " + b.order)
      .toLowerCase().includes(q);
  });
}

/* ---------- drawing a book ---------- */

function artFor(b) {
  const art = el("div", "art");
  if (b.cover === "tile") {
    const t = el("div", "tile");
    t.style.setProperty("--hue", b.accent);
    // The order sits in the header row rather than floating over the tile. An absolute
    // numeral has to be tuned around every title and author length; a flex row cannot
    // overlap anything, across all 128 of these, whatever is in them.
    const head = el("div", "t-head");
    head.append(el("span", "t-series", b.series.replace(/\\/g, " — ")));
    if (b.order) head.append(el("span", "t-order", b.order));
    t.append(head);
    t.append(el("div", "t-rule"));
    t.append(el("div", "t-title", b.title));
    t.append(el("div", "t-author", b.author));
    art.append(t);
  } else {
    const img = el("img");
    img.loading = "lazy";
    img.decoding = "async";
    img.alt = "";
    img.src = coverUrl(b);
    // A cover that fails to load used to become a tile immediately and permanently,
    // with a reason that read like the book had no art. That turned a transient
    // loading failure into something indistinguishable from a missing cover, and hid
    // a real regression: whole series looked as though they had lost their covers.
    // Retry once, and if it still fails say what actually happened.
    let tried = 0;
    img.addEventListener("error", () => {
      if (++tried === 1) {
        setTimeout(() => { img.src = coverUrl(b, "#retry"); }, 400);
        return;
      }
      b.cover = "tile";
      b.cover_why = S.coverLoadFailed;
      art.replaceWith(artFor(b));
      console.warn("cover failed twice:", b.title, b.id);
    }, { once: false });
    art.append(img);
    if (b.order && !state.hideOrderBadge) art.append(el("div", "badge", b.order));
  }
  return art;
}

function bookNode(b) {
  const n = el("button", "book");
  n.type = "button";
  n.setAttribute("aria-label", `${b.title} — ${b.author}`);
  n.append(artFor(b));
  const m = el("div", "meta");
  m.append(el("div", "t", b.title));
  m.append(el("div", "a", b.author));
  n.append(m);
  n.addEventListener("click", () => openSheet(b));
  return n;
}

/* ---------- continue reading ---------- */

// Deliberately NOT filtered by genre, group or the tie-in toggle: this row is what you
// were actually reading, and a shortcut that hides the book you want because a filter
// is set somewhere else is worse than no shortcut. It does hide while you are
// searching, since then you are hunting for something specific.
function continueNode(entry) {
  const b = state.byId.get(entry.id);
  if (!b) return null;
  const pct = Math.round(entry.percent);
  const n = el("button", "book cont");
  n.type = "button";
  n.setAttribute("aria-label", S.continueAria(b.title, pct));
  n.append(artFor(b));
  // "prog", not "bar": .bar is already the shelf control bar, and its 9px of
  // vertical padding silently held this to 18px instead of 3.
  const bar = el("div", "prog");
  const fill = el("i");
  // Floored at 2% so a book you have only just opened still shows a mark rather than
  // an empty track that reads as "nothing saved".
  fill.style.width = Math.max(2, Math.min(100, entry.percent)) + "%";
  bar.append(fill);
  n.append(bar);
  const m = el("div", "meta");
  m.append(el("div", "t", b.title));
  m.append(el("div", "a", entry.on_this_device
    ? S.percentIn(pct)
    : S.percentElsewhere(pct, entry.device)));
  n.append(m);
  // Straight into the book. The sheet is for deciding; this row is for resuming.
  n.addEventListener("click", () => {
    location.href = "/read?b=" + encodeURIComponent(b.id);
  });
  // A sibling, not a child: the card IS a <button>, and a button inside a button is
  // not markup a browser will give you back the way you wrote it.
  const wrap = el("div", "cont-wrap");
  const x = el("button", "cont-x", "\u00d7");
  x.type = "button";
  x.title = S.forgetOne;
  x.setAttribute("aria-label", `${S.forgetOne}: ${b.title}`);
  x.addEventListener("click", async (e) => {
    e.stopPropagation();
    await forget(b.id);
  });
  wrap.append(n, x);
  return wrap;
}

function continueRow() {
  if (state.query || !state.recent.length) return null;
  const strip = el("div", "strip");
  for (const e of state.recent) {
    const node = continueNode(e);
    if (node) strip.append(node);
  }
  if (!strip.children.length) return null;
  const head = el("h2", "group cont-head");
  head.append(el("span", null, S.continueReading));
  head.append(el("span", "n", S.nBooks(strip.children.length)));
  const clear = el("button", "cont-clear", S.clearHistory);
  clear.type = "button";
  clear.title = S.clearHistoryWhy;
  clear.addEventListener("click", () => forget(null));
  head.append(clear);
  const sec = el("section", "continue");
  sec.append(head, strip);
  return sec;
}

/**
 * Forget a saved place -- one book's, or every one of them.
 *
 * The count in the warning is the number of PLACES, which is not the number of cards:
 * the row shows twelve at most and the clear takes the lot, so quoting what is on
 * screen would understate what the button does. It comes back from the server, so the
 * message afterwards is what actually happened rather than what was asked for.
 */
async function forget(bookId) {
  const who = S.readers.as(state.readerName);
  if (bookId === null) {
    const n = state.recentTotal ?? state.recent.length;
    if (!n) return alert(S.forgotNone);
    if (!confirm(S.clearHistoryWarn(n, who))) return;
  } else {
    const b = state.byId.get(bookId);
    if (!confirm(`${S.forgetOne}: ${b ? b.title : bookId}?`)) return;
  }
  const r = await fetch("/api/continue/clear", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(bookId ? { book: bookId } : {}),
  }).then((x) => x.json()).catch(() => ({ ok: false }));
  if (!r.ok) return alert(r.pick ? S.readers.elsewhere : S.readers.failed);
  await reloadRecent();
  render();
}

async function reloadRecent() {
  const cont = await fetch("/api/continue").then((r) => r.json()).catch(() => []);
  state.recent = Array.isArray(cont) ? cont : [];
  state.recentTotal = state.recent.length;
}

/* ---------- who is reading ---------- */

async function loadReaders() {
  const d = await fetch("/api/readers").then((r) => r.json())
    .catch(() => ({ readers: [], current: null }));
  state.readers = d.readers || [];
  state.reader = d.current || null;
  state.readerName = (state.readers.find((r) => r.id === state.reader) || {}).name || "";
  const chip = $("#who-open");
  // Shown as soon as there is a name to put on it, even with one reader: it is the
  // only door to adding a second, so hiding it until there are two would mean there
  // never could be. Until then it carries no text, which is what `hidden` is for.
  chip.hidden = !state.readers.length;
  chip.textContent = S.readers.as(state.readerName);
  chip.setAttribute("aria-label", S.readers.asAria(S.readers.as(state.readerName)));
  // More than one reader and this browser has not said which. Nothing is saved until
  // it does -- the server refuses rather than guessing -- so the picker is not a
  // suggestion and comes up on its own.
  if (!state.reader && state.readers.length) openWho();
}

function whoRow(r) {
  const li = el("li", r.id === state.reader ? "me" : null);
  const pick = el("button", "who-pick");
  pick.type = "button";
  pick.append(el("span", "nm", r.name));
  pick.append(el("span", "sub", S.readers.onGo(r.books)));
  pick.disabled = r.id === state.reader;
  pick.addEventListener("click", () => readerAction("choose", { id: r.id }));
  const ren = el("button", "ghost small", S.readers.rename);
  ren.type = "button";
  ren.addEventListener("click", () => {
    const name = prompt(S.readers.renamePrompt(r.name), r.name);
    if (name && name.trim() && name.trim() !== r.name) {
      readerAction("rename", { id: r.id, name: name.trim() }, false);
    }
  });
  li.append(pick, ren);
  if (state.readers.length > 1) {
    const rm = el("button", "ghost small danger", S.readers.remove);
    rm.type = "button";
    rm.addEventListener("click", () => {
      if (confirm(S.readers.removeWarn(r.name))) readerAction("remove", { id: r.id });
    });
    li.append(rm);
  }
  return li;
}

function openWho() {
  $("#who-title").textContent = S.readers.who;
  $("#who-why").textContent = S.readers.pick;
  const list = $("#who-list");
  list.textContent = "";
  for (const r of state.readers) list.append(whoRow(r));
  $("#who-add").textContent = S.readers.add;
  const d = $("#who");
  if (!d.open) d.showModal();
}

/**
 * Do something to the readers, then start again from the top.
 *
 * `reload` rather than a repaint for anything that changes WHO you are: the whole page
 * is downstream of that cookie -- the continue row, the type size, the theme -- and a
 * partial repaint would leave one of them showing the last reader's answer. Renaming
 * is the exception, because a name is the only thing nothing else reads.
 */
async function readerAction(what, body, reload = true) {
  const r = await fetch("/api/readers/" + what, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then((x) => x.json()).catch(() => ({ ok: false }));
  if (!r.ok) {
    return alert(r.reason === "already someone" ? S.readers.taken
      : r.reason === "the only reader" ? S.readers.onlyOne : S.readers.failed);
  }
  if (reload) return location.reload();
  await loadReaders();
  openWho();
}

/* ---------- render ---------- */

function render() {
  const main = $("main");
  main.textContent = "";
  const rows = visible();
  $("#shown").textContent = S.nShown(rows.length, state.books.length);

  // Before the empty-state return: a filter that matches nothing is no reason to take
  // away the book you were reading.
  const cont = continueRow();
  if (cont) main.append(cont);

  if (!rows.length) {
    main.append(el("p", "empty", S.nothingMatches));
    return;
  }

  rows.sort(SORTS[state.sort]);
  const grid = el("div", "grid");

  const keyOf = GROUPERS[state.group];
  if (state.group === "none") {
    rows.forEach((b) => grid.append(bookNode(b)));
  } else {
    // Group in the order the active sort already produced, so "sort by title" inside
    // "group by series" still reads correctly.
    const seen = new Map();
    for (const b of rows) {
      const k = keyOf(b);
      if (!seen.has(k)) seen.set(k, []);
      seen.get(k).push(b);
    }
    const keys = [...seen.keys()].sort(collate.compare);
    for (const k of keys) {
      const h = el("h2", "group");
      h.append(el("span", null, k.replace(/\\/g, "  ›  ")));
      h.append(el("span", "n", S.nBooks(seen.get(k).length)));
      grid.append(h);
      seen.get(k).forEach((b) => grid.append(bookNode(b)));
    }
  }
  main.append(grid);
}

/* ---------- detail sheet ---------- */

function openSheet(b) {
  const dlg = $("#sheet");
  const wrap = $("#sheet-in");
  wrap.textContent = "";

  const left = el("div", "sheet-art");
  left.append(artFor(b));
  const body = el("div", "sheet-body");
  body.append(el("h3", null, b.title));
  body.append(el("p", "by", b.author));

  const dl = el("dl", "kv");
  const add = (k, v) => {
    if (v === null || v === undefined || v === "") return;
    dl.append(el("dt", null, k));
    dl.append(el("dd", null, v));
  };
  add(S.details.series, b.series.replace(/\\/g, "  ›  "));
  add(S.details.order, b.order || S.unnumbered);
  add(S.details.genre, b.genre);
  if (b.tags.length) add(S.details.tags, b.tags.join(", "));
  add(S.details.chapters, b.chapters ? String(b.chapters) : "none listed");
  add(S.details.documents, String(b.spine));
  if (b.chars) add(S.details.length, `${S.words(b.chars)} · ${S.chars(b.chars)}`);
  add(S.details.fileSize, S.mb(b.bytes));
  add(S.details.origin, b.origin);
  add(S.details.source, (b.source || "").replace(/\\/g, "  ›  "));
  add(S.details.cover,
    b.cover === "tile" ? S.coverFrom.tile(b.cover_why)
      : b.cover === "override" ? S.coverFrom.override
        : S.coverFrom.embedded(b.cover_w, b.cover_h));
  body.append(dl);

  wrap.append(left, body);
  const read = $("#sheet .primary");
  read.disabled = false;
  read.textContent = S.readBook;
  read.onclick = () => { location.href = "/read?b=" + encodeURIComponent(b.id); };
  $("#read-note").textContent = "";
  dlg.showModal();
  read.focus();
}

/* ---------- controls ---------- */

function fillSelect(sel, entries, current) {
  sel.textContent = "";
  for (const [v, label] of entries) {
    const o = el("option", null, label);
    o.value = v;
    if (v === current) o.selected = true;
    sel.append(o);
  }
}

function wire() {
  const g = $("#group"), s = $("#sort"), gen = $("#genre-sel"), q = $("#q");

  // The filter fold. CSS decides whether the button is there at all -- it is
  // display:none above 560px, where the controls sit in the bar as they always
  // have -- so this is only ever a class and a flag, never a second layout.
  const filters = $("#filters"), bar = filters.closest(".bar");
  filters.addEventListener("click", () => {
    const open = bar.classList.toggle("open");
    filters.setAttribute("aria-expanded", String(open));
  });

  fillSelect(g, Object.entries(S.group), state.group);
  fillSelect(s, Object.entries(S.sort), state.sort);
  fillSelect(gen, [["", S.all], ...state.genresList.map((x) => [x, x])], state.genre);

  g.addEventListener("change", () => { state.group = g.value; store.set("group", g.value); render(); });
  s.addEventListener("change", () => { state.sort = s.value; store.set("sort", s.value); render(); });
  gen.addEventListener("change", () => { state.genre = gen.value; store.set("genre", gen.value); render(); });

  let t = 0;
  q.placeholder = S.search;
  q.addEventListener("input", () => {
    clearTimeout(t);
    t = setTimeout(() => { state.query = q.value; render(); }, 120);
  });

  const tie = $("#tie");
  tie.textContent = S.excludeTieIns;
  tie.title = S.excludeTieInsWhy;
  tie.setAttribute("aria-pressed", String(state.hideTieIns));
  tie.addEventListener("click", () => {
    state.hideTieIns = !state.hideTieIns;
    tie.setAttribute("aria-pressed", String(state.hideTieIns));
    store.set("hideTieIns", state.hideTieIns ? "1" : "0");
    render();
  });

  const badgeOff = $("#badge-off");
  badgeOff.textContent = S.hideOrderBadge;
  badgeOff.title = S.hideOrderBadgeWhy;
  badgeOff.setAttribute("aria-pressed", String(state.hideOrderBadge));
  badgeOff.addEventListener("click", () => {
    state.hideOrderBadge = !state.hideOrderBadge;
    badgeOff.setAttribute("aria-pressed", String(state.hideOrderBadge));
    store.set("hideOrderBadge", state.hideOrderBadge ? "1" : "0");
    render();
  });

  const th = $("#theme");
  fillSelect(th, Object.entries(S.themes), store.get("theme", "dark"));
  const applyTheme = (v) => { document.documentElement.dataset.theme = v; store.set("theme", v); };
  applyTheme(store.get("theme", "dark"));
  th.addEventListener("change", () => applyTheme(th.value));

  const uf = $("#uifont");
  fillSelect(uf, [["sans", S.fonts.sans], ["dyslexic", S.fonts.dyslexic]],
    store.get("uifont", "sans"));
  const applyFont = (v) => { document.documentElement.dataset.uifont = v; store.set("uifont", v); };
  applyFont(store.get("uifont", "sans"));
  uf.addEventListener("change", () => applyFont(uf.value));

  $("#sheet-close").addEventListener("click", () => $("#sheet").close());
  $("#report-open").addEventListener("click", () => $("#report").showModal());
  $("#report-close").addEventListener("click", () => $("#report").close());

  // Click the backdrop to dismiss either dialog.
  $("#who-open").addEventListener("click", openWho);
  $("#who-close").addEventListener("click", () => $("#who").close());
  $("#who-add").addEventListener("click", () => {
    const name = prompt(S.readers.addPrompt, "");
    if (name && name.trim()) readerAction("add", { name: name.trim() });
  });
  for (const id of ["#sheet", "#report", "#who"]) {
    const d = $(id);
    d.addEventListener("click", (e) => { if (e.target === d) d.close(); });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "/" && document.activeElement !== q) { e.preventDefault(); q.focus(); }
  });
}

/* ---------- boot ---------- */

async function boot() {
  $("#brand").textContent = S.appName;
  document.title = S.appName;
  $("main").append(el("p", "empty", S.loading));
  try {
    const [lib, rep, cont] = await Promise.all([
      fetch("/api/library").then((r) => r.json()),
      fetch("/api/report").then((r) => r.json()),
      // Fails quietly. A shelf that refuses to draw because the continue row could not
      // be fetched is a worse shelf than one without the row.
      fetch("/api/continue").then((r) => r.json()).catch(() => []),
    ]);
    state.books = lib.books;
    state.counts = lib.counts;
    state.genresList = lib.genres;
    state.report = rep;
    state.byId = new Map(lib.books.map((b) => [b.id, b]));
    state.recent = Array.isArray(cont) ? cont : [];
    state.recentTotal = state.recent.length;

    $("#count").textContent =
      `${S.nBooks(lib.counts.books)} · ${lib.counts.series} series · ${lib.counts.genres} genres`;

    const problems = (rep.uncatalogued?.length || 0) + (rep.missing?.length || 0) +
      (rep.ungenred?.length || 0) + (rep.orphan_genre_keys?.length || 0) +
      (rep.broken?.length || 0);
    $("#dot").className = "dot" + (problems ? " warn" : "");
    $("#status-text").textContent = rep.lines[0];
    $("#report-body").textContent = rep.lines.join("\n") +
      (problems ? "" : "\n\n" + S.statusClean);

    // How many covers are waiting on a decision. Fails quietly: the shelf must work
    // whether or not anything has ever been fetched.
    fetch("/api/candidates").then((r) => r.json()).then((cs) => {
      const pending = cs.filter((c) => c.status === "pending").length;
      $("#covers-link").textContent = pending ? S.coversWaiting(pending) : S.coversNone;
    }).catch(() => { $("#covers-link").textContent = S.coversNone; });

    wire();
    render();
    // After the first paint, not before it: the shelf is the thing worth waiting for,
    // and who is reading only changes the row that is already drawn.
    await loadReaders();
    render();
  } catch (err) {
    $("main").textContent = "";
    $("main").append(el("p", "empty", S.failed));
    console.error(err);
  }
}

boot();
