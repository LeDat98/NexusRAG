/** Budget banner above the composer (08 §10). Hidden for local models. */
import { useState } from "react";
import { AlertTriangle, Info, X } from "lucide-react";
import { useBudget } from "./data";
import { Ic } from "./ui";
import { budgetBanner, type Banner } from "./usage";

const dismissedKey = (ws: number) => `nexusrag_v2_budget_dismissed_${ws}`;

/** The banner for a workspace, or null; also tells the composer when it is paused. */
export function useBudgetBanner(ws: number): [Banner | null, () => void] {
  const budget = useBudget(ws);
  const [, rerender] = useState(0);
  const banner = budgetBanner(budget.data, localStorage.getItem(dismissedKey(ws)));
  const dismiss = () => {
    if (!banner) return;
    localStorage.setItem(dismissedKey(ws), banner.dismissKey);
    rerender((n) => n + 1);
  };
  return [banner, dismiss];
}

export function BudgetBanner({ banner, onDismiss }: { banner: Banner | null; onDismiss: () => void }) {
  if (!banner) return null;
  return (
    <div className={`budget ${banner.level}`} role={banner.blocked ? "alert" : "status"} aria-live="polite">
      <Ic icon={banner.level === "notice" ? Info : AlertTriangle} className="bi" />
      <span>
        {banner.text}
        {banner.note && <span className="note">{banner.note}</span>}
      </span>
      {banner.dismissible && (
        <button className="ib x" title="Hide until it changes" aria-label="Hide budget notice" onClick={onDismiss}>
          <Ic icon={X} />
        </button>
      )}
    </div>
  );
}
