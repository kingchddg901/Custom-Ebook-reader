// Every user-facing string in the interface. One locale, no framework.
// British spelling.

export const S = {
  appName: "Book reader",

  // shelf chrome
  search: "Search title, author, series",
  groupBy: "Group",
  sortBy: "Sort",
  genre: "Genre",
  all: "All",
  clear: "Clear",

  group: {
    series: "Series",
    genre: "Genre",
    author: "Author",
    none: "Flat list",
  },
  sort: {
    reading: "Reading order",
    title: "Title",
    author: "Author",
    series: "Series",
    added: "Date added",
    length: "Length",
  },

  excludeTieIns: "Hide tie-ins",
  excludeTieInsWhy: "268 of the 284 space-opera books are Star Wars",

  hideOrderBadge: "Hide numbers",
  hideOrderBadgeWhy: "the reading-order pill sits over the top-left of the cover art",

  // counts
  nBooks: (n) => `${n.toLocaleString("en-GB")} ${n === 1 ? "book" : "books"}`,
  nSeries: (n) => `${n} ${n === 1 ? "series" : "series"}`,
  nShown: (n, total) =>
    n === total ? S.nBooks(total) : `${n.toLocaleString("en-GB")} of ${total.toLocaleString("en-GB")}`,
  nothingMatches: "Nothing matches that.",

  // continue reading
  continueReading: "Continue reading",
  // Rounding a real 0.11% to "0% in" tells you nothing and reads like a bug, so
  // anything under one percent says so in words instead.
  howFar: (p) => (p < 1 ? "just started" : `${p}% in`),
  percentIn: (p) => S.howFar(p),
  percentElsewhere: (p, dev) =>
    `${S.howFar(p)} · ${dev ? `on ${dev}` : "another device"}`,
  continueAria: (title, p) => `Continue reading ${title}, ${p}% in`,

  // forgetting where you were
  //
  // "History" is what this row is, and the word people reach for -- but the thing
  // being cleared is the saved places themselves, and saying so is the difference
  // between a button you can trust and one you press twice to find out.
  clearHistory: "Clear",
  clearHistoryWhy: "forget every saved place",
  clearHistoryWarn: (n, who) =>
    `Forget where ${who} is in ${S.nBooks(n)}?

` +
    "The books stay; only the places in them go, and they cannot be got back.",
  forgetOne: "Forget this one",
  forgotNone: "Nothing to forget.",
  forgotN: (n) => `Forgot ${S.nBooks(n)}.`,

  // readers
  readers: {
    who: "Who's reading?",
    pick: "Choose who you are and your places follow you from here to the phone.",
    as: (name) => name || "Nobody",
    asAria: (name) => `Reading as ${name}. Switch reader.`,
    elsewhere: "Nobody has said who is reading. Choose on the shelf.",
    add: "Add a reader",
    addPrompt: "A name for the new reader?",
    rename: "Rename",
    renamePrompt: (name) => `A new name for ${name}?`,
    remove: "Remove",
    removeWarn: (name) =>
      `Remove ${name} and forget every place they had saved?

` +
      "This cannot be undone.",
    onGo: (n) => (n ? `${S.nBooks(n)} on the go` : "nothing on the go"),
    taken: "There is a reader with that name already.",
    onlyOne: "That is the only reader, and there has to be somebody.",
    failed: "That did not take. The reader is unchanged.",
  },

  // book detail
  readBook: "Read",
  readNotYet: "Reading arrives in the next step",
  details: {
    series: "Series",
    order: "Reading order",
    genre: "Genre",
    tags: "Tags",
    chapters: "Chapters",
    documents: "Documents",
    length: "Length",
    fileSize: "File",
    origin: "Origin",
    source: "Came from",
    cover: "Cover",
  },
  words: (n) => `${Math.round(n / 5.5 / 1000)}k words`,
  chars: (n) => `${n.toLocaleString("en-GB")} characters`,
  mb: (n) => `${(n / 1048576).toFixed(1)} MB`,
  unnumbered: "unnumbered",
  coverFrom: {
    override: "your own cover",
    embedded: (w, h) => `from the book, ${w}×${h}`,
    tile: (why) => `drawn here — ${why}`,
  },

  // status / reconciliation
  statusOk: (b, s) => `${S.nBooks(b)} · ${s} series`,
  statusDetail: "Library check",
  statusClean: "Everything on disk is catalogued and every series has a genre.",
  reconciliation: "Startup check",
  coversWaiting: (n) => `${n} cover${n === 1 ? "" : "s"} to review`,
  coversNone: "Cover review",
  loading: "Reading the library…",
  failed: "Could not reach the server. Is it still running?",

  // reading
  page: "Page",
  typeSize: "Size",
  typeLine: "Line height",
  typeLetter: "Letter spacing",
  typeWord: "Word spacing",
  typeMargin: "Margin",
  typeMeasure: "Line length",
  typeAlign: "Alignment",
  alignLeft: "Ragged right",
  alignJustify: "Justified",
  mode: "Mode",
  modePaged: "Pages",
  modeScroll: "Scroll",
  noToc: "This book has no table of contents; these are its documents in order.",
  fontCheckOk: (n) =>
    `OpenDyslexic is winning — all four faces loaded, and ${n} sampled passages resolve to it.`,
  fontCheckBad: (wrong, checked, loaded) =>
    `Not winning: ${wrong} of ${checked} sampled passages are set in something else, ${loaded}/4 faces loaded.`,
  fontCheckDetail: (loaded, fams) => `${loaded}/4 faces loaded · resolved families: ${fams}`,
  fontCheckOther: (f) => `Using ${f}. Switch to OpenDyslexic to verify it overrides the book.`,

  coverLoadFailed: "the cover did not load twice — not that the book has none",

  // unlocking from another device
  unlockSub: "This library is being shared over your wifi. Enter the passcode shown in "
    + "the window where the reader was started.",
  unlockLabel: "Passcode",
  unlockGo: "Unlock",
  unlockChecking: "Checking…",
  unlockOk: "Unlocked.",
  unlockWrong: "That is not the passcode.",
  unlockWait: (s) => `Too many tries. Wait ${s} seconds.`,
  unlockNote: "The passcode is remembered on this device for 90 days. It travels over "
    + "your own wifi unencrypted, so it keeps out a guest's phone — not someone "
    + "capturing traffic on your network.",

  // position and bookmarks
  bookmark: "Bookmark",
  bookmarked: "Saved",
  noMarks: "No bookmarks in this book yet.",
  marksShared: "Bookmarks are shared across your devices.",
  markStale: "This chapter has changed since the bookmark was made.",
  removeMark: "Remove this bookmark",
  positionStale: "This book has changed since you last read it, so you have been put "
    + "roughly where you were rather than exactly.",
  furtherOn: (device, pct) => `${device} reached ${pct}% of this book.`,
  jumpThere: "Go there",

  // auto-scroll
  auto: "Auto",
  autoOn: "Pause",
  autoSpeed: "Reading speed",
  wpm: (n) => `${n} wpm`,
  autoWhy: "Set in words per minute: pixels per second means one thing at 14pt and "
    + "something else at 22pt. The pace is worked out from the words actually on screen.",
  autoPaused: "Paused.",

  // themes
  theme: "Theme",
  themes: { dark: "Dark", sepia: "Sepia", light: "Light" },
  font: "Font",
  fonts: { dyslexic: "OpenDyslexic", serif: "Serif", sans: "Sans" },
};
