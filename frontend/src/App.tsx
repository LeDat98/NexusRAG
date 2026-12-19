import { BrowserRouter, Routes, Route, Navigate } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Toaster } from "sonner";
import { useThemeStore } from "@/stores/useThemeStore";
import { AppShell } from "@/components/layout/AppShell";
import { KnowledgeBasesPage } from "@/pages/KnowledgeBasesPage";
import { WorkspacePage } from "@/pages/WorkspacePage";
import { AdminPage } from "@/pages/AdminPage";
import { AuthGate } from "@/components/auth/AuthGate";
import { readUiFlag } from "@/v2/flag";
import { V2Shell } from "@/v2/V2App";

// read once at start-up: ?ui=v2 / ?ui=classic switch it (see v2/flag.ts)
const UI_V2 = readUiFlag();

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

function AppRoutes() {
  return (
    <Routes>
      {UI_V2 && (
        <>
          <Route path="/" element={<V2Shell />} />
          <Route path="/w/:ws" element={<V2Shell />} />
          <Route path="/w/:ws/c/:chatId" element={<V2Shell />} />
          <Route path="/w/:ws/documents" element={<V2Shell />} />
          <Route path="/w/:ws/prompts" element={<V2Shell />} />
          <Route path="/w/:ws/skills" element={<V2Shell />} />
          <Route path="/w/:ws/tools" element={<V2Shell />} />
          <Route path="/w/:ws/marketplace" element={<V2Shell />} />
          <Route path="/w/:ws/settings" element={<V2Shell />} />
        </>
      )}
      <Route element={<AppShell />}>
        {!UI_V2 && <Route path="/" element={<KnowledgeBasesPage />} />}
        <Route path="/knowledge-bases/:workspaceId" element={<WorkspacePage />} />
        <Route path="/admin" element={<AdminPage />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}

function App() {
  const theme = useThemeStore((s) => s.theme);

  return (
    <QueryClientProvider client={queryClient}>
      <AuthGate>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthGate>
      <Toaster
        theme={theme}
        position="bottom-right"
        richColors
        toastOptions={{
          duration: 4000,
          className: "text-sm",
        }}
      />
    </QueryClientProvider>
  );
}

export default App;
