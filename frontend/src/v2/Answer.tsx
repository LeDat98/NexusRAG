/**
 * One assistant answer (03 §5): status line, markdown with traced numbers and
 * source chips, analysis blocks, charts, the not-found notice and actions.
 *
 * Traced numbers and chips only carry a `data-ref`; the hover popover and the
 * click that opens the context pane are handled once, by V2App.
 */
import { memo, useMemo, useState, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import { toast } from "sonner";
import { Link } from "react-router-dom";
import {
  AlertTriangle, Check, CheckCircle2, ChevronDown, ChevronRight, Copy, FileText, Globe, Image as ImageIcon,
  Loader2, Plug, RotateCcw, Sigma, Sparkles, Table2,
} from "lucide-react";
import type { ChatSourceChunk } from "@/types";
import { ChartBlock, parseChartSpec } from "@/components/rag/ChartBlock";
import { prepareAnswer, trimPartialCite, type Segment } from "./prepare";
import { findSource, useThread } from "./ctx";
import { isOutside, sourceLabel, type V2DocumentInfo } from "./data";
import { Approvals } from "./Approvals";
import { Ic } from "./ui";
import type { V2Message } from "./types";
import { shortModel, usageLine } from "./usage";
import { useUi } from "./prefs";

const CHIP_MAX = 24;

export function sourceIcon(s: Pick<ChatSourceChunk, "source_type"> | undefined, docs?: Map<number, V2DocumentInfo>, docId?: number) {
  if (s?.source_type === "web") return Globe;
  if (s?.source_type === "tool") return Plug;
  if (s?.source_type === "data") return Table2;
  const ft = docId != null ? docs?.get(docId)?.file_type?.toLowerCase() : undefined;
  if (ft && ["csv", "xlsx", "xls", "tsv"].includes(ft)) return Table2;
  return FileText;
}

/** "Annual report · p.3": short name + page, at most 24 characters (03 §5.3). */
export function chipLabel(s: ChatSourceChunk, docs: Map<number, V2DocumentInfo>): string {
  const full = sourceLabel(s, docs);
  if (full.length <= CHIP_MAX) return full;
  const page = !isOutside(s.source_type) && s.page_no ? ` · p.${s.page_no}` : "";
  const name = full.slice(0, full.length - page.length);
  return name.slice(0, Math.max(4, CHIP_MAX - page.length - 1)).trimEnd() + "…" + page;
}

function textOf(node: ReactNode): string {
  if (node == null || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (typeof node === "object" && "props" in node) return textOf((node.props as { children?: ReactNode }).children);
  return "";
}

// ---------------------------------------------------------------------------
// Inline pieces
// ---------------------------------------------------------------------------
function Chip({ refId, ids, msg }: { refId: string; ids: string[]; msg: V2Message }) {
  const { messages, docs } = useThread();
  const found = ids.map((id) => findSource(messages, msg, id)).filter((s): s is ChatSourceChunk => !!s);
  const imgs = ids.filter((id) => id.startsWith("IMG-")).map((id) => msg.images.find((i) => `IMG-${i.ref_id}` === id)).filter(Boolean);
  if (!found.length) {
    const img = imgs[0];
    if (!img) return null;
    return (
      <a className="chip" href={img.url} target="_blank" rel="noreferrer" aria-label={`Figure on page ${img.page_no}`}>
        <Ic icon={ImageIcon} />
        {`Figure · p.${img.page_no}`}
      </a>
    );
  }
  const first = found[0];
  const label = chipLabel(first, docs);
  const more = found.length - 1;
  return (
    <button className="chip" data-ref={refId} aria-haspopup="dialog" aria-label={`Source: ${sourceLabel(first, docs)}${more ? `, and ${more} more` : ""}`}>
      <Ic icon={sourceIcon(first, docs, first.document_id)} />
      {label}
      {more > 0 && <span className="t3"> +{more}</span>}
    </button>
  );
}

function AnalysisBlock({ children }: { children: ReactNode }) {
  return (
    <div className="analysis" role="note" aria-label="Analysis, not stated in your documents">
      <div className="albl">
        <Ic icon={Sigma} />
        Analysis · not stated in your documents
      </div>
      {children}
    </div>
  );
}

/** The skills the assistant followed for this answer (08 §F3). */
export function SkillsUsed({ msg }: { msg: V2Message }) {
  const ws = useThread((s) => s.ws);
  const names = [...new Set(msg.steps.map((s) => s.skill).filter((n): n is string => !!n))];
  if (!names.length) return null;
  return (
    <div className="skused">
      <Ic icon={Sparkles} className="t3" />
      <span>Followed skill{names.length === 1 ? "" : "s"}</span>
      {names.map((n) => (
        <Link key={n} className="chip mono" to={`/w/${ws}/skills`} title="Skills are instructions written for a kind of request">
          /{n}
        </Link>
      ))}
    </div>
  );
}

function StatusLine({ msg }: { msg: V2Message }) {
  const [open, setOpen] = useState(false);
  const docs = new Set(msg.sources.filter((s) => !isOutside(s.source_type)).map((s) => s.document_id)).size;
  const web = msg.sources.filter((s) => s.source_type === "web").length;
  const tools = msg.sources.filter((s) => s.source_type === "tool").length;
  const tasks = msg.research?.tasks ?? [];
  if (msg.streaming) {
    const last = msg.steps[msg.steps.length - 1];
    const running = tasks.filter((t) => t.status === "running" || t.status === "pending").length;
    const label = tasks.length
      ? `Researching · ${tasks.length - running} of ${tasks.length} questions done`
      : last?.detail || (msg.content ? "Writing" : "Thinking");
    return (
      <div className="status" role="status" aria-live="polite">
        <Ic icon={Loader2} className="spin t3" />
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: 560 }}>{label}</span>
      </div>
    );
  }
  const parts: string[] = [];
  if (tasks.length) parts.push(`Researched ${tasks.length} question${tasks.length === 1 ? "" : "s"}`);
  if (docs) parts.push(`Searched ${docs} document${docs === 1 ? "" : "s"}`);
  if (web) parts.push(`${web} web page${web === 1 ? "" : "s"}`);
  if (tools) parts.push(`${tools} tool result${tools === 1 ? "" : "s"}`);
  if (msg.steps.length) parts.push(`${msg.steps.length} step${msg.steps.length === 1 ? "" : "s"}`);
  if (msg.elapsedMs) parts.push(`${Math.max(1, Math.round(msg.elapsedMs / 1000))}s`);
  if (!parts.length) return null;
  const rows = tasks.length
    ? tasks.map((t) => `${t.question}${t.status === "failed" ? " (failed)" : ""}`)
    : msg.steps.map((s) => s.detail || s.step);
  return (
    <>
      <button className="status" aria-expanded={open} onClick={() => setOpen(!open)} disabled={!rows.length}>
        <Ic icon={CheckCircle2} className="ok" />
        <span>{parts.join(" · ")}</span>
        {rows.length > 0 && <Ic icon={open ? ChevronDown : ChevronRight} />}
      </button>
      {open && (
        <div className="steps">
          {rows.map((r, i) => (
            <div key={i}>
              <Ic icon={Check} className="t3" />
              <span>{r}</span>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

function ModelErrorNotice({ msg, onRetry }: { msg: V2Message; onRetry?: () => void }) {
  const failed = msg.provenance?.model_error;
  if (!failed) return null;
  const who = failed.model ? shortModel(failed.model) : "The model";
  return (
    <div className="notice err" role="alert" style={{ marginTop: 4 }}>
      <div className="row" style={{ alignItems: "flex-start" }}>
        <Ic icon={AlertTriangle} className="err-text" />
        <div className="grow">
          <div style={{ fontWeight: 500 }}>{who} could not answer</div>
          <p className="sm t2" style={{ marginTop: 4 }}>
            {failed.message} The problem is with the model, not your documents. A workspace owner can choose
            another model in Settings.
          </p>
        </div>
        {onRetry && (
          <button className="btn sec cp" onClick={onRetry}>
            <Ic icon={RotateCcw} />
            Retry
          </button>
        )}
      </div>
    </div>
  );
}

function DeclinedNote({ msg }: { msg: V2Message }) {
  const d = msg.provenance?.declined;
  if (!d) return null;
  const category = d.category && d.category !== "unspecified" ? ` (${d.category.replace(/_/g, " ")})` : "";
  return (
    <p className="sm t2" role="note" style={{ marginTop: 8 }}>
      The model's safety filter stopped this answer{category}. This is not a gap in your documents; rephrasing the
      question usually helps.
    </p>
  );
}

function NotFoundNotice({ msg }: { msg: V2Message }) {
  const nf = msg.provenance?.not_found;
  const ws = useThread((s) => s.ws);
  if (!nf) return null;
  return (
    <div className="notfound" role="note">
      <div className="row" style={{ fontWeight: 500 }}>
        <Ic icon={AlertTriangle} className="t2" />
        Not found in your documents
      </div>
      <p className="sm t2" style={{ marginTop: 6 }}>
        {nf.searched.length > 0 && (
          <>
            Searched for{" "}
            {nf.searched.map((q, i) => (
              <span key={i}>
                {i > 0 && ", "}
                <span className="q">{q}</span>
              </span>
            ))}
            .{" "}
          </>
        )}
        Read {nf.sources_seen} passage{nf.sources_seen === 1 ? "" : "s"}; none of them answered the question.
        {!!nf.indexing_documents && (
          <>
            {" "}
            {nf.indexing_documents} document{nf.indexing_documents === 1 ? " is" : "s are"} still being read.{" "}
            <Link className="lnk" to={`/w/${ws}/documents`}>
              See documents
            </Link>
          </>
        )}
      </p>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Markdown
// ---------------------------------------------------------------------------
function useComponents(msg: V2Message): Components {
  return useMemo<Components>(() => {
    const ns = msg.key;
    return {
      a: ({ href, children }) => {
        if (href?.startsWith("#t:")) {
          return (
            <span className="tn" data-ref={href.slice(1)} tabIndex={0} role="button" aria-haspopup="dialog">
              {children}
            </span>
          );
        }
        if (href?.startsWith("#s:")) {
          const ref = href.slice(1);
          const ids = ref.slice(ref.lastIndexOf("/") + 1).split(".");
          return <Chip refId={ref} ids={ids} msg={msg} />;
        }
        return (
          <a className="ext" href={href} target="_blank" rel="noopener noreferrer">
            {children}
          </a>
        );
      },
      table: ({ children }) => (
        <div className="tscroll">
          <table>{children}</table>
        </div>
      ),
      pre: ({ children }) => <>{children}</>,
      code: ({ className, children }) => {
        const lang = /language-(\w+)/.exec(className || "")?.[1];
        const text = textOf(children);
        if (!lang && !text.includes("\n")) return <code>{children}</code>;
        if (lang === "chart") {
          const spec = parseChartSpec(text);
          if (spec) {
            const find = (id: string) => findSource(useThread.getState().messages, msg, id);
            return (
              <div className="wide">
                <ChartBlock
                  spec={spec}
                  resolveSource={find}
                  renderSource={(id) => (find(id) ? <Chip refId={`s:${ns}/${id}`} ids={[id]} msg={msg} /> : null)}
                />
              </div>
            );
          }
        }
        return (
          <pre className="formula" style={{ whiteSpace: "pre-wrap" }}>
            <code>{children}</code>
          </pre>
        );
      },
    };
  }, [msg]);
}

function Md({ text, components }: { text: string; components: Components }) {
  return (
    <ReactMarkdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]} components={components}>
      {text}
    </ReactMarkdown>
  );
}

// ---------------------------------------------------------------------------
// Answer
// ---------------------------------------------------------------------------
function copyText(msg: V2Message, docs: Map<number, V2DocumentInfo>): string {
  const used = new Set((msg.content.match(/\[([A-Za-z0-9]{4})\]/g) ?? []).map((x) => x.slice(1, -1)));
  const body = msg.content.replace(/```analysis[^\n]*\n([\s\S]*?)```/g, "Analysis (not stated in the documents): $1");
  const lines = msg.sources
    .filter((s) => used.has(String(s.index)))
    .map((s) => `[${s.index}] ${sourceLabel(s, docs)}${s.url ? ` ${s.url}` : ""}`);
  return lines.length ? `${body}\n\nSources\n${lines.join("\n")}` : body;
}

export const Answer = memo(function Answer({ msg, onRetry }: { msg: V2Message; onRetry?: () => void }) {
  const docs = useThread((s) => s.docs);
  const components = useComponents(msg);
  const segments: Segment[] = useMemo(() => {
    const known = (id: string) =>
      msg.sources.some((s) => String(s.index) === id) || msg.images.some((i) => `IMG-${i.ref_id}` === id);
    const text = msg.streaming ? trimPartialCite(msg.content) : msg.content;
    return prepareAnswer(text, msg.streaming ? null : msg.provenance, known, msg.key);
  }, [msg]);
  const failed = !msg.streaming && !!msg.provenance?.model_error;

  return (
    <article className="ans" aria-label="Answer" aria-busy={!!msg.streaming}>
      <SkillsUsed msg={msg} />
      <StatusLine msg={msg} />
      <Approvals msg={msg} />
      {failed && <ModelErrorNotice msg={msg} onRetry={onRetry} />}
      {!failed && segments.map((s, i) =>
        s.kind === "analysis" ? (
          <AnalysisBlock key={i}>
            <Md text={s.text} components={components} />
          </AnalysisBlock>
        ) : (
          <Md key={i} text={s.text} components={components} />
        ),
      )}
      {msg.streaming && msg.content && <span className="caret" aria-hidden />}
      {!msg.streaming && !failed && !msg.provenance?.declined && <NotFoundNotice msg={msg} />}
      {!msg.streaming && <DeclinedNote msg={msg} />}
      {msg.error && (
        <div className={`notice ${msg.error === "Stopped" ? "" : "err"}`} style={{ marginTop: 12 }}>
          <div className="row">
            <Ic icon={AlertTriangle} className={msg.error === "Stopped" ? "t2" : "err-text"} />
            <span className="grow">{msg.error === "Stopped" ? "You stopped this answer." : msg.error}</span>
            {onRetry && (
              <button className="btn sec cp" onClick={onRetry}>
                <Ic icon={RotateCcw} />
                Retry
              </button>
            )}
          </div>
        </div>
      )}
      {!msg.streaming && !msg.error && !failed && msg.content && (
        <div className="acts">
          <button
            className="ib cp"
            title="Copy with sources"
            aria-label="Copy with sources"
            onClick={() => {
              navigator.clipboard?.writeText(copyText(msg, docs)).then(
                () => toast.success("Copied with sources"),
                () => toast.error("Could not copy"),
              );
            }}
          >
            <Ic icon={Copy} />
          </button>
          {onRetry && (
            <button className="ib cp" title="Retry" aria-label="Retry" onClick={onRetry}>
              <Ic icon={RotateCcw} />
            </button>
          )}
          <UsageLine msg={msg} />
        </div>
      )}
    </article>
  );
});

/** Model, tokens and cost of an answer (08 §10); adapts to paid, local and unpriced models. */
export function UsageLine({ msg }: { msg: V2Message }) {
  const on = useUi("usage_line");
  const line = usageLine(msg.usage);
  if (!line || !on) return null;
  return (
    <span className={`usage ${line.kind ?? ""}`} title={line.title} data-billing={line.kind ?? undefined}>
      {line.text}
    </span>
  );
}
