// Where you are in a chapter, as a character offset.
//
// A position has to survive a change of font size, a resized window and a different
// device. Pixels do not. A percentage does, but 1% of a 40k-character chapter is a page
// and a half. EPUB CFI does, and is a great deal of specification whose only advantage
// over this is that other readers could understand it -- which we do not need.
//
// So: count characters. The index below is built from the DOM's text nodes, so it is a
// property of the document, not of how the document happens to be laid out right now.
// Change the type size and every character keeps its number.

const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE"]);

export function buildIndex(doc) {
  const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT, {
    acceptNode(n) {
      if (!n.nodeValue || !n.parentElement) return NodeFilter.FILTER_REJECT;
      return SKIP.has(n.parentElement.tagName)
        ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
    },
  });
  const nodes = [], starts = [];
  let total = 0, n;
  while ((n = walker.nextNode())) {
    nodes.push(n);
    starts.push(total);
    total += n.nodeValue.length;
  }
  return { doc, nodes, starts, total };
}

/** The text node and local offset holding character `off`. */
function locate(idx, off) {
  if (!idx.nodes.length) return null;
  off = Math.max(0, Math.min(off, Math.max(0, idx.total - 1)));
  let lo = 0, hi = idx.nodes.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (idx.starts[mid] <= off) lo = mid; else hi = mid - 1;
  }
  const node = idx.nodes[lo];
  return { node, local: Math.min(off - idx.starts[lo], node.nodeValue.length) };
}

export function rangeAt(idx, off) {
  const at = locate(idx, off);
  if (!at) return null;
  const r = idx.doc.createRange();
  const end = Math.min(at.local + 1, at.node.nodeValue.length);
  try {
    r.setStart(at.node, at.local);
    r.setEnd(at.node, end);
  } catch {
    return null;
  }
  return r;
}

/** See read.js:scrollerOf -- body in quirks mode, documentElement otherwise. The
 *  phone serves these chapters as text/html because the WebView cannot render
 *  XHTML, and they carry no DOCTYPE, so quirks mode is the normal case there. */
const scrollerOf = (d) => d.scrollingElement || d.documentElement;

/** Which page (column) a character sits on, or null if it has no box at all. */
export function pageOf(idx, off, pageWidth) {
  const r = rangeAt(idx, off);
  if (!r) return null;
  const rect = r.getBoundingClientRect();
  if (!rect || (!rect.width && !rect.height)) return null;
  const x = rect.left + scrollerOf(idx.doc).scrollLeft;
  return Math.max(0, Math.floor(x / pageWidth));
}

export function topOf(idx, off) {
  const r = rangeAt(idx, off);
  if (!r) return null;
  const rect = r.getBoundingClientRect();
  if (!rect || (!rect.width && !rect.height)) return null;
  return rect.top + scrollerOf(idx.doc).scrollTop;
}

/**
 * The first character on `page`.
 *
 * Binary search over character offsets -- about 18 measurements for a 300k chapter,
 * rather than walking every node. Characters with no box (inside a hidden element) are
 * treated as belonging further on, which keeps the search monotonic.
 */
export function firstOffsetOnPage(idx, page, pageWidth) {
  if (!idx.total) return 0;
  let lo = 0, hi = idx.total - 1, best = 0, guard = 0;
  while (lo <= hi && guard++ < 64) {
    const mid = (lo + hi) >> 1;
    const p = pageOf(idx, mid, pageWidth);
    if (p === null) { lo = mid + 1; continue; }
    if (p >= page) { best = mid; hi = mid - 1; } else { lo = mid + 1; }
  }
  return best;
}

/** The first character at or below `scrollTop`, for continuous-scroll mode. */
export function firstOffsetBelow(idx, scrollTop) {
  if (!idx.total) return 0;
  let lo = 0, hi = idx.total - 1, best = 0, guard = 0;
  while (lo <= hi && guard++ < 64) {
    const mid = (lo + hi) >> 1;
    const t = topOf(idx, mid);
    if (t === null) { lo = mid + 1; continue; }
    if (t >= scrollTop - 2) { best = mid; hi = mid - 1; } else { lo = mid + 1; }
  }
  return best;
}

/** Readable text starting at `off`, for a bookmark you will recognise in a month. */
export function textFrom(idx, off, len = 90) {
  const at = locate(idx, off);
  if (!at) return "";
  let out = at.node.nodeValue.slice(at.local);
  let i = idx.nodes.indexOf(at.node) + 1;
  while (out.length < len && i < idx.nodes.length) out += " " + idx.nodes[i++].nodeValue;
  out = out.replace(/\s+/g, " ").trim();
  if (out.length <= len) return out;
  // Cut at a word boundary rather than mid-word.
  const cut = out.slice(0, len);
  const sp = cut.lastIndexOf(" ");
  return (sp > len * 0.6 ? cut.slice(0, sp) : cut) + "…";
}
