// Pure markdown repairs for source chunks, kept free of app state so they can be unit-tested.

/** Cells of a markdown table row ("| a | b |"), or null. */
export function rowCells(line: string): string[] | null {
  const t = line.trim();
  if (!t.startsWith("|") || !t.endsWith("|") || t.length < 3) return null;
  return t.slice(1, -1).split("|").map((c) => c.trim());
}

/** A chunk can end inside an image's alt text (`![Bar chart showing … [...]`): show that text as a caption, not raw markdown. */
export function closeImages(md: string): string {
  const at = md.lastIndexOf("![");
  if (at < 0 || /\]\([^)]*\)/.test(md.slice(at))) return md;
  let alt = md.slice(at + 2).replace(/\s+/g, " ").trim();
  const depth = (alt.match(/\[/g) ?? []).length - (alt.match(/\]/g) ?? []).length;
  if (depth < 0 && alt.endsWith("]")) alt = alt.slice(0, -1).trim(); // "![alt]" with no URL
  return md.slice(0, at) + (alt ? `*Image: ${alt.replace(/[*_]/g, "")}*` : "");
}

/** A chunk can start in the middle of a table: give such rows an empty header so they render as a table. */
export function repairTables(md: string): string {
  const lines = md.split("\n");
  const out: string[] = [];
  for (let i = 0; i < lines.length; i++) {
    const cells = rowCells(lines[i]);
    const prevIsRow = i > 0 && rowCells(lines[i - 1]) !== null;
    if (cells && !prevIsRow) {
      const next = lines[i + 1]?.trim() ?? "";
      if (!/^\|[\s:|-]+\|$/.test(next)) {
        out.push("|" + " |".repeat(cells.length), "|" + "---|".repeat(cells.length));
      }
    }
    out.push(lines[i]);
  }
  return out.join("\n");
}

/**
 * Markdown a person wrote, as one line of plain text: for titles and lists
 * (08 §14). Marks go, the words stay; a code block goes when there are other
 * words, else its first line stays.
 */
export function plainText(md: string): string {
  const fences = /^ {0,3}(`{3,}|~{3,})[^\n]*\n([\s\S]*?)(?:\n {0,3}\1[ \t]*(?=\n|$)|(?![\s\S]))/gm;
  let code = "";
  let t = md.replace(fences, (_m, _f, body: string) => {
    if (!code) code = body.split("\n").find((l) => l.trim()) ?? "";
    return "\n";
  });
  if (!t.trim()) t = code;
  t = t
    .replace(/!\[([^\]]*)\]\((?:[^()\n]|\([^()\n]*\))*\)/g, "$1") // images: their alt text
    .replace(/\[([^\]]+)\]\((?:[^()\n]|\([^()\n]*\))*\)/g, "$1") // links: their text (a URL may hold one pair of brackets)
    .replace(/^\s{0,3}#{1,6}\s+/gm, "") // headings
    .replace(/^\s*>\s?/gm, "") // quotes
    .replace(/^\s*(?:[-*+]|\d{1,9}[.)])\s+(?:\[[ xX]\]\s+)?/gm, "") // list markers, task boxes
    .replace(/^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)*\|?\s*$/gm, "") // table rules
    .replace(/\|/g, " ")
    .replace(/(\*\*|__)(?=\S)([\s\S]*?\S)\1/g, "$2") // bold
    .replace(/(^|[^\w*])([*_])(?=\S)([^*_\n]*?\S)\2(?![\w*])/g, "$1$3") // italic
    .replace(/~~(?=\S)([\s\S]*?\S)~~/g, "$1") // strikethrough
    .replace(/`+([^`]+)`+/g, "$1") // inline code
    .replace(/\$\$([\s\S]*?)\$\$/g, "$1");
  return t.replace(/\s+/g, " ").trim();
}
