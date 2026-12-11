/**
 * Suggested questions (08 §F1): follow-ups under the latest answer and
 * starters on a new chat. Every item was checked on the server against the
 * documents, so each row names the passage it comes from.
 */
import { CornerDownRight, Loader2, MessageSquare } from "lucide-react";
import { useFollowups, useStarters } from "./data";
import { Ic } from "./ui";
import type { Suggestion, V2Message } from "./types";

const where = (s: Suggestion) =>
  s.basis.page_no ? `${s.basis.doc_name} · p.${s.basis.page_no}` : s.basis.doc_name;

function List({
  items, caption, icon, onPick, disabled, label,
}: {
  items: Suggestion[];
  caption: string;
  icon: typeof MessageSquare;
  onPick: (text: string) => void;
  disabled?: boolean;
  label: string;
}) {
  return (
    <div className="sugg" role="group" aria-label={label}>
      <div className="cap" style={{ marginBottom: -4 }}>{caption}</div>
      {items.map((s) => (
        <button key={s.text} onClick={() => onPick(s.text)} disabled={disabled} title={`Answerable from ${where(s)}`}>
          <Ic icon={icon} className="t3" />
          <span className="grow sq">{s.text}</span>
          <span className="cap sgsrc">{where(s)}</span>
        </button>
      ))}
    </div>
  );
}

export function Followups({
  ws, msg, onPick, disabled,
}: {
  ws: number;
  msg: V2Message;
  onPick: (text: string) => void;
  disabled?: boolean;
}) {
  const q = useFollowups(ws, msg);
  if (q.isFetching && !q.data) {
    return (
      <div className="cap row sugg-wait" role="status" style={{ gap: 6 }}>
        <Ic icon={Loader2} className="spin" />
        Finding follow-up questions your documents can answer…
      </div>
    );
  }
  if (!q.data?.length) return null;
  return (
    <List
      items={q.data}
      caption="Follow-up questions your documents can answer"
      label="Suggested follow-up questions"
      icon={CornerDownRight}
      onPick={onPick}
      disabled={disabled}
    />
  );
}

export function Starters({
  ws, enabled, docsVersion, onPick,
}: {
  ws: number;
  enabled: boolean;
  docsVersion: string;
  onPick: (text: string) => void;
}) {
  const q = useStarters(ws, enabled, docsVersion);
  if (q.isLoading && enabled) {
    return (
      <div className="sugg" aria-busy>
        <div className="cap" style={{ marginBottom: -4 }}>Suggested from your documents</div>
        {[80, 65, 72].map((w) => <div key={w} className="sk" style={{ width: `${w}%`, height: 20 }} />)}
      </div>
    );
  }
  if (!q.data?.length) return null;
  return (
    <List
      items={q.data}
      caption="Suggested from your documents"
      label="Suggested questions"
      icon={MessageSquare}
      onPick={onPick}
    />
  );
}
