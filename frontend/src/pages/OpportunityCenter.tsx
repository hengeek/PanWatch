import { lazy, Suspense, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@panwatch/base-ui/components/ui/tabs'
import { RouteLoadingFallback } from '@/components/RouteBoundary'
import { useTranslation } from 'react-i18next'

const MarketOpportunitiesPage = lazy(() => import('./Opportunities'))
const LeftSideTradingPage = lazy(() => import('./LeftSideStrategy'))

type OpportunityCenterView = 'market' | 'left-side'
const LEFT_SIDE_VIEW: OpportunityCenterView = 'left-side'

function isView(value: string): value is OpportunityCenterView {
  return value === 'market' || value === 'left-side'
}

export default function OpportunityCenterPage() {
  const { t } = useTranslation('navigation')
  const [searchParams, setSearchParams] = useSearchParams()
  const requestedView = searchParams.get('view') || ''
  const view: OpportunityCenterView = requestedView === 'left-side' ? 'left-side' : 'market'
  const [visitedViews, setVisitedViews] = useState<Set<OpportunityCenterView>>(() => new Set([view]))

  useEffect(() => {
    setVisitedViews(current => {
      if (current.has(view)) return current
      const next = new Set(current)
      next.add(view)
      return next
    })
  }, [view])

  const selectView = (value: string) => {
    if (!isView(value)) return
    setVisitedViews(current => current.has(value) ? current : new Set(current).add(value))
    const next = new URLSearchParams(searchParams)
    next.set('view', value)
    setSearchParams(next)
  }

  return (
    <Tabs value={view} onValueChange={selectView} className="w-full">
      <div className="mx-auto w-full max-w-[1560px]">
        <TabsList aria-label={t('items.opportunityViews')} className="grid w-full grid-cols-2 rounded-xl border border-border/60 bg-card p-1 sm:w-fit sm:min-w-[320px]">
          <TabsTrigger value="market" className="h-10 rounded-lg px-4 text-sm font-semibold">
            {t('items.marketOpportunities')}
          </TabsTrigger>
          <TabsTrigger value="left-side" className="h-10 rounded-lg px-4 text-sm font-semibold">
            {t('items.leftSideTrading')}
          </TabsTrigger>
        </TabsList>
      </div>

      <TabsContent forceMount value="market" hidden={view !== 'market'} className="mx-auto mt-4 w-full max-w-[1560px]">
        {visitedViews.has('market') && (
          <Suspense fallback={<RouteLoadingFallback />}>
            <MarketOpportunitiesPage active={view === 'market'} />
          </Suspense>
        )}
      </TabsContent>

      <TabsContent forceMount value="left-side" hidden={view !== 'left-side'} className="mx-auto mt-4 w-full max-w-[1560px]">
        {visitedViews.has(LEFT_SIDE_VIEW) && (
          <Suspense fallback={<RouteLoadingFallback />}>
            <LeftSideTradingPage active={view === 'left-side'} />
          </Suspense>
        )}
      </TabsContent>
    </Tabs>
  )
}
