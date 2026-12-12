/** Every page of the v2 shell has a route: a section the shell can show but
 *  App.tsx does not route falls through to "/" (the Marketplace once did). */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";

const read = (p: string) => readFileSync(resolve(__dirname, p), "utf8");

describe("v2 routes", () => {
  it("routes every section the shell knows", () => {
    const shell = read("./V2App.tsx");
    const app = read("../App.tsx");
    const sections = [...shell.matchAll(/loc\.pathname\.endsWith\("\/(\w+)"\)/g)].map((m) => m[1]);
    expect(sections).toEqual(expect.arrayContaining(["documents", "prompts", "skills", "tools", "marketplace", "settings"]));
    for (const s of sections) expect(app).toContain(`<Route path="/w/:ws/${s}" element={<V2Shell />} />`);
  });
});
