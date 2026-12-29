import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MotionConfig } from "motion/react";
import { ErrorBoundary } from "../components/feedback/States";
import { ToastProvider } from "../components/feedback/Toast";
import { AppShell } from "../components/layout/AppShell";
import { AuthProvider } from "../lib/auth";
import { ActivityPage } from "../features/activity/ActivityPage";
import { AutomationRulesPage } from "../features/automation/AutomationRulesPage";
import { OverviewPage } from "../features/dashboard/OverviewPage";
import { IncomingEventsPage } from "../features/events/IncomingEventsPage";
import { IntegrationsPage } from "../features/integrations/IntegrationsPage";
import { InvestigationDetailPage } from "../features/investigations/InvestigationDetailPage";
import { InvestigationsListPage } from "../features/investigations/InvestigationsListPage";
import { NewInvestigationPage } from "../features/investigations/NewInvestigationPage";
import { KnowledgeBasePage } from "../features/knowledge-base/KnowledgeBasePage";
import { ReportsPage } from "../features/reports/ReportsPage";
import { SettingsPage } from "../features/settings/SettingsPage";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 10_000,
      retry: 1,
      refetchOnWindowFocus: false,
    },
  },
});

export default function App() {
  return (
    <ErrorBoundary>
      <MotionConfig reducedMotion="user">
        <QueryClientProvider client={queryClient}>
          <AuthProvider>
            <ToastProvider>
              <BrowserRouter>
                <AppShell>
                  <Routes>
                    <Route path="/" element={<OverviewPage />} />
                    <Route path="/investigations" element={<InvestigationsListPage />} />
                    <Route path="/investigations/new" element={<NewInvestigationPage />} />
                    <Route path="/investigations/:id" element={<InvestigationDetailPage />} />
                    <Route path="/events" element={<IncomingEventsPage />} />
                    <Route path="/automation" element={<AutomationRulesPage />} />
                    <Route path="/integrations" element={<IntegrationsPage />} />
                    <Route path="/reports" element={<ReportsPage />} />
                    <Route path="/knowledge-base" element={<KnowledgeBasePage />} />
                    <Route path="/activity" element={<ActivityPage />} />
                    <Route path="/settings" element={<SettingsPage />} />
                    <Route path="*" element={<Navigate to="/" replace />} />
                  </Routes>
                </AppShell>
              </BrowserRouter>
            </ToastProvider>
          </AuthProvider>
        </QueryClientProvider>
      </MotionConfig>
    </ErrorBoundary>
  );
}
