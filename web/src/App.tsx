import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router'
import { UnauthorizedError } from '@/api/client'
import AppLayout from '@/components/AppLayout'
import RequireLogin from '@/components/RequireLogin'
import AlertsPage from '@/pages/AlertsPage'
import CapturePage from '@/pages/CapturePage'
import DashboardPage from '@/pages/DashboardPage'
import EntitiesPage from '@/pages/EntitiesPage'
import LoginPage from '@/pages/LoginPage'
import JobsPage from '@/pages/JobsPage'
import MonitorPage from '@/pages/MonitorPage'
import AIProvidersPage from '@/pages/settings/AIProvidersPage'
import SettingsLayout from '@/pages/settings/SettingsLayout'
import SourcesPage from '@/pages/settings/SourcesPage'
import VideoDetailPage from '@/pages/VideoDetailPage'

function onError(error: Error, queryKey?: readonly unknown[]) {
  if (error instanceof UnauthorizedError && queryKey?.[0] !== 'me') {
    queryClient.invalidateQueries({ queryKey: ['me'] })
  }
}

const queryClient = new QueryClient({
  queryCache: new QueryCache({ onError: (error, query) => onError(error, query.queryKey) }),
  mutationCache: new MutationCache({ onError: (error) => onError(error) }),
})

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route element={<RequireLogin />}>
            <Route element={<AppLayout />}>
              <Route path="/" element={<Navigate to="/dashboard" replace />} />
              <Route path="/dashboard" element={<DashboardPage />} />
              <Route path="/alerts" element={<AlertsPage />} />
              <Route path="/jobs" element={<JobsPage />} />
              <Route path="/monitor" element={<MonitorPage />} />
              <Route path="/entities" element={<EntitiesPage />} />
              <Route path="/videos" element={<Navigate to="/monitor" replace />} />
              <Route path="/findings" element={<Navigate to="/alerts" replace />} />
              <Route path="/videos/:videoId" element={<VideoDetailPage />} />
              <Route path="/videos/:videoId/captures/:captureId" element={<CapturePage />} />
              <Route path="/settings" element={<SettingsLayout />}>
                <Route index element={<Navigate to="sources" replace />} />
                <Route path="sources" element={<SourcesPage />} />
                <Route path="jev" element={<Navigate to="/settings/ai" replace />} />
                <Route path="ai" element={<AIProvidersPage />} />
              </Route>
            </Route>
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
