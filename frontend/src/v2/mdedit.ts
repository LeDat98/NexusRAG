// Markdown editing in the composer (08 §14): pure functions over the text and
// the selection, so every rule can be tested without a browser.

/** Replace ``value[start, end)`` with ``insert``, then select ``[selStart, selEnd)`` of the new text. */
export interface Edit {
  start: number;
  end: number;
  insert: string;
  selStart: number;
  selEnd: number;
}

/** The text an edit produces. */
export function applyEdit(value: string, e: Edit): string {
  return value.slice(0, e.start) + e.insert + value.slice(e.end);
}

const URL_RE = /^(https?:\/\/[^\s<>"'`]+)$/i;

/** A single http(s) URL, trimmed, or null. */
export function asUrl(text: string): string | null {
  const t = text.trim();
  return URL_RE.test(t) ? t : null;
}

/** The lines that open or close a fenced code block (``` or ~~~, up to 3 spaces in). */
const FENCE_RE = /^ {0,3}(`{3,}|~{3,})/;

/**
 * Whether Enter at ``pos`` should add a line to a fenced code block rather than
 * send: the caret is inside a block that is still open, or at the end of a line
 * that opens one ("```py"). On the line that closes the block it is not.
 */
export function inOpenFence(value: string, pos: number): boolean {
  const lines = value.slice(0, pos).split("\n");
  const cur = lines.pop() ?? ""; // the caret's line, up to the caret
  let open: string | null = null;
  const closes = (line: string, mark: string) => {
    const m = FENCE_RE.exec(line);
    return !!m && m[1][0] === mark[0] && m[1].length >= mark.length && line.trim() === m[1];
  };
  for (const line of lines) {
    if (open === null) open = FENCE_RE.exec(line)?.[1] ?? null;
    else if (closes(line, open)) open = null;
  }
  const restEmpty = (value.slice(pos).split("\n")[0] ?? "").trim() === "";
  if (open !== null) return !(closes(cur, open) && restEmpty);
  return FENCE_RE.test(cur) && restEmpty;
}

/**
 * Wrap the selection in ``mark`` (``**`` bold, ``_`` italic, `` ` `` code), or
 * take it off when it is already there, inside or just outside the selection.
 * With nothing selected, insert the pair and put the caret between them.
 * Spaces at the edges of the selection stay outside the marks.
 */
export function toggleWrap(value: string, s: number, e: number, mark: string): Edit {
  const m = mark.length;
  if (s === e) {
    if (value.slice(s - m, s) === mark && value.slice(e, e + m) === mark) {
      return { start: s - m, end: e + m, insert: "", selStart: s - m, selEnd: s - m };
    }
    return { start: s, end: e, insert: mark + mark, selStart: s + m, selEnd: s + m };
  }
  const sel = value.slice(s, e);
  // marks inside the selection: **word** selected whole
  if (sel.length >= 2 * m && sel.startsWith(mark) && sel.endsWith(mark)) {
    const inner = sel.slice(m, sel.length - m);
    return { start: s, end: e, insert: inner, selStart: s, selEnd: s + inner.length };
  }
  // marks just outside: word selected inside **word**
  if (value.slice(s - m, s) === mark && value.slice(e, e + m) === mark) {
    return { start: s - m, end: e + m, insert: sel, selStart: s - m, selEnd: s - m + sel.length };
  }
  const lead = sel.length - sel.trimStart().length;
  const trail = sel.length - sel.trimEnd().length;
  const core = sel.trim();
  if (!core) return { start: s, end: e, insert: sel + mark + mark, selStart: e + m, selEnd: e + m };
  const insert = sel.slice(0, lead) + mark + core + mark + sel.slice(sel.length - trail);
  return { start: s, end: e, insert, selStart: s + lead + m, selEnd: s + lead + m + core.length };
}

/**
 * Code: inline code for a selection on one line, a fenced block for one that
 * spans lines (on lines of its own); a block already fenced is unfenced.
 */
export function toggleCode(value: string, s: number, e: number): Edit {
  const sel = value.slice(s, e);
  if (!sel.includes("\n")) return toggleWrap(value, s, e, "`");
  const fenced = /^```[^\n]*\n([\s\S]*)\n```$/.exec(sel);
  if (fenced) {
    const inner = fenced[1];
    return { start: s, end: e, insert: inner, selStart: s, selEnd: s + inner.length };
  }
  const before = s > 0 && value[s - 1] !== "\n" ? "\n" : "";
  const after = e < value.length && value[e] !== "\n" ? "\n" : "";
  const body = sel.replace(/\n+$/, "");
  const insert = `${before}\`\`\`\n${body}\n\`\`\`${after}`;
  const at = s + before.length + 4;
  return { start: s, end: e, insert, selStart: at, selEnd: at + body.length };
}

/**
 * Link: ``[selection](url)`` with "url" selected to type over; a selected URL
 * becomes ``[](url)`` with the caret in the brackets; nothing selected gives
 * ``[](url)`` with the caret in the brackets.
 */
export function makeLink(value: string, s: number, e: number): Edit {
  const sel = value.slice(s, e);
  const url = asUrl(sel);
  if (url) return { start: s, end: e, insert: `[](${url})`, selStart: s + 1, selEnd: s + 1 };
  if (!sel || sel.includes("\n")) {
    return { start: s, end: e, insert: `[${sel}](url)`, selStart: s + 1, selEnd: s + 1 + sel.length };
  }
  const at = s + sel.length + 3;
  return { start: s, end: e, insert: `[${sel}](url)`, selStart: at, selEnd: at + 3 };
}

/**
 * Pasting a URL over selected text links the text (GitHub). Only for a
 * one-line selection that is not itself a URL and is not inside code.
 */
export function pasteLink(value: string, s: number, e: number, clip: string): Edit | null {
  const url = asUrl(clip);
  if (!url || s === e) return null;
  const sel = value.slice(s, e);
  if (sel.includes("\n") || asUrl(sel) || sel.includes("`") || inOpenFence(value, s)) return null;
  const insert = `[${sel}](${url})`;
  return { start: s, end: e, insert, selStart: s + insert.length, selEnd: s + insert.length };
}

const ITEM_RE = /^(\s*)(?:([-*+])|(\d{1,9})([.)]))(\s+)(\[[ xX]\]\s+)?/;
const QUOTE_RE = /^(\s*(?:>\s?)+)/;

/**
 * Shift+Enter on a list item or a quote: the new line starts with the same
 * marker (numbers go up, checked boxes start unchecked). On an empty item the
 * marker is taken off instead, which ends the list. Null when the caret is
 * not at such a line, or text is selected, or it is inside code.
 */
export function continueList(value: string, s: number, e: number): Edit | null {
  if (s !== e || inOpenFence(value, s)) return null;
  const lineStart = value.lastIndexOf("\n", s - 1) + 1;
  const nl = value.indexOf("\n", s);
  const lineEnd = nl < 0 ? value.length : nl;
  const line = value.slice(lineStart, lineEnd);
  const head = value.slice(lineStart, s);
  const item = ITEM_RE.exec(line);
  let prefix: string;
  let marker: string;
  if (item) {
    marker = item[0];
    if (head.length < marker.length) return null; // caret inside the marker
    const [, indent, bullet, num, delim, gap, box] = item;
    prefix = indent + (bullet ?? `${Number(num) + 1}${delim}`) + gap + (box ? "[ ] " : "");
  } else {
    const q = QUOTE_RE.exec(line);
    if (!q) return null;
    marker = q[1];
    if (head.length < marker.length) return null;
    prefix = marker.endsWith(" ") ? marker : marker + " ";
  }
  if (line.slice(marker.length).trim() === "") {
    // an empty item: end the list, keep the line
    return { start: lineStart, end: lineEnd, insert: "", selStart: lineStart, selEnd: lineStart };
  }
  const insert = "\n" + prefix;
  return { start: s, end: e, insert, selStart: s + insert.length, selEnd: s + insert.length };
}

/** "⌘" on Apple devices, "Ctrl" elsewhere: the modifier shortcuts use and say. */
export function modKey(): "⌘" | "Ctrl" {
  const p = typeof navigator === "undefined" ? "" : navigator.platform || navigator.userAgent || "";
  return /Mac|iPhone|iPad|iPod/i.test(p) ? "⌘" : "Ctrl";
}
