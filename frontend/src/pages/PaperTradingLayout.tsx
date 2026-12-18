import { NavLink, Outlet } from 'react-router-dom'
import { Activity } from 'lucide-react'
import { useTranslation } from 'react-i18next'

export default function PaperTradingLayoutPage() {
  const { t } = useTranslation('leftSide')
  const tr = t as unknown as (key: string) => string

  return (
    <div className="space-y-5">
      <header className="space-y-4">
        <div className="flex items-center gap-2">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br from-primary to-primary/70">
            <Activity className="h-4 w-4 text-white" />
          </div>
          <h1 className="text-lg font-bold">{tr('paperSimulation.title')}</h1>
        </div>
        <nav aria-label={tr('paperSimulation.tabs.label')} className="flex gap-2 overflow-x-auto scrollbar-none">
          <NavLink
            to="/paper-trading/market"
            className={({ isActive }) => `shrink-0 rounded-xl border px-3 py-2 text-sm font-medium transition-colors ${isActive ? 'border-primary/30 bg-primary/10 text-foreground' : 'border-border/60 text-muted-foreground hover:bg-accent hover:text-foreground'}`}
          >
            {tr('paperSimulation.tabs.market')}
          </NavLink>
          <NavLink
            to="/paper-trading/left-side"
            className={({ isActive }) => `shrink-0 rounded-xl border px-3 py-2 text-sm font-medium transition-colors ${isActive ? 'border-primary/30 bg-primary/10 text-foreground' : 'border-border/60 text-muted-foreground hover:bg-accent hover:text-foreground'}`}
          >
            {tr('paperSimulation.tabs.leftSide')}
          </NavLink>
        </nav>
      </header>
      <Outlet />
    </div>
  )
}
