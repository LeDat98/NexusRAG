// Guards for v2.css that component tests cannot see (jsdom does not lay
// out). A class given a second base rule further down silently restyles the
// first one everywhere: the legend swatch of the context meter once reused
// `.sw` and flattened every switch in Settings into a dot (08 §11).
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const css = readFileSync(resolve(__dirname, "v2.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");

/** Rules outside any at-rule (media queries may restate a rule): [selector, declarations]. */
export function topLevelRules(text: string): [string, Record<string, string>][] {
  const out: [string, Record<string, string>][] = [];
  const stack: string[] = [];
  let cur = "";
  for (const ch of text) {
    if (ch === "{") {
      stack.push(cur.trim());
      cur = "";
    } else if (ch === "}") {
      const sel = stack.pop() ?? "";
      if (!sel.startsWith("@") && !stack.some((s) => s.startsWith("@"))) {
        const decl: Record<string, string> = {};
        for (const d of cur.split(";")) {
          const i = d.indexOf(":");
          if (i > 0) decl[d.slice(0, i).trim()] = d.slice(i + 1).trim();
        }
        for (const one of sel.split(",")) out.push([one.trim(), decl]);
      }
      cur = "";
    } else {
      cur += ch;
    }
  }
  return out;
}

/** Base class rules (`.v2 .x`) that a later base rule of the same class contradicts. */
export function overrides(text: string): string[] {
  const first = new Map<string, Record<string, string>>();
  const found: string[] = [];
  for (const [sel, decl] of topLevelRules(text)) {
    if (!/^\.v2 \.[\w-]+$/.test(sel)) continue;
    const seen = first.get(sel);
    if (!seen) {
      first.set(sel, { ...decl });
      continue;
    }
    for (const [k, v] of Object.entries(decl)) {
      if (k in seen && seen[k] !== v) found.push(`${sel} ${k}: ${seen[k]} -> ${v}`);
      seen[k] = v;
    }
  }
  return found;
}

describe("v2.css", () => {
  it("no class rule is contradicted by a later rule of the same class", () => {
    expect(overrides(css)).toEqual([]);
    const base = topLevelRules(css).filter(([sel]) => sel === ".v2 .sw" || sel === ".v2 .swatch");
    expect(base.find(([sel]) => sel === ".v2 .sw")?.[1].width).toBe("36px");
    expect(base.find(([sel]) => sel === ".v2 .swatch")?.[1].width).toBe("10px");
  });

  it("a select in a row keeps its width instead of shrinking and cutting its text", () => {
    const rule = topLevelRules(css).find(([sel]) => sel.replace(/\s+/g, "") === ".v2.row>.sel");
    expect(rule?.[1].flex).toBe("none");
  });

  it("finds a contradiction, allows an addition, and leaves media queries alone", () => {
    const sample = ".v2 .a{width:36px;height:20px}@media (max-width:9px){.v2 .a{width:2px}}"
      + ".v2 .a{gap:4px}.v2 .b,.v2 .a{width:10px}.v2 .a::after{width:1px}";
    expect(topLevelRules(sample).map(([sel]) => sel)).toEqual([".v2 .a", ".v2 .a", ".v2 .b", ".v2 .a", ".v2 .a::after"]);
    expect(overrides(sample)).toEqual([".v2 .a width: 36px -> 10px"]);
  });
});
