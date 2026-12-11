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
