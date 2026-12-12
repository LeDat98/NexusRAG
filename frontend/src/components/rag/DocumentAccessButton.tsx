/**
 * DocumentAccessButton — who may read a document (multi-user mode).
 * "Workspace" = every member; "Restricted" = owners, the uploader and the
 * members ticked here. Enforced by the backend at retrieval time.
 */
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Lock, LockOpen, Loader2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Button } from "@/components/ui/button";
import type { Document, DocumentAccess, WorkspaceMember } from "@/types";

interface AccessInfo {
  document_id: number;
  access: DocumentAccess;
  user_ids: number[];
}

export function DocumentAccessButton({ doc, canManage }: { doc: Document; canManage: boolean }) {
  const qc = useQueryClient();
  const restricted = doc.access === "restricted";
  const [open, setOpen] = useState(false);
  const [access, setAccess] = useState<DocumentAccess>(doc.access ?? "workspace");
  const [members, setMembers] = useState<WorkspaceMember[]>([]);
  const [granted, setGranted] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const [info, ms] = await Promise.all([
        api.get<AccessInfo>(`/documents/${doc.id}/access`),
        api.get<WorkspaceMember[]>(`/workspaces/${doc.workspace_id}/members`),
      ]);
      setAccess(info.access);
      setGranted(new Set(info.user_ids));
      setMembers(ms);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Cannot load access rules");
    }
  };

  const save = async () => {
    setBusy(true);
    try {
      await api.put(`/documents/${doc.id}/access`, {
        access,
        user_ids: access === "restricted" ? [...granted] : [],
      });
      toast.success(access === "restricted" ? "Document restricted" : "Document visible to the workspace");
      qc.invalidateQueries({ predicate: (q) => q.queryKey[0] === "documents" || q.queryKey[0] === "rag-stats" });
      setOpen(false);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Failed to update access");
    } finally {
      setBusy(false);
    }
  };

  const badge = (
    <span
      className={cn(
        "inline-flex items-center gap-1 px-1.5 py-0.5 text-[10px] font-medium rounded",
        restricted ? "bg-amber-400/15 text-amber-500" : "text-muted-foreground",
      )}
      title={restricted ? "Restricted: owners, the uploader and selected members" : "Visible to all members"}
    >
      {restricted ? <Lock className="w-3 h-3" /> : <LockOpen className="w-3 h-3" />}
      {restricted ? "Restricted" : null}
    </span>
  );

  if (!canManage) return restricted ? badge : null;

  return (
    <Popover
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (o) load();
      }}
    >
      <PopoverTrigger asChild onClick={(e) => e.stopPropagation()}>
        <button aria-label="Document access">{badge}</button>
      </PopoverTrigger>
      <PopoverContent className="w-64 p-3 space-y-2" onClick={(e) => e.stopPropagation()}>
        <p className="text-xs font-medium">Who can read this document?</p>
        <label className="flex items-center gap-2 text-xs">
          <input type="radio" checked={access === "workspace"} onChange={() => setAccess("workspace")} />
          All workspace members
        </label>
        <label className="flex items-center gap-2 text-xs">
          <input type="radio" checked={access === "restricted"} onChange={() => setAccess("restricted")} />
          Owners, the uploader and:
        </label>
        {access === "restricted" && (
          <ul className="max-h-40 overflow-y-auto pl-5 space-y-1">
            {members
              .filter((m) => m.role !== "owner" && m.user_id !== doc.uploaded_by)
              .map((m) => (
                <li key={m.user_id}>
                  <label className="flex items-center gap-2 text-xs">
                    <input
                      type="checkbox"
                      checked={granted.has(m.user_id)}
                      onChange={(e) => {
                        const next = new Set(granted);
                        if (e.target.checked) next.add(m.user_id);
                        else next.delete(m.user_id);
                        setGranted(next);
                      }}
                    />
                    <span className="truncate" title={m.email}>{m.name || m.email}</span>
                  </label>
                </li>
              ))}
          </ul>
        )}
        <Button size="sm" className="h-7 text-xs w-full" onClick={save} disabled={busy}>
          {busy && <Loader2 className="w-3 h-3 mr-1 animate-spin" />} Save
        </Button>
      </PopoverContent>
    </Popover>
  );
}
