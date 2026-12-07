// The reading view.
//
// Each spine document is loaded into a sandboxed iframe at its real path inside the
// book, so the book's own relative URLs, CSS, images and fonts work untouched. The frame
// is same-origin (so this script can style and measure it) but deliberately has no
// allow-scripts: 124 of these books came from PDFs off the open web, and they get to
// supply text, not behaviour.
import { S } from "./strings.js";
import * as POS from "./position.js";

const $ = (s, r = document) => r.querySelector(s);
const el = (t, c, x) => { const n = document.createElement(t); if (c) n.className = c;
                          if (x !== undefined) n.textContent = x; return n; };

/** The element that actually scrolls a document.
 *
 * documentElement in standards mode, BODY in quirks mode -- and these books land in
 * quirks mode on the phone. Their chapters carry no DOCTYPE, and the Android WebView
 * will not render application/xhtml+xml at all (it offers it as a download), so the
 * app has to serve them as text/html where the desktop serves XHTML.
 *
 * The failure that cost an evening: scrollWidth READS correctly in quirks mode while
 * scrollLeft WRITES to nothing. So the pager measured the right number of pages, the
 * counter advanced with every tap, and the text never moved -- until the last page,
 * when it rolled into the next chapter. Nothing errored anywhere.
 *
 * scrollingElement is right in both modes, so this is not a phone workaround sitting
 * beside a desktop path; it is the correct way to ask. */
const scrollerOf = (d) => d.scrollingElement || d.documentElement;

const frame = $("#page");
const bookId = new URLSearchParams(location.search).get("b");
/** Where "back" goes.
 *
 * The covers shelf by default. But a book opened from the physical shelf should
 * return to itself standing open on the stage, not to the top of a different
 * page -- you put a book down where you picked it up. The shelf says so with
 * `from=shelf` when it launches, and that is the only thing this file needs to
 * know about it. */
const BACK = new URLSearchParams(location.search).get("from") === "shelf" && bookId
  ? "/shelf?open=" + encodeURIComponent(bookId)
  : "/";

let book = null;        // the /api/book payload
let spineIndex = 0;
let page = 0, pages = 1, step = 1;
let idx = null;         // character index of the document now showing
let pending = null;     // a saved position waiting for its document to load
let furthest = null;    // the furthest any device has reached in this book
let marks = [];
let restoring = false;  // suppresses saving while a restore is being applied

const DEFAULTS = {
  font: "dyslexic", size: 19, line: 1.65, letter: 0.02, word: 0.08,
  margin: 44, measure: 38, align: "left", theme: "dark", mode: "paged",
  wpm: 220,
};
const WORD_CHARS = 5.5;   // mean characters per word including the following space
let st = { ...DEFAULTS };

const FONT_STACK = {
  dyslexic: `"OpenDyslexic", Verdana, sans-serif`,
  serif: `Georgia, "Iowan Old Style", "Times New Roman", serif`,
  sans: `system-ui, "Segoe UI", Helvetica, Arial, sans-serif`,
};

/* ---------- settings, server-side so a new device inherits them ---------- */

async function loadSettings() {
  try {
    const got = await fetch("/api/settings").then((r) => r.json());
    st = { ...DEFAULTS, ...(got.reader || {}) };
  } catch { st = { ...DEFAULTS }; }
  document.documentElement.dataset.theme = st.theme;
  document.body.dataset.mode = st.mode;
}

let saveTimer = 0;
function saveSettings() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    fetch("/api/settings", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reader: st }),
    }).catch(() => { /* reading must not stop because a setting did not save */ });
  }, 400);
}

/* ---------- the stylesheet injected into each chapter ---------- */

function themeInk() {
  const cs = getComputedStyle(document.documentElement);
  return { ink: cs.getPropertyValue("--ink").trim(),
           dim: cs.getPropertyValue("--ink-dim").trim(),
           bg: cs.getPropertyValue("--bg").trim(),
           accent: cs.getPropertyValue("--accent").trim(),
           line: cs.getPropertyValue("--line").trim() };
}

/* The stylesheet injected into the book's own document.

   Everything that decides geometry is marked !important, and that is the whole point.
   Calibre writes a body tagged class="calibre", and its stylesheet sets padding-left,
   padding-right and a 5pt margin on that class. A class selector beats a bare element
   selector, so without !important the book quietly won: the padding went to 0 and a
   5pt margin appeared in its place.

   That is not a cosmetic loss. The column box then measured (viewport - 13px) rather
   than (viewport - 2*margin), so the real column pitch came out 75px wider than the
   pitch the pager steps by, and the error accumulated -- by page four you were looking
   at one column and a sliver of its neighbour.

   Careful with comments inside the returned template literal: a backtick there ends
   the string rather than quoting anything, and the file still passes `node --check`
   while failing to load in a browser. Prose about CSS belongs out here. */
function sheet() {
  const c = themeInk();
  const W = frame.clientWidth, H = frame.clientHeight;
  // The margin is a desktop number. On a 375px phone, 44px a side leaves about seven
  // words to a line, so it is capped at a share of the viewport instead.
  const pad = Math.max(10, Math.min(st.margin, Math.round(W * 0.085)));
  const colW = Math.max(120, W - pad * 2);
  const paged = st.mode === "paged";
  // In scroll mode the line length is capped in `em`, because a column measured in
  // pixels changes meaning every time the type size changes.
  const maxMeasure = `${st.measure}em`;

  return `
@font-face{font-family:"OpenDyslexic";src:url("/fonts/OpenDyslexic-Regular.woff2") format("woff2");font-weight:400;font-style:normal;font-display:block}
@font-face{font-family:"OpenDyslexic";src:url("/fonts/OpenDyslexic-Bold.woff2") format("woff2");font-weight:700;font-style:normal;font-display:block}
@font-face{font-family:"OpenDyslexic";src:url("/fonts/OpenDyslexic-Italic.woff2") format("woff2");font-weight:400;font-style:italic;font-display:block}
@font-face{font-family:"OpenDyslexic";src:url("/fonts/OpenDyslexic-BoldItalic.woff2") format("woff2");font-weight:700;font-style:italic;font-display:block}

/* Books declare font-family on body, on p, and inline on spans. Setting it on the root
   alone loses to every one of those, so the override is matched against everything and
   marked !important -- which beats an inline style that is not itself !important. */
html,body,body *:not(pre):not(pre *):not(code):not(code *):not(kbd):not(samp):not(tt) {
  font-family:${FONT_STACK[st.font] || FONT_STACK.serif} !important;
}
pre,pre *,code,code *,kbd,samp,tt { font-family:ui-monospace,"Cascadia Mono",Consolas,monospace !important; }

/* Paged mode needs html to be exactly the viewport, because the column box is
   measured from it. Scroll mode does NOT, and asking for height:100% with
   overflow-y:auto there made html a scroll container of its own rather than
   letting the document scroll the way every other page in the world does.
   The Android WebView will not touch-scroll that: programmatic scrolling worked
   -- Auto advanced the text perfectly well -- while a finger did nothing at all,
   which is the signature of the scroller not being the one the browser hands
   touches to. Height auto, no overflow-y, and the viewport scrolls itself. */
html { ${paged ? "height:100%;overflow:hidden;" : "height:auto;overflow-x:hidden;"}
       background:${c.bg}; -webkit-text-size-adjust:100%; }
/* Geometry the pager depends on is not negotiable by the book -- see sheet() above. */
body {
  margin:0 ${paged ? "" : "auto"} !important;
  padding:${pad}px !important;
  box-sizing:border-box !important;
  width:auto !important;
  background:${c.bg} !important;
  color:${c.ink} !important;
  font-size:${st.size}px !important;
  line-height:${st.line} !important;
  letter-spacing:${st.letter}em !important;
  word-spacing:${st.word}em !important;
  text-align:${st.align} !important;
  hyphens:${st.align === "justify" ? "auto" : "manual"};
  ${paged
    ? `height:100%;max-width:none !important;` +
      `column-width:${colW}px !important;column-gap:${pad * 2}px !important;` +
      `column-fill:auto !important;`
    : `max-width:${maxMeasure};height:auto;`}
}
p,div,span,li,blockquote,td { line-height:inherit !important; }
h1,h2,h3,h4,h5,h6 { line-height:1.25 !important; color:${c.ink} !important;
                    letter-spacing:0 !important; break-inside:avoid; }
img,svg,video,table { max-width:100% !important; height:auto !important; }
img { break-inside:avoid; }
a,a * { color:${c.accent} !important; }
hr { border:0;border-top:1px solid ${c.line}; }
blockquote { color:${c.dim} !important; }
::selection { background:${c.accent}; color:${c.bg}; }
p { widows:2; orphans:2; }
`;
}

function applyStyle() {
  const d = frame.contentDocument;
  if (!d || !d.body) return;
  let tag = d.getElementById("__reader");
  if (!tag) {
    tag = d.createElement("style");
    tag.id = "__reader";
    (d.head || d.documentElement).append(tag);
  }
  tag.textContent = sheet();
}

/* ---------- pagination ---------- */

/**
 * Run once the browser has had a chance to lay the document out.
 *
 * NOT requestAnimationFrame alone. A hidden or background tab starves rAF to nothing,
 * so a book opened in a background tab would load its text, style it, and then never
 * paginate -- no page count, no position saved, and no error anywhere to say why. The
 * timer is the safety net; whichever fires first wins.
 */
function afterLayout(fn) {
  let done = false;
  const once = () => { if (!done) { done = true; fn(); } };
  requestAnimationFrame(once);
  setTimeout(once, 150);
}

/** The real distance from one column to the next, read off the laid-out page.

    This used to be assumed: one column is (viewport - 2*margin) wide with a 2*margin
    gap, so a page is exactly the viewport width. The arithmetic is right, but it is
    only true while the book's own stylesheet leaves the padding alone -- and the one
    that did not drifted 75px a page with nothing to say so. Measuring costs one
    getComputedStyle per layout and cannot be wrong in the same silent way.

    Note clientWidth INCLUDES padding, so the padding comes back off to get the column
    box itself. */
function pageGeom() {
  const d = frame.contentDocument;
  const b = d && d.body;
  const w = frame.clientWidth;
  if (!b) return { step: w, gap: 0 };
  const cs = getComputedStyle(b);
  const gap = parseFloat(cs.columnGap) || 0;
  const col = b.clientWidth
    - (parseFloat(cs.paddingLeft) || 0)
    - (parseFloat(cs.paddingRight) || 0);
  const pitch = col + gap;
  // If a book has mangled the layout badly enough to make the pitch nonsense, step by
  // the viewport rather than scroll to nowhere. A wrong page beats a blank one.
  return (pitch > 40 && pitch < w * 3) ? { step: pitch, gap } : { step: w, gap };
}

function measure() {
  const d = frame.contentDocument;
  if (!d) return;
  if (st.mode !== "paged") { pages = 1; step = 1; return; }
  const g = pageGeom();
  step = g.step;
  // The last column carries no trailing gap, so the gap goes back on before dividing;
  // without it a document of exactly n pages measures a hair under n and rounds down.
  const total = scrollerOf(d).scrollWidth;
  pages = Math.max(1, Math.round((total + g.gap) / step));
}

function show(p) {
  const d = frame.contentDocument;
  if (!d) return;
  page = Math.max(0, Math.min(pages - 1, p));
  if (st.mode === "paged") scrollerOf(d).scrollLeft = page * step;
  paint();
  savePosition();
}

function paint() {
  const ch = currentChapter();
  markEnds();
  $("#where").textContent = ch ? ch.label : "";
  $("#pages").textContent = st.mode === "paged"
    ? `${S.page} ${page + 1} / ${pages} · ${bookPercent()}%`
    : `${bookPercent()}%`;
  // The LAST chapter at or before this document, not the first -- find() returns the
  // earliest match, which pinned the menu to the opening chapter for the whole book.
  const opts = [...$("#chap").options].filter((o) => Number(o.value) <= spineIndex);
  const opt = opts[opts.length - 1];
  if (opt && $("#chap").value !== opt.value) $("#chap").value = opt.value;
}

function currentChapter() {
  // Null before the first chapter starts: the front matter is not the prologue, and
  // labelling a title page "PROLOGUE" is a small lie that costs nothing to avoid.
  let best = null;
  for (const c of book.chapters) if (c.spine <= spineIndex) best = c;
  return best;
}

function bookPercent() {
  const within = pages > 1 ? page / (pages - 1) : 0;
  const n = book.spine.length;
  return Math.round(((spineIndex + within) / n) * 100);
}

/* ---------- where we are, and remembering it ---------- */

function currentOffset() {
  if (!idx || !idx.total) return 0;
  return st.mode === "paged"
    ? POS.firstOffsetOnPage(idx, page, step)
    : POS.firstOffsetBelow(idx, scrollerOf(frame.contentDocument).scrollTop);
}

function goToOffset(off) {
  if (!idx) return;
  if (st.mode === "paged") {
    const p = POS.pageOf(idx, off, step);
    show(p === null ? 0 : p);
  } else {
    const t = POS.topOf(idx, off);
    if (t !== null) scrollerOf(frame.contentDocument).scrollTop = Math.max(0, t - 40);
    paint();
  }
}

function positionPayload() {
  return {
    spine: spineIndex,
    offset: currentOffset(),
    hash: (book.spine[spineIndex] || {}).hash || "",
    percent: bookPercent() / 100,
  };
}

let saveTimer2 = 0;
function savePosition(now = false) {
  if (!book || restoring) return;
  clearTimeout(saveTimer2);
  const fire = () => {
    const body = JSON.stringify(positionPayload());
    const url = "/api/position/" + bookId;
    if (now && navigator.sendBeacon) {
      // A phone browser is killed without warning. sendBeacon is the only send that
      // survives the page going away; fetch from a pagehide handler is cancelled.
      //
      // A STRING and not a Blob. The app answers these in its own process and has
      // to move the payload into the query string before the call returns, because
      // the WebView hands its route table no request body -- and a Blob cannot be
      // read synchronously, so one arrived empty and saved a real place as zeros.
      // The cost is that the Content-Type is text/plain rather than application/json;
      // neither side reads it, both parse the bytes.
      navigator.sendBeacon(url, body);
    } else {
      fetch(url, { method: "POST", headers: { "Content-Type": "application/json" },
                   body, keepalive: true }).catch(() => {});
    }
  };
  if (now) fire(); else saveTimer2 = setTimeout(fire, 900);
}

addEventListener("pagehide", () => savePosition(true));
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") savePosition(true);
});

/** Apply a saved position once its document is on screen. */
function applyPending() {
  const want = pending;
  pending = null;
  if (!want) return;
  restoring = true;
  const liveHash = (book.spine[spineIndex] || {}).hash || "";
  if (want.hash && liveHash && want.hash !== liveHash) {
    // The document is not the one the position was taken in -- the book has been
    // re-converted or re-processed. The character offset would now land somewhere
    // arbitrary, so fall back to the proportional position AND SAY SO, rather than
    // dropping you into the wrong scene without a word.
    const within = Math.max(0, Math.min(1, want.percent * book.spine.length - want.spine));
    goToOffset(Math.round(within * idx.total));
    notice(S.positionStale, null, null);
  } else {
    goToOffset(want.offset);
  }
  restoring = false;
}

/* ---------- the notice bar ---------- */

function notice(text, actionLabel, onAction) {
  $("#notice-text").textContent = text;
  const go = $("#notice-go");
  go.hidden = !actionLabel;
  if (actionLabel) {
    go.textContent = actionLabel;
    go.onclick = () => { $("#notice").hidden = true; onAction && onAction(); };
  }
  $("#notice").hidden = false;
}
$("#notice-no").onclick = () => { $("#notice").hidden = true; };

/* ---------- bookmarks ---------- */

async function loadMarks() {
  try { marks = await fetch("/api/bookmarks/" + bookId).then((r) => r.json()); }
  catch { marks = []; }
}

async function addMark() {
  if (!idx) return;
  const off = currentOffset();
  const body = {
    spine: spineIndex, offset: off,
    hash: (book.spine[spineIndex] || {}).hash || "",
    snippet: POS.textFrom(idx, off, 90),
  };
  const r = await fetch("/api/bookmarks/" + bookId, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }).then((x) => x.json()).catch(() => null);
  if (!r || !r.ok) return;
  marks.push({ id: r.id, ...body, created: new Date().toISOString() });
  const b = $("#mark");
  b.textContent = S.bookmarked;
  setTimeout(() => { b.textContent = S.bookmark; }, 1400);
}

function chapterLabelFor(spine) {
  let best = null;
  for (const c of book.chapters) if (c.spine <= spine) best = c;
  return best ? best.label : "";
}

function renderMarks() {
  const host = $("#marks-list");
  host.textContent = "";
  $("#marks-note").textContent = marks.length ? S.marksShared : "";
  if (!marks.length) {
    host.append(el("p", "empty", S.noMarks));
    return;
  }
  for (const m of [...marks].sort((a, b) => a.spine - b.spine || a.offset - b.offset)) {
    const row = el("div", "mark");
    const jump = el("button", "jump");
    jump.type = "button";
    jump.append(el("div", "where", chapterLabelFor(m.spine) || `Part ${m.spine + 1}`));
    jump.append(el("div", "snip", m.snippet || "—"));
    const live = (book.spine[m.spine] || {}).hash || "";
    if (m.hash && live && m.hash !== live) {
      jump.append(el("div", "stale", S.markStale));
    }
    jump.onclick = () => {
      $("#marks").close();
      if (m.spine === spineIndex) goToOffset(m.offset);
      else { pending = { ...m, percent: 0 }; loadSpine(m.spine); }
    };
    const del = el("button", "del", "×");
    del.type = "button";
    del.title = S.removeMark;
    del.onclick = async () => {
      await fetch(`/api/bookmark/${m.id}/delete`, { method: "POST" }).catch(() => {});
      marks = marks.filter((x) => x.id !== m.id);
      renderMarks();
    };
    row.append(jump, del);
    host.append(row);
  }
}

$("#mark").onclick = addMark;
$("#open-marks").onclick = () => { renderMarks(); $("#marks").showModal(); };
$("#marks-close").onclick = () => $("#marks").close();
$("#marks").addEventListener("click", (e) => { if (e.target === $("#marks")) $("#marks").close(); });

/* ---------- reading on by itself ---------- */
//
// The speed is words per minute, not pixels per second. Pixels per second is a dial that
// means one thing at 14pt and something else at 22pt, so it cannot be set once and left.
// Words per minute is a property of you. Everything below converts it using the text
// actually on screen, measured rather than assumed.

let auto = false, autoRaf = 0, autoTimer = 0, autoAcc = 0, autoLast = 0;

/** Characters laid out on a given page, from the character index. */
function charsOnPage(p) {
  if (!idx || !idx.total) return 0;
  const start = POS.firstOffsetOnPage(idx, p, step);
  const end = p + 1 < pages
    ? POS.firstOffsetOnPage(idx, p + 1, step)
    : idx.total;
  return Math.max(1, end - start);
}

function setAuto(on) {
  auto = on;
  const b = $("#auto");
  b.setAttribute("aria-pressed", String(on));
  b.textContent = on ? S.autoOn : S.auto;
  cancelAnimationFrame(autoRaf);
  clearTimeout(autoTimer);
  autoRaf = autoTimer = 0;
  autoAcc = 0;
  autoLast = 0;
  if (on) (st.mode === "paged" ? schedulePage : startGlide)();
}

function schedulePage() {
  if (!auto || st.mode !== "paged") return;
  const seconds = (charsOnPage(page) / WORD_CHARS) / st.wpm * 60;
  autoTimer = setTimeout(() => {
    if (!auto) return;
    const wasPage = page, wasSpine = spineIndex;
    nextPage();
    // nextPage may have started loading the next document; that document's load
    // handler re-schedules, so only continue here if we stayed put.
    if (spineIndex === wasSpine && page !== wasPage) schedulePage();
    else if (spineIndex === wasSpine && page === wasPage) setAuto(false);  // end of book
  }, Math.max(500, seconds * 1000));
}

function startGlide() {
  const d = frame.contentDocument;
  if (!d || !idx || !idx.total) return;
  const de = scrollerOf(d);
  const scrollable = Math.max(1, de.scrollHeight - frame.clientHeight);
  // Characters per pixel of scrolling, from this document's own layout.
  const charsPerPx = idx.total / Math.max(1, de.scrollHeight);
  const pxPerSec = (st.wpm / 60) * WORD_CHARS / Math.max(0.0001, charsPerPx);

  const tick = (ts) => {
    if (!auto) return;
    const dt = autoLast ? Math.min(0.25, (ts - autoLast) / 1000) : 0;
    autoLast = ts;
    autoAcc += pxPerSec * dt;
    const whole = Math.floor(autoAcc);
    if (whole > 0) {
      autoAcc -= whole;
      de.scrollTop += whole;           // sub-pixel accumulation: it glides, not steps
      if (de.scrollTop >= scrollable - 1) {
        if (spineIndex + 1 < book.spine.length) { loadSpine(spineIndex + 1); return; }
        setAuto(false);
        return;
      }
    }
    autoRaf = requestAnimationFrame(tick);
  };
  autoRaf = requestAnimationFrame(tick);
}

/** Anything you do takes control back at once; it never fights you for the viewport. */
function stopAuto(e) {
  // ...except pressing the button that turns it on, which would switch it off again
  // in the same gesture.
  if (e && e.target && e.target.closest && e.target.closest("#auto")) return;
  if (auto) setAuto(false);
}
$("#auto").onclick = () => setAuto(!auto);
for (const ev of ["pointerdown", "wheel", "touchstart"]) {
  document.addEventListener(ev, stopAuto, { passive: true, capture: true });
}

/** The same listeners inside the frame: events in an iframe never reach its parent, so
    without these, touching the text itself would not pause anything. */
function armPauseInside(d) {
  for (const ev of ["pointerdown", "wheel", "touchstart"]) {
    d.addEventListener(ev, stopAuto, { passive: true, capture: true });
  }
}
document.addEventListener("keydown", (e) => {
  if (auto && e.key !== "Shift" && e.key !== "Control" && e.key !== "Alt") stopAuto();
}, true);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") stopAuto();
});

/* ---------- navigation ---------- */

let pendingFrag = "";

function loadSpine(i, atEnd = false, frag = "") {
  const next = Math.max(0, Math.min(book.spine.length - 1, i));
  pendingFrag = frag || "";
  // Already showing that document: no reload, just move to the anchor.
  if (next === spineIndex && idx && frame.contentDocument) {
    if (pendingFrag) goToFragment(pendingFrag);
    pendingFrag = "";
    return;
  }
  spineIndex = next;
  frame.dataset.atEnd = atEnd ? "1" : "";
  frame.src = book.spine[spineIndex].url;
}

/** Put the named anchor at the top of the page, in either reading mode. */
function goToFragment(frag) {
  const d = frame.contentDocument;
  if (!d || !frag) return false;
  const el = d.getElementById(frag) ||
             d.querySelector(`[name="${CSS.escape(frag)}"]`);
  if (!el || !idx) return false;
  // Translate the element into a character offset, so the existing machinery can
  // place it -- which also means a chapter jump and a restored position agree.
  const walker = d.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  const first = walker.nextNode();
  const node = first || el;
  let off = 0;
  for (let i = 0; i < idx.nodes.length; i++) {
    if (idx.nodes[i] === node) { off = idx.starts[i]; break; }
  }
  if (!off) {
    const r = d.createRange();
    r.selectNode(el);
    const rect = r.getBoundingClientRect();
    if (st.mode === "paged") {
      const x = rect.left + scrollerOf(d).scrollLeft;
      show(Math.max(0, Math.floor(x / step)));
    } else {
      scrollerOf(d).scrollTop = Math.max(0, rect.top + scrollerOf(d).scrollTop - 40);
      paint();
    }
    return true;
  }
  goToOffset(off);
  return true;
}

/** Top or bottom of the reflowed document. Paged mode has show(); this is its twin.

    show() only ever moves the viewport HORIZONTALLY, so in scroll mode it paints and
    saves without going anywhere -- which is why arriving from the previous chapter
    used to land at the top of it rather than at its end. */
function goEdge(which) {
  const d = frame.contentDocument;
  if (!d) return;
  const de = scrollerOf(d);
  de.scrollTop = which === "end"
    ? Math.max(0, de.scrollHeight - frame.clientHeight)
    : 0;
  paint();
  savePosition();
}

/** True when there is no more of this document below the viewport. */
function atBottom() {
  const de = scrollerOf(frame.contentDocument);
  return de.scrollTop + frame.clientHeight >= de.scrollHeight - 2;
}

/**
 * Say when scrolling can no longer get you anywhere, so the page-turn zones can
 * appear and do it instead.
 *
 * Scroll mode hides those zones, because a transparent button over the text
 * swallows the drag that is supposed to scroll it. The cost was a reader with no
 * way FORWARD: nextPage() has always moved to the next document when you reach
 * the end of this one, and on a phone there was nothing left that could call it.
 * Worst on a cover page, which is one image that does not overflow -- so there
 * was nothing to scroll and nothing to tap, and the only ways off were the
 * chapter menu or switching on Auto and waiting.
 *
 * At the ends there is no drag to protect, so the zones come back: the left one
 * when the top is already showing, the right one when the bottom is. A document
 * shorter than the window is both at once, which is exactly the cover page.
 */
function markEnds() {
  const b = document.body;
  const d = frame.contentDocument;
  const scrolling = st.mode !== "paged" && d && d.body;
  b.classList.toggle("at-top", !!scrolling && scrollerOf(d).scrollTop <= 1);
  b.classList.toggle("at-bottom", !!scrolling && atBottom());
}

/**
 * Asked on a timer, because the book's document does not report its own scrolling.
 *
 * MEASURED, not assumed: with listeners attached to the frame's document, its
 * window, its documentElement and its body at once, a scroll that moved scrollTop
 * from 0 to 1800 fired NOTHING on any of the four. The frame is sandboxed without
 * allow-scripts, so its browsing context has scripting disabled, and a listener
 * the parent hangs on it is never called.
 *
 * That is also why the percentage in the footer sits still while you scroll, and
 * why a position taken in scroll mode is only saved when something else happens --
 * `d.addEventListener("scroll", ...)` in loadSpine has never once run.
 *
 * Two reads of scrollTop every third of a second is not a cost worth optimising,
 * and it is honest about what it is: polling, because the event does not come.
 * Paged mode does not need it -- markEnds clears both classes there and returns.
 *
 * It does the rest of what the dead listener was for, too. The footer percentage
 * sat still while you scrolled a whole chapter, and your place was only written
 * when you left the page, because both hung off that event. Repainting only when
 * the position has actually MOVED keeps this to two property reads on a still
 * page, and the save still waits for you to stop rather than firing all the way
 * down.
 */
let seenAt = "";
let settleTimer = 0;
setInterval(() => {
  markEnds();
  const d = frame.contentDocument;
  if (st.mode === "paged" || !d || !d.body || !book) return;
  const where = spineIndex + ":" + Math.round(scrollerOf(d).scrollTop);
  if (where === seenAt) return;
  seenAt = where;
  paint();
  clearTimeout(settleTimer);
  settleTimer = setTimeout(savePosition, 700);
}, 300);

function nextPage() {
  if (st.mode !== "paged") {
    // At the end of the document, go on to the next one. Auto-scroll has always done
    // this; by hand it stopped dead at the end of every chapter, so the machine could
    // read the book through and you could not.
    if (atBottom()) {
      if (spineIndex + 1 < book.spine.length) loadSpine(spineIndex + 1);
      return;
    }
    scrollerOf(frame.contentDocument).scrollTop += frame.clientHeight * 0.9;
    return;
  }
  if (page + 1 < pages) show(page + 1);
  else if (spineIndex + 1 < book.spine.length) loadSpine(spineIndex + 1);
}

function prevPage() {
  if (st.mode !== "paged") {
    const de = scrollerOf(frame.contentDocument);
    if (de.scrollTop <= 1) {
      // Land at the END of the previous document, not its start: going back a page
      // should put you where you just were.
      if (spineIndex > 0) loadSpine(spineIndex - 1, true);
      return;
    }
    de.scrollTop -= frame.clientHeight * 0.9;
    return;
  }
  if (page > 0) show(page - 1);
  else if (spineIndex > 0) loadSpine(spineIndex - 1, true);
}

/* ---------- font verification ---------- */

// document.fonts.ready does NOT wait for faces nothing has asked for yet, so a check run
// against it reports italic and bold-italic as fallbacks when they are merely unrequested.
// Each face is loaded explicitly before anything is measured.
async function verifyFont() {
  const d = frame.contentDocument;
  const out = $("#fontcheck");
  if (!d || !out) return;
  if (st.font !== "dyslexic") { out.textContent = S.fontCheckOther(st.font); return; }
  const specs = ["400 20px OpenDyslexic", "700 20px OpenDyslexic",
                 "italic 400 20px OpenDyslexic", "italic 700 20px OpenDyslexic"];
  for (const s of specs) { try { await d.fonts.load(s); } catch { /* reported below */ } }
  const loaded = specs.filter((s) => d.fonts.check(s)).length;

  // A loaded font still proves nothing if the book's own CSS wins, so sample what the
  // text nodes actually resolved to.
  const w = d.createTreeWalker(d.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  let checked = 0, wrong = 0, n;
  while ((n = w.nextNode()) && checked < 60) {
    if (!n.nodeValue.trim() || !n.parentElement) continue;
    const tag = n.parentElement.tagName;
    if (["PRE", "CODE", "KBD", "SAMP", "TT", "SCRIPT", "STYLE"].includes(tag)) continue;
    const fam = getComputedStyle(n.parentElement).fontFamily;
    seen.add(fam.split(",")[0].replace(/["']/g, ""));
    checked++;
    if (!/opendyslexic/i.test(fam)) wrong++;
  }
  out.textContent = "";
  const ok = loaded === 4 && wrong === 0 && checked > 0;
  out.append(el("span", ok ? "ok" : "bad",
    ok ? S.fontCheckOk(checked) : S.fontCheckBad(wrong, checked, loaded)));
  out.append(el("br"));
  out.append(document.createTextNode(S.fontCheckDetail(loaded, [...seen].join(", ") || "—")));
}

/* ---------- frame lifecycle ---------- */

frame.addEventListener("load", () => {
  const d = frame.contentDocument;
  if (!d) return;
  applyStyle();
  // Images and the book's own CSS change the layout, so measure after they settle.
  afterLayout(() => {
    measure();
    idx = POS.buildIndex(d);
    if (pending && pending.spine === spineIndex) {
      show(0);
      applyPending();
    } else if (pendingFrag) {
      show(0);
      goToFragment(pendingFrag);
      pendingFrag = "";
      savePosition();
    } else if (st.mode === "paged") {
      show(frame.dataset.atEnd ? pages - 1 : 0);
      savePosition();
    } else {
      goEdge(frame.dataset.atEnd ? "end" : "start");
    }
    verifyFont();
    if (auto) (st.mode === "paged" ? schedulePage : startGlide)();
  });
  d.addEventListener("keydown", onKey);
  armPauseInside(d);
  d.addEventListener("click", (e) => {
    // Let the book's own internal links work; ignore external ones.
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    e.preventDefault();
    const href = a.getAttribute("href") || "";
    if (/^(https?:|mailto:)/i.test(href)) return;
    const url = new URL(href, d.baseURI);
    const hit = book.spine.findIndex((s) => url.pathname === s.url);
    if (hit >= 0) loadSpine(hit);
  });
  // There was a `d.addEventListener("scroll", ...)` here and it never once ran.
  // The frame is sandboxed without allow-scripts, so its browsing context has
  // scripting disabled and a listener the parent hangs on it is never called --
  // measured on the document, the window, the documentElement and the body at
  // once, with scrollTop moving 0 to 1800 and nothing firing on any of them.
  // watchScroll below does the job instead, by asking.
  //
  // (The scroll position was never treated as you taking over, in any case:
  // auto-scroll produces a continuous stream of it. Only a pointer, wheel, touch
  // or key stops Auto.)
});

function onKey(e) {
  if (e.target && /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
  const k = e.key;
  if (k === "ArrowRight" || k === "PageDown" || k === " ") { e.preventDefault(); nextPage(); }
  else if (k === "ArrowLeft" || k === "PageUp") { e.preventDefault(); prevPage(); }
  else if (k === "Home") { if (st.mode === "paged") show(0); else goEdge("start"); }
  else if (k === "End") { if (st.mode === "paged") show(pages - 1); else goEdge("end"); }
  else if (k === "Escape") location.href = BACK;
}
document.addEventListener("keydown", onKey);

let rz = 0;
addEventListener("resize", () => {
  clearTimeout(rz);
  rz = setTimeout(() => {
    const was = pages > 1 ? page / (pages - 1) : 0;
    // Re-find the exact character, rather than the same page number: a narrower window
    // means more pages, so page 14 of 30 is not page 14 of 46.
    const off = currentOffset();
    applyStyle();
    measure();
    idx = POS.buildIndex(frame.contentDocument);
    if (idx.total) goToOffset(off);
    else show(Math.round(was * (pages - 1)));
  }, 160);
});

$("#prev").onclick = prevPage;
$("#next").onclick = nextPage;

/* ---------- the type panel ---------- */

function control(label, node) {
  const l = el("label", null, label);
  return [l, node];
}

function slider(key, min, max, stepv, fmt) {
  const i = el("input"); i.type = "range";
  i.min = min; i.max = max; i.step = stepv; i.value = st[key];
  const v = el("span", "val", fmt(st[key]));
  i.oninput = () => {
    const off = currentOffset();
    st[key] = parseFloat(i.value);
    v.textContent = fmt(st[key]);
    applyStyle();
    measure();
    goToOffset(off);
    saveSettings();
    if (auto) setAuto(true);   // re-derive the pace from the new layout or speed
  };
  return [i, v];
}

function segmented(key, opts, after) {
  const box = el("div", "seg");
  // Which setting, and which value: so a row can be styled as what it chooses
  // rather than only labelled with it. The theme buttons are painted in their own
  // page and ink, and the font buttons are set in their own typeface -- a swatch
  // you can read beats a word you have to try.
  box.dataset.key = key;
  for (const [val, label] of opts) {
    const b = el("button", null, label);
    b.type = "button";
    b.dataset.val = val;
    // Set from FONT_STACK rather than named again in CSS: one list of what each
    // font actually is, so a button cannot be shown in a face the reader will not use.
    if (key === "font" && FONT_STACK[val]) b.style.fontFamily = FONT_STACK[val];
    b.setAttribute("aria-pressed", String(st[key] === val));
    b.onclick = () => {
      st[key] = val;
      [...box.children].forEach((c) =>
        c.setAttribute("aria-pressed", String(c === b)));
      after && after();
      saveSettings();
    };
    box.append(b);
  }
  return box;
}

function buildType() {
  const g = $("#type-grid");
  g.textContent = "";
  const restyle = () => {
    const off = currentOffset();
    applyStyle();
    measure();
    goToOffset(off);          // the same WORD, not the same page number
    verifyFont();
  };

  const add = (label, node, val) => {
    g.append(el("label", null, label), node, val || el("span", "val", ""));
  };

  add(S.font, segmented("font", [["dyslexic", S.fonts.dyslexic], ["serif", S.fonts.serif],
                                 ["sans", S.fonts.sans]], restyle));
  add(S.typeSize, ...slider("size", 13, 34, 1, (v) => `${v}px`));
  add(S.typeLine, ...slider("line", 1.2, 2.4, 0.05, (v) => v.toFixed(2)));
  add(S.typeLetter, ...slider("letter", 0, 0.14, 0.005, (v) => `${v.toFixed(3)}em`));
  add(S.typeWord, ...slider("word", 0, 0.5, 0.01, (v) => `${v.toFixed(2)}em`));
  add(S.typeMargin, ...slider("margin", 8, 180, 2, (v) => `${v}px`));
  add(S.typeMeasure, ...slider("measure", 18, 70, 1, (v) => `${v}em`));
  add(S.typeAlign, segmented("align", [["left", S.alignLeft], ["justify", S.alignJustify]],
                             restyle));
  // 900, not 600. 600 was a guess at a comfortable ceiling and it is Chris's to
  // set; the slider's bounds are the only thing that limits it, since nothing
  // clamps the stored value and the pacing is a plain conversion either way.
  add(S.autoSpeed, ...slider("wpm", 80, 900, 10, (v) => S.wpm(v)));
  add(S.theme, segmented("theme", [["dark", S.themes.dark], ["sepia", S.themes.sepia],
                                   ["light", S.themes.light]], () => {
    document.documentElement.dataset.theme = st.theme;
    restyle();
  }));
  $("#type-why").textContent = S.autoWhy;
  add(S.mode, segmented("mode", [["paged", S.modePaged], ["scroll", S.modeScroll]], () => {
    // st.mode is already the NEW value by the time this runs, while the page is still
    // laid out the OLD way -- so the offset has to be read the other way round. This
    // is a two-way switch, so "the other one" is exact rather than a guess.
    const wasPaged = st.mode !== "paged";
    const d = frame.contentDocument;
    const off = (idx && idx.total && d)
      ? (wasPaged ? POS.firstOffsetOnPage(idx, page, step)
                  : POS.firstOffsetBelow(idx, scrollerOf(d).scrollTop))
      : 0;
    document.body.dataset.mode = st.mode;
    applyStyle();
    afterLayout(() => {
      measure();
      idx = POS.buildIndex(frame.contentDocument);
      // Re-find the character, never the page number: the two layouts do not agree on
      // what page anything is on, and switching modes used to drop you at the top of
      // the chapter.
      if (idx.total && off) goToOffset(off);
      else show(0);
      savePosition();
    });
  }));
}

$("#open-type").onclick = () => { buildType(); verifyFont(); $("#type").showModal(); };
$("#type-close").onclick = () => $("#type").close();
$("#type").addEventListener("click", (e) => { if (e.target === $("#type")) $("#type").close(); });

/* ---------- boot ---------- */

(async () => {
  if (!bookId) { location.href = "/"; return; }
  $("#back").href = BACK;
  await loadSettings();
  book = await fetch("/api/book/" + bookId).then((r) => {
    if (!r.ok) throw new Error("no such book");
    return r.json();
  }).catch(() => null);
  if (!book) { document.body.textContent = S.failed; return; }

  document.title = `${book.title} — ${S.appName}`;
  $("#bk-title").textContent = book.title;
  $("#bk-author").textContent = book.author;

  const sel = $("#chap");
  for (const c of book.chapters) {
    const o = el("option", null, (c.depth ? "  ".repeat(c.depth) : "") + c.label);
    o.value = String(c.spine);
    o.dataset.i = String(c.i ?? 0);
    sel.append(o);
  }
  if (!book.chapters_from_toc) {
    sel.title = S.noToc;
  }

  const [pos] = await Promise.all([
    fetch("/api/position/" + bookId).then((r) => r.json()).catch(() => ({})),
    loadMarks(),
  ]);
  furthest = pos.furthest || null;
  // Nobody has said who is reading, so the server is refusing to file a page turn
  // under a guess. Said out loud, with the way out: a reader that silently stops
  // saving your place is the worst possible way for this to be true.
  if (pos.pick) notice(S.readers.elsewhere, S.readers.who, () => {
    location.href = "/";
  });
  $("#mark").textContent = S.bookmark;
  sel.onchange = () => {
    const c = book.chapters[Number(sel.selectedOptions[0].dataset.i)];
    loadSpine(c ? c.spine : Number(sel.value), false, c ? c.frag : "");
    // Hand focus back. A focused <select> eats arrow keys to change its own selection,
    // so without this the next page turn silently jumps a chapter instead.
    sel.blur();
    frame.focus();
  };

  if (pos.mine) {
    pending = pos.mine;
    loadSpine(pos.mine.spine);
  } else {
    loadSpine(0);
  }

  // Another device got further. Offer, do not decide: last-write-wins would quietly
  // throw away whichever session happened to finish second.
  // Also when there is NO position on this device. Picking a book up on a device you
  // have never read it on is the case the handoff exists for, and requiring an existing
  // position here meant the prompt never appeared in exactly that case.
  const behind = !furthest ? false
    : !pos.mine
    || furthest.spine > pos.mine.spine
    || (furthest.spine === pos.mine.spine && furthest.offset > pos.mine.offset);
  if (furthest && !furthest.is_this_device && behind) {
    notice(S.furtherOn(furthest.device, Math.round(furthest.percent * 100)),
           S.jumpThere, () => {
             pending = furthest;
             if (furthest.spine === spineIndex) applyPending();
             else loadSpine(furthest.spine);
           });
  }
})();
