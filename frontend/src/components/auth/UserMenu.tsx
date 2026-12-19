/** Signed-in user + sign-out (multi-user mode only). */
import { LogOut, Shield, User as UserIcon } from "lucide-react";
import { Link } from "react-router-dom";
import { api } from "@/lib/api";
import { useAuthStore } from "@/stores/authStore";

export function UserMenu() {
  const { config, user, clear } = useAuthStore();
  if (config?.mode !== "required" || !user) return null;

  const signOut = async () => {
    try {
      await api.post("/auth/logout");
    } catch {
      /* the session is dropped locally either way */
    }
    clear();
  };

  return (
    <div className="flex items-center gap-1.5 pl-2 ml-1 border-l border-border">
      {user.is_admin && (
        <Link
          to="/admin"
          className="p-1 rounded text-muted-foreground hover:text-foreground"
          title="Administration: users and audit log"
        >
          <Shield className="w-4 h-4" />
        </Link>
      )}
      <span className="flex items-center gap-1 text-xs text-muted-foreground max-w-[180px] truncate" title={user.email}>
        <UserIcon className="w-3.5 h-3.5 flex-shrink-0" />
        {user.name || user.email}
      </span>
      <button
        onClick={signOut}
        className="p-1 rounded text-muted-foreground hover:text-foreground"
        title="Sign out"
        aria-label="Sign out"
      >
        <LogOut className="w-4 h-4" />
      </button>
    </div>
  );
}
