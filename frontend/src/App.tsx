import { Navigate, Route, Routes } from "react-router-dom";
import { useAuth } from "./auth/auth";
import type { ReactNode } from "react";
import { Layout } from "./components/Layout";
import { LoginPage } from "./pages/LoginPage";
import { DashboardPage } from "./pages/DashboardPage";
import { AccountsPage } from "./pages/AccountsPage";
import { AccountDetailPage } from "./pages/AccountDetailPage";
import { FormsPage } from "./pages/FormsPage";
import { LiveConsolePage } from "./pages/LiveConsolePage";
import { DocsPage } from "./pages/DocsPage";
import { DemoPage } from "./pages/DemoPage";
import { MobilePage } from "./pages/MobilePage";
import { DeveloperPortalPage } from "./pages/DeveloperPortalPage";
import { CommitteePage } from "./pages/CommitteePage";

function Protected({ children }: { children: ReactNode }) {
  const { authenticated } = useAuth();
  return authenticated ? <>{children}</> : <Navigate to="/login" replace />;
}

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      {/* Démo publique : elle n'utilise que l'API d'intégration (clé API de la plateforme). */}
      <Route path="/demo" element={<DemoPage />} />
      <Route path="/m" element={<MobilePage />} />
      <Route path="/dev" element={<DeveloperPortalPage />} />
      <Route
        path="/"
        element={
          <Protected>
            <Layout />
          </Protected>
        }
      >
        <Route index element={<DashboardPage />} />
        <Route path="accounts" element={<AccountsPage />} />
        <Route path="accounts/:id" element={<AccountDetailPage />} />
        <Route path="accounts/:id/forms" element={<FormsPage />} />
        <Route path="console" element={<LiveConsolePage />} />
        <Route path="docs" element={<DocsPage />} />
        <Route path="comite" element={<CommitteePage />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
