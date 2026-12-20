/**
 * How a piece of evidence is shown: in the hover popover (short) and in the
 * Source tab of the context pane (full chunk with the number highlighted).
 */
import { useEffect, useMemo, useRef } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { CheckCircle2, ExternalLink, Sigma } from "lucide-react";
import { BASE_URL } from "@/lib/api";
import type { ChatSourceChunk } from "@/types";
import { findSource, useThread, type Resolved } from "./ctx";
import { isOutside, sourceLabel, type V2DocumentInfo } from "./data";
import { sourceIcon } from "./Answer";
import { Ic } from "./ui";
import type { CalcTrace, Evidence } from "./types";
import { closeImages, repairTables, rowCells } from "./markdown";

// ---------------------------------------------------------------------------
// Labels
// ---------------------------------------------------------------------------
export function evidenceLabel(ev: Evidence, docs: Map<number, V2DocumentInfo>): string {
  return sourceLabel(
    { document_id: ev.document_id, page_no: ev.page_no, source_type: ev.source_type as ChatSourceChunk["source_type"], title: null, url: ev.url },
    docs,
  );
}

export function docName(id: number, docs: Map<number, V2DocumentInfo>): string {
  const d = docs.get(id);
  return d?.display_name || d?.original_filename || "Document";
}

/** Where in the source the number sits: "Row 3 · Revenue 2024" or the heading. */
export function whereLabel(ev: Evidence): string {
  if (ev.table) {
    const col = ev.table.header[ev.table.col];
    const row = ev.table.row[0];
    return [row && row !== ev.found ? row : ev.table.row_no ? `Row ${ev.table.row_no}` : "", col].filter(Boolean).join(" · ");
  }
  return cleanHeading(ev.heading);
}

/** File-search chunks carry "docs/x.pdf.md > lines 47-59" as heading: keep the useful part. */
export function cleanHeading(h: string | undefined): string {
  if (!h) return "";
  const lines = /lines (\d+)-(\d+)\s*$/.exec(h);
  if (lines) return `Lines ${lines[1]}–${lines[2]}`;
  return h.replace(/^.*\s>\s/, "");
}

export function Quote({ text, mark }: { text: string; mark: [number, number] }) {
  const [a, b] = mark;
  if (!(a >= 0 && b > a && b <= text.length)) return <>{text}</>;
  return (
    <>
      {text.slice(0, a)}
      <mark>{text.slice(a, b)}</mark>
      {text.slice(b)}
    </>
  );
}

/** A table row as a two-line table: header, then the row with the cell outlined. */
export function MiniTable({ ev }: { ev: Evidence }) {
  const t = ev.table!;
  // keep it short: the first column, the matching one and its neighbours
  const keep = Array.from(new Set([0, t.col - 1, t.col, t.col + 1])).filter((i) => i >= 0 && i < t.header.length).sort((x, y) => x - y);
  return (
    <table className="mini">
      <thead>
        <tr>{keep.map((i) => <th key={i}>{t.header[i]}</th>)}</tr>
      </thead>
      <tbody>
        <tr>{keep.map((i) => <td key={i} className={i === t.col ? "hc" : ""}>{t.row[i]}</td>)}</tr>
      </tbody>
    </table>
  );
}

/** A table row quoted without its header: show it as one row with the cell outlined. */
function RowQuote({ ev }: { ev: Evidence }) {
  const cells = rowCells(ev.quote)!;
  // which cell holds the mark: count the pipes before it
  const col = ev.quote.slice(0, ev.mark[0]).split("|").length - 2;
  return (
    <table className="mini">
      <tbody>
        <tr>{cells.map((c, i) => <td key={i} className={i === col ? "hc" : ""}>{c}</td>)}</tr>
      </tbody>
    </table>
  );
}

// ---------------------------------------------------------------------------
// Popover body (03 §5.2)
// ---------------------------------------------------------------------------
export function PopoverBody({ r, onOpen }: { r: NonNullable<Resolved>; onOpen: () => void }) {
  const docs = useThread((s) => s.docs);
  const foot = (left: string, action = "Open source") => (
    <div className="pf">
      <span className="t3">{left}</span>
      <a href="#" onClick={(e) => (e.preventDefault(), onOpen())}>
        {action}
        <Ic icon={ExternalLink} />
      </a>
    </div>
  );
  if (r.kind === "trace" && r.trace.kind === "calc") {
    const c = r.trace.calc;
    const from = Array.from(new Set(c.inputs.filter((i) => i.evidence).map((i) => docName(i.evidence!.document_id, docs))));
    return (
      <>
        <div className="ph">
          <Ic icon={Sigma} />
          Calculated
          {from.length > 0 && <span className="pg">· from {from.join(", ")}</span>}
        </div>
        <div className="formula" style={{ margin: "8px 0" }}>{`${c.expression} = ${c.result}`}</div>
        {c.inputs.length > 0 && (
          <div className="pq" style={{ margin: "0 0 8px" }}>
            Inputs: {c.inputs.map((i) => (i.evidence ? `${i.text} (${evidenceLabel(i.evidence, docs)})` : `${i.text} (not found in a source)`)).join(", ")}.
          </div>
        )}
        {c.check && (
          <div className="check" style={{ marginBottom: 8 }}>
            <Ic icon={CheckCircle2} />
            Matches {evidenceLabel(c.check, docs)}
          </div>
        )}
        {foot("Click to see the inputs and formula", "Open")}
      </>
    );
  }
  if (r.kind === "trace" && r.trace.kind === "quote") {
    const ev = r.trace.evidence;
    const Icon = sourceIcon({ source_type: ev.source_type as ChatSourceChunk["source_type"] }, docs, ev.document_id);
    return (
      <>
        <div className="ph">
          <Ic icon={Icon} />
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {isOutside(ev.source_type) ? evidenceLabel(ev, docs) : docName(ev.document_id, docs)}
          </span>
          {ev.page_no > 0 && !isOutside(ev.source_type) && <span className="pg">· p.{ev.page_no}</span>}
        </div>
        {ev.table ? <MiniTable ev={ev} /> : rowCells(ev.quote) ? <RowQuote ev={ev} /> : <div className="pq"><Quote text={ev.quote} mark={ev.mark} /></div>}
        {foot(
          ev.match === "rounded"
            ? `Rounded from ${ev.found}`
            : !ev.cited
              ? "Found in a source this answer did not cite"
              : whereLabel(ev) || "Quoted from the source",
        )}
      </>
    );
  }
  if (r.kind === "chip") {
    const s = r.sources[0];
    const more = r.sources.length - 1;
    const text = s.content.replace(/\s+/g, " ").trim();
    return (
      <>
        <div className="ph">
          <Ic icon={sourceIcon(s, docs, s.document_id)} />
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{sourceLabel(s, docs)}</span>
        </div>
        <div className="pq">{text.length > 240 ? text.slice(0, 240) + "…" : text}</div>
        {foot(more > 0 ? `and ${more} more source${more === 1 ? "" : "s"}` : cleanHeading(s.heading_path?.slice(-1)[0]) || "Cited passage")}
      </>
    );
  }
  return null;
}

// ---------------------------------------------------------------------------
// Highlighted chunk / document markdown
// ---------------------------------------------------------------------------
const API_ORIGIN = /^https?:\/\//.test(BASE_URL) ? new URL(BASE_URL).origin : "";
const MD_COMPONENTS: Components = {
  img: ({ src, alt }) => {
    const url = typeof src === "string" && src.startsWith("/") ? API_ORIGIN + src : src;
    return url ? <img src={url} alt={alt ?? ""} loading="lazy" /> : null;
  },
  a: ({ href, children }) =>
    href === "#hl" ? (
      <mark className="hl">{children}</mark>
    ) : (
      <a className="lnk" href={href} target="_blank" rel="noreferrer">
        {children}
      </a>
    ),
};

/** Where `found` sits in `content`: given offsets first, then the quote, then a plain search. */
export function locate(content: string, ev: Pick<Evidence, "at" | "found" | "quote" | "mark">): [number, number] | null {
  if (ev.at && content.slice(ev.at[0], ev.at[1]) === ev.found) return ev.at;
  const q = ev.quote.replace(/^…/, "").replace(/…$/, "");
  const shift = ev.quote.startsWith("…") ? 1 : 0;
  const qi = q.length > 12 ? content.indexOf(q) : -1;
  if (qi >= 0) {
    const a = qi + ev.mark[0] - shift;
    if (content.slice(a, a + ev.found.length) === ev.found) return [a, a + ev.found.length];
  }
  const i = content.indexOf(ev.found);
  return i >= 0 ? [i, i + ev.found.length] : null;
}

function withMark(content: string, span: [number, number] | null): string {
  if (!span) return content;
  const [a, b] = span;
  const t = content.slice(a, b);
  if (/[[\]\n|]/.test(t)) return content;
  return `${content.slice(0, a)}[${t}](#hl)${content.slice(b)}`;
}

/** Markdown with one span highlighted; the row and cell around it are marked and scrolled to. */
export function MarkedMarkdown({ content, span, scroll = true }: { content: string; span: [number, number] | null; scroll?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const md = useMemo(() => repairTables(closeImages(withMark(content, span))), [content, span]);
  useEffect(() => {
    const m = ref.current?.querySelector("mark.hl");
    if (!m) return;
    m.closest("tr")?.classList.add("hl");
    m.closest("td")?.classList.add("hc");
    if (scroll) m.scrollIntoView({ block: "center", behavior: "auto" });
  }, [md, scroll]);
  return (
    <div className="doc md" ref={ref}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={MD_COMPONENTS}>
        {md}
      </ReactMarkdown>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Source tab
// ---------------------------------------------------------------------------
function SourceHead({ label, icon, page, docId, onOpenDoc, url }: {
  label: string; icon: ReturnType<typeof sourceIcon>; page?: number; docId?: number; onOpenDoc?: () => void; url?: string | null;
}) {
  const docs = useThread((s) => s.docs);
  const pages = docId != null ? docs.get(docId)?.page_count : undefined;
  return (
    <div className="srch">
      <Ic icon={icon} big className="t2" />
      <span className="nm" style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{label}</span>
      {!!page && <span className="t3 nw">· p.{page}{pages ? ` of ${pages}` : ""}</span>}
      <span className="grow" />
      {url ? (
        <a className="btn ghost cp" href={url} target="_blank" rel="noreferrer">
          Open page
          <Ic icon={ExternalLink} />
        </a>
      ) : (
        onOpenDoc && (
          <button className="btn ghost cp" onClick={onOpenDoc}>
            Open full document
            <Ic icon={ExternalLink} />
          </button>
        )
      )}
    </div>
  );
}

function ChunkView({ s, ev, onOpenDoc }: { s: ChatSourceChunk | undefined; ev?: Evidence; onOpenDoc: () => void }) {
  const docs = useThread((st) => st.docs);
  const web = isOutside(s?.source_type ?? ev?.source_type); // no document page to open
  const docId = s?.document_id ?? ev?.document_id;
  const label = s ? (web ? sourceLabel(s, docs) : docName(s.document_id, docs)) : ev ? (web ? evidenceLabel(ev, docs) : docName(ev.document_id, docs)) : "Source";
  const content = s?.content ?? "";
  const span = useMemo(() => (ev && content ? locate(content, ev) : null), [content, ev]);
  return (
    <>
      <SourceHead
        label={label}
        icon={sourceIcon(s ?? { source_type: ev?.source_type as ChatSourceChunk["source_type"] }, docs, docId)}
        page={web ? undefined : s?.page_no || ev?.page_no}
        docId={docId}
        url={web ? s?.url ?? ev?.url : undefined}
        onOpenDoc={web ? undefined : onOpenDoc}
      />
      {ev && (whereLabel(ev) || ev.match === "rounded" || !ev.cited) && (
        <div className="cap" style={{ margin: "-8px 0 12px" }}>
          {[whereLabel(ev), ev.match === "rounded" ? `The answer rounds ${ev.found}` : "", !ev.cited ? "Not cited by the answer" : ""].filter(Boolean).join(" · ")}
        </div>
      )}
      {content ? (
        <MarkedMarkdown content={content} span={span} />
      ) : ev ? (
        <div className="doc"><p><Quote text={ev.quote} mark={ev.mark} /></p></div>
      ) : null}
    </>
  );
}

function CalcView({ trace, onOpenDoc }: { trace: CalcTrace; onOpenDoc: (doc: number) => void }) {
  const docs = useThread((s) => s.docs);
  const c = trace.calc;
  const from = Array.from(new Set(c.inputs.filter((i) => i.evidence).map((i) => docName(i.evidence!.document_id, docs))));
  return (
    <>
      <div className="srch">
        <Ic icon={Sigma} big className="t2" />
        <span className="nm">Calculated · {trace.text}</span>
      </div>
      <div className="cap" style={{ margin: "-8px 0 16px" }}>
        Calculated by NexusRAG{from.length ? ` from ${from.join(", ")}` : ""} · not a quote
      </div>
      <div className="formula">{`${c.expression} = ${c.result}`}</div>
      {c.check && (
        <div className="check" style={{ marginTop: 12 }}>
          <Ic icon={CheckCircle2} />
          <span>
            Cross-check: {evidenceLabel(c.check, docs)} states <b style={{ fontWeight: 600 }}>{c.check.found}</b>
          </span>
        </div>
      )}
      <div className="secl">INPUTS</div>
      {c.inputs.length === 0 && <p className="sm t2">The calculation used no numbers from your documents.</p>}
      {c.inputs.map((inp, i) => {
        const ev = inp.evidence;
        return (
          <div className="ev" key={i}>
            <div className="row">
              <span className="mono num" style={{ fontWeight: 600 }}>{inp.text}</span>
              <span className="grow" />
              {ev ? (
                <button className="lnk sm" onClick={() => onOpenDoc(ev.document_id)}>{evidenceLabel(ev, docs)}</button>
              ) : (
                <span className="cap">Not found in a source</span>
              )}
            </div>
            {ev && (ev.table ? <MiniTable ev={ev} /> : <div className="q"><Quote text={ev.quote} mark={ev.mark} /></div>)}
          </div>
        );
      })}
    </>
  );
}

export function SourceTab({ r, onOpenDoc }: { r: NonNullable<Resolved>; onOpenDoc: (doc?: number) => void }) {
  const messages = useThread((s) => s.messages);
  if (r.kind === "trace" && r.trace.kind === "calc") return <CalcView trace={r.trace} onOpenDoc={onOpenDoc} />;
  if (r.kind === "trace" && r.trace.kind === "quote") {
    const ev = r.trace.evidence;
    return <ChunkView s={findSource(messages, r.msg, ev.source)} ev={ev} onOpenDoc={() => onOpenDoc(ev.document_id)} />;
  }
  if (r.kind === "chip") {
    return (
      <>
        {r.sources.map((s, i) => (
          <div key={i} style={i ? { marginTop: 32 } : undefined}>
            <ChunkView s={s} onOpenDoc={() => onOpenDoc(s.document_id)} />
          </div>
        ))}
      </>
    );
  }
  return null;
}
