/**
 * Suggested questions (08 §F1): follow-ups under the latest answer and
 * starters on a new chat. Every item was checked on the server against the
 * documents, so each row names the passage it comes from.
 *
 * And a skill offer (08 F3.5): when the person said how answers should be
 * given, and meant it to last or said it again in another chat.
 */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { CornerDownRight, Loader2, MessageSquare, Sparkles } from "lucide-react";
import { toast } from "sonner";
import {
  dismissSkillSuggestion, qk, useFollowups, useSkillSuggestion, useStarters, type SkillSuggestion,
} from "./data";
import { draftFrom } from "./Skills";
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

const offerText = (s: SkillSuggestion) =>
  s.why === "repeated"
    ? `You have asked for this in ${s.chats} chats. A skill applies it every time, in every chat.`
    : "You asked for this from now on. A skill applies it in every chat, and you can read and change it.";

/** "Make this a skill?" under the latest answer; nothing is saved without the person. */
export function SkillOffer({ ws, msg, disabled }: { ws: number; msg: V2Message; disabled?: boolean }) {
  const q = useSkillSuggestion(ws, msg);
  const qc = useQueryClient();
  const nav = useNavigate();
  const [busy, setBusy] = useState(false);
  const s = q.data;
  if (!s) return null;
  const key = qk.skillSuggestion(ws, msg.key);
  const hide = () => qc.setQueryData(key, null);

  const make = async () => {
    setBusy(true);
    const r = await draftFrom(ws, { suggestion_id: s.id }, nav);
    setBusy(false);
    if (r !== "failed") hide();           // drafted: the server does not offer it again
  };
  const notNow = async () => {
    hide();
    try {
      await dismissSkillSuggestion(ws, s.id);
    } catch (e) {
      qc.setQueryData(key, s);
      toast.error((e as Error).message || "Could not dismiss the suggestion");
    }
  };

  return (
    <section className="skoffer" aria-label="Skill suggestion">
      <Ic icon={Sparkles} className="t3" />
      <div className="grow">
        <div className="sm skwish">Make “{s.wish}” a skill?</div>
        <div className="cap">{offerText(s)}</div>
      </div>
      <div className="row skact">
        <button className="btn ghost cp" onClick={notNow} disabled={busy}>Not now</button>
        <button className="btn sec cp" onClick={make} disabled={busy || disabled}>
          {busy ? <Ic icon={Loader2} className="spin" /> : null}Make a skill
        </button>
      </div>
    </section>
  );
}
