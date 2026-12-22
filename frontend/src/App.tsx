import { useEffect } from 'react'
import { I18nextProvider, useTranslation } from 'react-i18next'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import i18n from './i18n'
import { AuthProvider, useAuth } from './hooks/useAuth'
import { ToastProvider } from './hooks/useToast'
import AppLayout, { ROUTE_TITLE_KEYS } from './layout/AppLayout'
import LoginPage from './views/LoginPage'
import OverviewView from './views/OverviewView'
import TasksView from './views/TasksView'
import DispatchView from './views/DispatchView'
import GanttView from './views/GanttView'
import LaunchView from './views/LaunchView'
import DeliverablesView from './views/DeliverablesView'
import GatesView from './views/GatesView'
import MeetingsView from './views/MeetingsView'
import OrganizationView from './views/OrganizationView'
import DashboardView from './views/DashboardView'
import AssistantView from './views/AssistantView'
import AlertsView from './views/AlertsView'

/** 页面标题跟随语言与当前路由；`index.html` 里写的是中文，切到英文时覆盖掉。 */
function useDocumentTitle() {
  const { t, i18n: instance } = useTranslation()
  const { user } = useAuth()
  const loc = useLocation()
  useEffect(() => {
    const tr = t as unknown as (k: string, p?: Record<string, string | number>) => string
    const pageKey = user ? ROUTE_TITLE_KEYS[loc.pathname] ?? 'app.fallbackTitle' : 'app.titleLogin'
    document.title = tr('app.title', { page: tr(pageKey) })
  }, [t, instance.language, loc.pathname, user])
}

function Booting() {
  const { t } = useTranslation()
  return (
    <div className="fx-login">
      <div style={{ color: '#fff', fontSize: 14 }}>
        <span className="fx-spinner" />
        {t('app.booting')}
      </div>
    </div>
  )
}

function Shell() {
  const { user, booting } = useAuth()
  useDocumentTitle()
  if (booting) return <Booting />
  if (!user) return <LoginPage />
  return (
    <AppLayout>
      <Routes>
        <Route path="/" element={<Navigate to="/overview" replace />} />
        <Route path="/overview" element={<OverviewView />} />
        <Route path="/tasks" element={<TasksView />} />
        <Route path="/dispatch" element={<DispatchView />} />
        <Route path="/gantt" element={<GanttView />} />
        <Route path="/launch" element={<LaunchView />} />
        <Route path="/deliverables" element={<DeliverablesView />} />
        <Route path="/gates" element={<GatesView />} />
        <Route path="/meetings" element={<MeetingsView />} />
        <Route path="/organization" element={<OrganizationView />} />
        <Route path="/dashboard" element={<DashboardView />} />
        <Route path="/alerts" element={<AlertsView />} />
        <Route path="/assistant" element={<AssistantView />} />
        <Route path="*" element={<Navigate to="/overview" replace />} />
      </Routes>
    </AppLayout>
  )
}

export default function App() {
  return (
    <I18nextProvider i18n={i18n}>
      <ToastProvider>
        <AuthProvider>
          <Shell />
        </AuthProvider>
      </ToastProvider>
    </I18nextProvider>
  )
}
