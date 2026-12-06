import { Navigate, Route, Routes, useLocation } from "react-router";

import { useSession } from "./auth/SessionContext";
import { AgentEditorPage } from "./agents/AgentEditorPage";
import { AgentList } from "./agents/AgentList";
import { ChangeReview } from "./changes/ChangeReview";
import { ChangeDetail, ChangesPage } from "./changes/ChangesPage";
import { AppShell } from "./components/AppShell";
import { EmptyState } from "./components/EmptyState";
import { SessionExpiredModal } from "./components/SessionDialogs";
import { en } from "./i18n/en";
import { ConfigEditor } from "./bmad/ConfigEditor";
import { DefectsOverviewPage } from "./defects/DefectsOverviewPage";
import { ProjectDefectsPage } from "./defects/ProjectDefectsPage";
import { SkillCatalog } from "./bmad/SkillCatalog";
import { SkillDetail } from "./bmad/SkillDetail";
import { BmadOverview } from "./pages/BmadOverview";
import { LoginPage } from "./pages/LoginPage";
import { DefaultFlowEditorPage } from "./flows/DefaultFlowEditorPage";
import { ProjectFlowEditorPage } from "./flows/ProjectFlowEditorPage";
import { ProjectFlowPage } from "./projects/ProjectFlowPage";
import { ProjectsPage } from "./projects/ProjectsPage";

function Section({ title, empty }: { title: string; empty: { title: string; body: string } }) {
  return (
    <AppShell title={title}>
      <section className="panel glass">
        <EmptyState title={empty.title} body={empty.body} />
      </section>
    </AppShell>
  );
}

function Splash() {
  const { status, refresh } = useSession();
  return (
    <main className="login-page">
      <section className="login-card glass" aria-live="polite">
        {status === "error" ? (
          <>
            <p className="form-error">{en.errors.offline}</p>
            <button type="button" className="button button--primary button--block" onClick={() => void refresh()}>
              {en.errors.retry}
            </button>
          </>
        ) : (
          <p>{en.session.loading}</p>
        )}
      </section>
    </main>
  );
}

export function App() {
  const { status } = useSession();
  const location = useLocation();

  if (status === "loading" || status === "error") return <Splash />;

  if (status === "anonymous") {
    if (location.pathname === "/login") return <LoginPage />;
    const next = encodeURIComponent(location.pathname + location.search);
    return <Navigate to={`/login?next=${next}`} replace />;
  }

  return (
    <>
      <Routes>
        <Route path="/login" element={<Navigate to="/" replace />} />
        <Route
          path="/"
          element={
            <AppShell title={en.nav.projects}>
              <ProjectsPage />
            </AppShell>
          }
        />
        <Route
          path="/p/:name"
          element={
            <AppShell title={en.nav.projects}>
              <ProjectFlowPage />
            </AppShell>
          }
        />
        <Route
          path="/p/:name/flow"
          element={
            <AppShell title={en.nav.projects}>
              <ProjectFlowEditorPage />
            </AppShell>
          }
        />
        <Route
          path="/p/:name/defects"
          element={
            <AppShell title={en.nav.projects}>
              <ProjectDefectsPage />
            </AppShell>
          }
        />
        <Route path="/p/*" element={<Section title={en.empty.notFound.title} empty={en.empty.notFound} />} />
        <Route
          path="/flow/default"
          element={
            <AppShell title={en.nav.defaultFlow}>
              <DefaultFlowEditorPage />
            </AppShell>
          }
        />
        <Route
          path="/agents"
          element={
            <AppShell title={en.nav.agents}>
              <AgentList />
            </AppShell>
          }
        />
        <Route
          path="/agents/new"
          element={
            <AppShell title={en.nav.agents}>
              <AgentEditorPage create />
            </AppShell>
          }
        />
        <Route
          path="/agents/:name"
          element={
            <AppShell title={en.nav.agents}>
              <AgentEditorPage />
            </AppShell>
          }
        />
        <Route path="/agents/*" element={<Section title={en.nav.agents} empty={en.empty.agents} />} />
        <Route
          path="/bmad"
          element={
            <AppShell title={en.nav.bmad}>
              <BmadOverview />
            </AppShell>
          }
        />
        <Route
          path="/bmad/skills"
          element={
            <AppShell title={en.nav.bmad}>
              <SkillCatalog />
            </AppShell>
          }
        />
        <Route
          path="/bmad/skills/:id"
          element={
            <AppShell title={en.nav.bmad}>
              <SkillDetail />
            </AppShell>
          }
        />
        <Route
          path="/bmad/config"
          element={
            <AppShell title={en.nav.bmad}>
              <ConfigEditor />
            </AppShell>
          }
        />
        <Route path="/bmad/*" element={<Section title={en.nav.bmad} empty={en.empty.bmad} />} />
        <Route
          path="/defects"
          element={
            <AppShell title={en.nav.defects}>
              <DefectsOverviewPage />
            </AppShell>
          }
        />
        <Route
          path="/changes/review"
          element={
            <AppShell title={en.nav.changes}>
              <ChangeReview />
            </AppShell>
          }
        />
        <Route
          path="/changes/:changeId"
          element={
            <AppShell title={en.nav.changes}>
              <ChangeDetail />
            </AppShell>
          }
        />
        <Route
          path="/changes"
          element={
            <AppShell title={en.nav.changes}>
              <ChangesPage />
            </AppShell>
          }
        />
        <Route path="*" element={<Section title={en.empty.notFound.title} empty={en.empty.notFound} />} />
      </Routes>
      <SessionExpiredModal />
    </>
  );
}
