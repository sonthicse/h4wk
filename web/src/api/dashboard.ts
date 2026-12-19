import { api, type Schemas } from '@/api/client'

export type DashboardStats = Schemas['Dashboard']
export type DayActivity = Schemas['DayActivity']

export function getAlertDashboard(): Promise<Schemas['AlertDashboard']> {
  return api('/api/dashboard/alerts')
}

export function getDashboard(): Promise<DashboardStats> {
  return api('/api/dashboard')
}
