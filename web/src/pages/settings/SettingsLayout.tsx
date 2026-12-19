import { NavLink, Outlet } from 'react-router'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { cn } from '@/lib/utils'

const tabs = [
  { to: '/settings/sources', label: 'Data Sources' },
  { to: '/settings/ai', label: 'AI Providers' },
]

export default function SettingsLayout() {
  return (
    <div className="grid min-w-0 items-start gap-3 lg:grid-cols-[minmax(13rem,1fr)_minmax(0,2.5fr)]">
      <h1 className="sr-only">Settings</h1>
      <Card>
        <CardHeader><CardTitle>Categories</CardTitle><CardDescription>Workspace settings</CardDescription></CardHeader>
        <CardContent>
          <nav className="flex flex-wrap gap-1 rounded-md border p-1 lg:flex-col" aria-label="Settings sections">
            {tabs.map(tab => <NavLink key={tab.to} to={tab.to} className={({ isActive }) => cn(
              'rounded-md px-3 py-2 text-sm focus-visible:ring-2 focus-visible:ring-ring',
              isActive ? 'bg-accent font-medium text-accent-foreground' : 'text-muted-foreground hover:bg-muted hover:text-foreground',
            )}>{tab.label}</NavLink>)}
          </nav>
        </CardContent>
      </Card>
      <div className="min-w-0"><Outlet /></div>
    </div>
  )
}
