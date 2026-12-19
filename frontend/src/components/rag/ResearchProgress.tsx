/**
 * ResearchProgress — the Deep Research plan and its parallel workers.
 *
 * Live: each sub-question shows its state (queued, running with the current
 * tool action, done with its source count, or failed). After completion it
 * also shows the models, time and cost of each stage.
 */
import { CheckCircle2, Clock, Database, FileText, Globe, Loader2, XCircle, type LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";
import type { ResearchInfo, ResearchTaskKind, ResearchTaskStatus } from "@/types";

const KIND: Record<ResearchTaskKind, { icon: LucideIcon; label: string }> = {
  documents: { icon: FileText, label: "Documents" },
  web: { icon: Globe, label: "Web" },
  data: { icon: Database, label: "Data analysis" },
};

function StatusIcon({ status }: { status: ResearchTaskStatus }) {
  if (status === "running") return <Loader2 className="w-3 h-3 animate-spin text-primary" />;
  if (status === "done") return <CheckCircle2 className="w-3 h-3 text-emerald-500" />;
  if (status === "failed") return <XCircle className="w-3 h-3 text-destructive" />;
  return <Clock className="w-3 h-3 text-muted-foreground/60" />;
}

function shortModel(model: string): string {
  return model.replace(/^claude-/, "").replace(/-(\d)-(\d)$/, " $1.$2").replace(/-(\d)$/, " $1");
}

function money(v: number | null | undefined): string {
  return typeof v === "number" ? `$${v.toFixed(v < 0.01 ? 4 : 3)}` : "";
}

export function ResearchProgress({ research }: { research: ResearchInfo }) {
  const done = research.tasks.filter((t) => t.status === "done" || t.status === "failed").length;
  const total = research.tasks.length;
  const cost = research.cost_breakdown;
  return (
    <div className="mt-1.5 space-y-2">
      {research.objective && (
        <p className="text-[11px] text-foreground/80 leading-snug">{research.objective}</p>
      )}
      <div className="h-1 rounded-full bg-muted overflow-hidden" aria-hidden>
        <div className="h-full bg-primary transition-all duration-500" style={{ width: `${total ? (done / total) * 100 : 0}%` }} />
      </div>
      <ul className="space-y-1.5">
        {research.tasks.map((t) => {
          const kind = KIND[t.kind] ?? KIND.documents;
          const Icon = kind.icon;
          return (
            <li key={t.id} className={cn("rounded-md border border-border/50 px-2 py-1.5",
              t.status === "running" && "border-primary/40 bg-primary/5")}>
              <div className="flex items-start gap-1.5">
                <span className="mt-0.5"><StatusIcon status={t.status} /></span>
                <div className="flex-1 min-w-0">
                  <div className="text-[11px] text-foreground/90 leading-snug">{t.question}</div>
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 mt-0.5 text-[10px] text-muted-foreground">
                    <span className="inline-flex items-center gap-0.5"><Icon className="w-2.5 h-2.5" />{kind.label}</span>
                    {t.status === "running" && t.detail && <span className="truncate max-w-[220px]">{t.detail}</span>}
                    {t.status === "done" && <span>{t.source_count} source{t.source_count === 1 ? "" : "s"}</span>}
                    {t.ms > 0 && <span className="tabular-nums">{(t.ms / 1000).toFixed(1)}s</span>}
                    {t.status === "failed" && t.error && <span className="text-destructive/80">{t.error}</span>}
                  </div>
                </div>
              </div>
            </li>
          );
        })}
      </ul>
      <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10px] text-muted-foreground">
        {research.orchestrator_model && <span>Lead: {shortModel(research.orchestrator_model)}</span>}
        {research.worker_model && <span>Workers: {shortModel(research.worker_model)}</span>}
        {typeof research.sources_cited === "number" && (
          <span>{research.sources_cited}/{research.sources_found} sources cited</span>
        )}
        {!!research.charts && <span>{research.charts} chart{research.charts === 1 ? "" : "s"}</span>}
        {cost && (
          <span title="plan / workers / report">
            Cost {money(cost.plan?.estimated_cost_usd)} + {money(cost.workers?.estimated_cost_usd)} + {money(cost.report?.estimated_cost_usd)}
          </span>
        )}
      </div>
    </div>
  );
}
