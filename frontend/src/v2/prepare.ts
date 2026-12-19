/**
 * Turns an answer into markdown the v2 renderer understands.
 *
 * The backend gives each traced number as offsets into the stored answer
 * (app/services/provenance.py). Before markdown parsing we wrap those spans,
 * and the citation markers, in links with private hrefs:
 *
 *   65.0%        -> [65.0%](#t:<msg>/t1)          traced number (TracedNumber)
 *   [a3x9][b2c4] -> [a3x9](#s:<msg>/a3x9.b2c4)    one chip for a run of citations
 *
 * Edits are applied from the end so earlier offsets stay valid, and a trace
 * is only wrapped when the text at its offsets is still what the server saw.
 * The answer is then split on ```analysis fences so each block can be drawn
 * apart (03 §5.4) while numbers inside it stay traceable.
 */
import type { Provenance } from "./types";

export interface Segment {
  kind: "md" | "analysis";
  text: string;
}

const FENCE_RE = /^```[ \t]*(\w*)[^\n]*\n[\s\S]*?^```[ \t]*$/gm;
const CITE_RUN_RE = /(?:\[(?:IMG-)?[A-Za-z0-9]{4}\])+(?!\()/g;
const LINK_RE = /!?\[[^\]\n]*\]\([^)\n]*\)/g;
const INLINE_CODE_RE = /`[^`\n]+`/g;
// "$" before a digit is money, not math (same rule as the backend's _MATH_RE)
const MATH_RE = /\$\$[\s\S]*?\$\$|(?<![\\$])\$(?![\d$])[^$\n]+?(?<![\\$])\$(?!\d)/g;

interface Edit {
  start: number;
  end: number;
  text: string;
}

function spans(re: RegExp, s: string, keep?: (m: RegExpExecArray) => boolean): [number, number][] {
  const out: [number, number][] = [];
  re.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(s))) {
    if (!keep || keep(m)) out.push([m.index, m.index + m[0].length]);
    if (m[0].length === 0) re.lastIndex++;
  }
  return out;
}

const inside = (a: number, b: number, sp: [number, number][]) => sp.some(([x, y]) => x <= a && b <= y);
const overlaps = (a: number, b: number, sp: [number, number][]) => sp.some(([x, y]) => a < y && x < b);

export function prepareAnswer(
  answer: string,
  prov: Provenance | null,
  known: (id: string) => boolean,
  ns = "0", // message key: trace and chip hrefs are unique across a thread
): Segment[] {
  // fences other than ```analysis keep their text untouched
  const code = spans(FENCE_RE, answer, (m) => m[1].toLowerCase() !== "analysis");
  const protectedSpans = [...code, ...spans(INLINE_CODE_RE, answer), ...spans(MATH_RE, answer)];
  const links = spans(LINK_RE, answer);
  const edits: Edit[] = [];

  for (const t of prov?.traces ?? []) {
    if (answer.slice(t.start, t.end) !== t.text) continue; // answer changed since: no underline
    if (overlaps(t.start, t.end, protectedSpans) || overlaps(t.start, t.end, links)) continue;
    edits.push({ start: t.start, end: t.end, text: `[${t.text}](#t:${ns}/${t.id})` });
  }

  CITE_RUN_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = CITE_RUN_RE.exec(answer))) {
    const a = m.index;
    const b = a + m[0].length;
    if (inside(a, b, protectedSpans) || overlaps(a, b, links)) continue;
    const ids = (m[0].match(/\[([^\]]+)\]/g) ?? []).map((x) => x.slice(1, -1)).filter(known);
    // unknown ids (not a source of this chat) are dropped rather than shown raw
    edits.push({ start: a, end: b, text: ids.length ? `[${ids[0]}](#s:${ns}/${ids.join(".")})` : "" });
  }

  edits.sort((x, y) => y.start - x.start);
  let out = answer;
  let floor = Infinity;
  for (const e of edits) {
    if (e.end > floor) continue; // overlapping edit: keep the later one
    out = out.slice(0, e.start) + e.text + out.slice(e.end);
    floor = e.start;
  }
  return splitAnalysis(out).map((seg) => ({ ...seg, text: fixMarkdown(seg.text) }));
}

/** Escape a "$" before a digit so remark-math reads "$45M to $229.6M" as money. */
function escapeCurrency(line: string): string {
  if (!line.includes("$")) return line;
  return line
    .split(/(`[^`]*`)/)
    .map((part, i) => (i % 2 ? part : part.replace(/(^|[^\\$])\$(?=\d)/g, "$1\\$")))
    .join("");
}

/** Common model output fixes: money vs math, one-line $$…$$, a blank line after a table. */
export function fixMarkdown(text: string): string {
  const out: string[] = [];
  let fence = false;
  let prevTable = false;
  for (const line of text.split("\n")) {
    const t = line.trim();
    if (t.startsWith("```")) fence = !fence;
    const table = t.startsWith("|") && t.endsWith("|");
    if (prevTable && !table && t !== "" && !fence) out.push("");
    if (!fence && t.length > 4 && t.startsWith("$$") && t.endsWith("$$")) out.push("$$", t.slice(2, -2), "$$");
    else out.push(fence || t.startsWith("```") ? line : escapeCurrency(line));
    prevTable = table;
  }
  return out.join("\n");
}

/** Split markdown on ```analysis fences (an unterminated one while streaming counts too). */
export function splitAnalysis(md: string): Segment[] {
  const segs: Segment[] = [];
  const re = /^```[ \t]*analysis[^\n]*\n([\s\S]*?)(?:^```[ \t]*$|(?![\s\S]))/gim;
  let last = 0;
  let m: RegExpExecArray | null;
  while ((m = re.exec(md))) {
    if (m.index > last) segs.push({ kind: "md", text: md.slice(last, m.index) });
    segs.push({ kind: "analysis", text: m[1].replace(/\n$/, "") });
    last = m.index + m[0].length;
    if (m[0].length === 0) re.lastIndex++;
  }
  if (last < md.length) segs.push({ kind: "md", text: md.slice(last) });
  return segs.filter((s) => s.text.trim());
}

/** While streaming, hide a citation marker that is still being typed ("…million[a3"). */
export function trimPartialCite(s: string): string {
  return s.replace(/\[(?:I(?:M(?:G(?:-[A-Za-z0-9]{0,3})?)?)?|[A-Za-z0-9]{0,3})$/, "");
}
