/**
 * Context pane (02 §3, 03 §5.5): the Source tab shows what a number or chip
 * points at, the Document tab the whole document with the spot highlighted.
 * Which ref and tab are shown lives in the URL (?src=&tab=), see ctx.ts.
 */
import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, ChevronLeft, ChevronRight, Loader2, X } from "lucide-react";
import { docOf, resolveRef, useThread, type Resolved } from "./ctx";
import { useDocumentMarkdown } from "./data";
import { MarkedMarkdown, SourceTab, docName, locate } from "./Evidence";
import { Ic, useLayer, LEVEL, when } from "./ui";
import type { Evidence } from "./types";

/** Refs in the order they appear in the thread, for ‹ › (03 §5.5). */
export function refOrder(): string[] {
  const out: string[] = [];
  document.querySelectorAll<HTMLElement>(".v2 .thread [data-ref]").forEach((e) => {
    const r = e.dataset.ref!;
    if (!out.includes(r)) out.push(r);
  });
  return out;
}

function evidenceOf(r: Resolved): Evidence | undefined {
  if (!r || r.kind !== "trace") return undefined;
  if (r.trace.kind === "quote") return r.trace.evidence;
  return r.trace.calc.inputs.find((i) => i.evidence)?.evidence ?? r.trace.calc.check ?? undefined;
}

function fmtSize(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function statusText(status: string): { label: string; tone: "ok" | "run" | "err" } {
  if (status === "indexed") return { label: "Ready", tone: "ok" };
  if (status === "failed") return { label: "Failed", tone: "err" };
  if (status === "pending") return { label: "Waiting", tone: "run" };
  return { label: "Reading", tone: "run" };
}

export function StatusCell({ status, error }: { status: string; error?: string | null }) {
  const s = statusText(status);
  if (s.tone === "ok") return <span className="st ok"><Ic icon={CheckCircle2} />Ready</span>;
  if (s.tone === "err")
    return (
      <span className="st err" style={{ display: "block" }}>
        <span className="row" style={{ gap: 6 }}><Ic icon={AlertTriangle} />Failed</span>
        {error && <span className="cap" style={{ display: "block", marginTop: 2, maxWidth: 260, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={error}>{error}</span>}
      </span>
    );
  return <span className="st t2"><Ic icon={Loader2} className="spin" />{s.label}</span>;
}

function DocDetails({ docId, onOpen }: { docId: number; onOpen: () => void }) {
  const d = useThread((s) => s.docs.get(docId));
  if (!d) return <p className="t2">This document is not in the workspace any more.</p>;
  return (
    <>
      <div className="row" style={{ marginBottom: 16 }}><StatusCell status={d.status} error={d.error_message} /></div>
      <dl className="kv">
        <dt>Name</dt><dd>{d.display_name}</dd>
        <dt>File</dt><dd style={{ wordBreak: "break-all" }}>{d.original_filename}</dd>
        <dt>Type</dt><dd>{d.file_type.toUpperCase()}</dd>
        <dt>Size</dt><dd className="num">{fmtSize(d.file_size)}</dd>
        {!!d.page_count && (<><dt>Pages</dt><dd className="num">{d.page_count}</dd></>)}
        {!!d.table_count && (<><dt>Tables</dt><dd className="num">{d.table_count}</dd></>)}
        <dt>Added</dt><dd>{when(d.created_at)}</dd>
      </dl>
      <div className="row" style={{ marginTop: 32 }}>
        <button className="btn sec" onClick={onOpen} disabled={d.status !== "indexed"}>Open document</button>
      </div>
    </>
  );
}

function DocumentTab({ docId, r }: { docId: number; r: Resolved }) {
  const docs = useThread((s) => s.docs);
  const q = useDocumentMarkdown(docId);
  const md = q.data ?? "";
  const span = useMemo(() => {
    if (!md) return null;
    const ev = evidenceOf(r);
    if (ev) return locate(md, ev);
    if (r?.kind === "chip") {
      // no single number: highlight the start of the first cited passage
      const first = r.sources[0]?.content.split("\n").map((l) => l.trim()).find((l) => l.length > 24 && !/[[\]|#*_`]/.test(l));
      const probe = first?.slice(0, 80);
      const i = probe ? md.indexOf(probe) : -1;
      return i >= 0 ? ([i, i + probe!.length] as [number, number]) : null;
    }
    return null;
  }, [md, r]);
  return (
    <>
      <div className="srch">
        <span className="nm" style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{docName(docId, docs)}</span>
      </div>
      {q.isLoading && (
        <div className="doc">
          {[90, 70, 80, 60].map((w, i) => <div key={i} className="sk" style={{ width: `${w}%` }} />)}
        </div>
      )}
      {q.isError && <p className="t2">This document has no readable text to show.</p>}
      {md && <MarkedMarkdown content={md} span={span} />}
    </>
  );
}

export function ContextPane({
  src, tab, onTab, onClose, onNav,
}: {
  src: string; tab: string; onTab: (t: string) => void; onClose: () => void; onNav: (ref: string, tab?: string) => void;
}) {
  const messages = useThread((s) => s.messages);
  const r = useMemo(() => resolveRef(src, messages), [src, messages]);
  const docId = docOf(r);
  const isDoc = r?.kind === "doc";
  const [order, setOrder] = useState<string[]>([]);
  useLayer(true, LEVEL.pane, onClose);

  useEffect(() => setOrder(refOrder()), [src, messages]);
  const i = order.indexOf(src);
  const step = (d: number) => order.length && onNav(order[(i + d + order.length) % order.length]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input, textarea, [contenteditable]") || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "[" || e.key === "]") {
        e.preventDefault();
        step(e.key === "]" ? 1 : -1);
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  });

  const tabs: [string, string][] = isDoc ? [["source", "Details"], ["doc", "Document"]] : [["source", "Source"], ["doc", "Document"]];
  const showNav = !isDoc && tab === "source" && i >= 0 && order.length > 1;
  // a chip or trace from a message no longer in view (another chat): nothing to show
  const missing = !r;

  return (
    <>
      <div className="pane-h" role="tablist">
        {tabs.map(([k, l]) => (
          <button key={k} className={`tab ${k === tab ? "on" : ""}`} role="tab" aria-selected={k === tab} onClick={() => onTab(k)} disabled={k === "doc" && !docId}>
            {l}
          </button>
        ))}
        <span className="grow" />
        {showNav && (
          <span className="pnav">
            <button className="ib cp" onClick={() => step(-1)} title="Previous source ( [ )" aria-label="Previous source"><Ic icon={ChevronLeft} /></button>
            <span className="num">{i + 1} of {order.length}</span>
            <button className="ib cp" onClick={() => step(1)} title="Next source ( ] )" aria-label="Next source"><Ic icon={ChevronRight} /></button>
          </span>
        )}
        <button className="ib" onClick={onClose} title="Close (Esc)" aria-label="Close pane"><Ic icon={X} /></button>
      </div>
      <div className="pane-b" id="paneb">
        {missing && <p className="t2">This source belongs to a message that is not open.</p>}
        {r && tab === "doc" && docId ? (
          <DocumentTab key={`${docId}:${src}`} docId={docId} r={r} />
        ) : r && isDoc ? (
          <DocDetails docId={r.docId} onOpen={() => onTab("doc")} />
        ) : r ? (
          <SourceTab key={src} r={r} onOpenDoc={(d) => (d && d !== docId ? onNav(`d:${d}`, "doc") : onTab("doc"))} />
        ) : null}
      </div>
    </>
  );
}

