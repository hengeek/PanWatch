import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Activity, BarChart3, Bell, ChevronRight, Flame, Layers, LineChart, RefreshCw, Search, Star, Wallet } from 'lucide-react'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@panwatch/base-ui/components/ui/dialog'
import Sparkline from '@/components/Sparkline'
import { desktopApi, type HotBoard, type HotStock, type Market, type MarketIndex, type Quote, type Stock, type StockRef, type StockSearchResult } from '../api'
import { compactAmount, keyFor, numberText, signedPercent, tone, type DesktopTr } from '../lib/format'

type MarketView = 'overview' | 'indices' | 'hot' | 'industries' | 'breadth' | 'limits' | 'dragon' | 'capital' | 'etf'
type MarketCode = 'CN' | 'HK' | 'US'

interface Props {
  stocks: Stock[]
  quotes: Record<string, Quote>
  markets: Record<string, Market>
  recentStocks: StockRef[]
  unreadCount: number
  refreshing: boolean
  refreshTick: number
  locale: string
  tr: DesktopTr
  onRefresh: () => void
  onOpenStock: (stock: StockRef) => void
  onOpenWatch: () => void
  onOpenMessages: () => void
}

const VIEWS: Array<{ id: MarketView; icon: typeof BarChart3; count?: 'indices' | 'hot' | 'industries'; pending?: boolean }> = [
  { id: 'overview', icon: BarChart3 },
  { id: 'indices', icon: LineChart, count: 'indices' },
  { id: 'hot', icon: Flame, count: 'hot' },
  { id: 'industries', icon: Layers, count: 'industries' },
  { id: 'breadth', icon: BarChart3, pending: true },
  { id: 'limits', icon: Activity, pending: true },
  { id: 'dragon', icon: Activity, pending: true },
  { id: 'capital', icon: Wallet, pending: true },
  { id: 'etf', icon: RefreshCw, pending: true },
]

const PENDING_VIEWS: Record<string, { title: string; description: string; available: string; requirement: string }> = {
  breadth: {
    title: 'marketCenter.pending.breadthTitle',
    description: 'marketCenter.pending.breadthDescription',
    available: 'marketCenter.pending.availableIndices',
    requirement: 'marketCenter.pending.requirementBreadth',
  },
  limits: {
    title: 'marketCenter.pending.limitsTitle',
    description: 'marketCenter.pending.limitsDescription',
    available: 'marketCenter.pending.availableIndices',
    requirement: 'marketCenter.pending.requirementLimits',
  },
  dragon: {
    title: 'marketCenter.pending.dragonTitle',
    description: 'marketCenter.pending.dragonDescription',
    available: 'marketCenter.pending.availableDragon',
    requirement: 'marketCenter.pending.requirementDragon',
  },
  capital: {
    title: 'marketCenter.pending.capitalTitle',
    description: 'marketCenter.pending.capitalDescription',
    available: 'marketCenter.pending.availableCapital',
    requirement: 'marketCenter.pending.requirementCapital',
  },
  etf: {
    title: 'marketCenter.pending.etfTitle',
    description: 'marketCenter.pending.etfDescription',
    available: 'marketCenter.pending.availableEtf',
    requirement: 'marketCenter.pending.requirementEtf',
  },
}

const viewLabelKey = (view: MarketView) => `marketCenter.views.${view}`
const sparkColor = (change: number | null) => change != null && change < 0 ? 'hsl(var(--market-down))' : 'hsl(var(--market-up))'

export default function MarketCenter({ stocks, quotes, markets, recentStocks, unreadCount, refreshing, refreshTick, locale, tr, onRefresh, onOpenStock, onOpenWatch, onOpenMessages }: Props) {
  const [view, setView] = useState<MarketView>('overview')
  const [market, setMarket] = useState<MarketCode>('CN')
  const [hotMode, setHotMode] = useState<'turnover' | 'gainers'>('turnover')
  const [indices, setIndices] = useState<MarketIndex[]>([])
  const [hotStocks, setHotStocks] = useState<HotStock[]>([])
  const [boards, setBoards] = useState<HotBoard[]>([])
  const [indicesBusy, setIndicesBusy] = useState(false)
  const [marketBusy, setMarketBusy] = useState(false)
  const [indicesError, setIndicesError] = useState('')
  const [marketError, setMarketError] = useState('')
  const [asOf, setAsOf] = useState('')
  const [query, setQuery] = useState('')
  const [searchResults, setSearchResults] = useState<StockSearchResult[]>([])
  const [searchBusy, setSearchBusy] = useState(false)
  const [searchOpen, setSearchOpen] = useState(false)
  const [activeBoard, setActiveBoard] = useState<HotBoard | null>(null)
  const [boardStocks, setBoardStocks] = useState<HotStock[]>([])
  const [boardBusy, setBoardBusy] = useState(false)
  const [boardError, setBoardError] = useState('')
  const boardController = useRef<AbortController | null>(null)

  const activeMarket = markets[market] ?? Object.values(markets).find(item => item.status === 'trading')
  const viewLabel = (target: MarketView) => tr(viewLabelKey(target))

  useEffect(() => {
    const controller = new AbortController()
    let alive = true
    setIndicesBusy(true)
    setIndicesError('')
    desktopApi.marketIndices(controller.signal)
      .then(items => { if (alive) setIndices(items) })
      .catch(error => { if (alive) setIndicesError(error instanceof Error ? error.message : tr('marketCenter.errors.indicesFailed')) })
      .finally(() => { if (alive) setIndicesBusy(false) })
    return () => { alive = false; controller.abort() }
  }, [refreshTick, tr])

  useEffect(() => {
    const controller = new AbortController()
    let alive = true
    setMarketBusy(true)
    setMarketError('')
    Promise.all([
      desktopApi.discoveryStocks({ market, mode: hotMode, limit: 30 }, controller.signal),
      desktopApi.discoveryBoards({ market, mode: 'gainers', limit: 12 }, controller.signal),
    ]).then(async ([nextHot, nextBoards]) => {
      if (!alive) return
      setBoards(nextBoards)
      const quoteRows = nextHot.length
        ? await desktopApi.quotes(nextHot.map(item => ({ symbol: item.symbol, market: item.market || market }))).catch(() => [])
        : []
      const rateByKey = new Map(quoteRows.map(item => [keyFor(item.market, item.symbol), item.turnover_rate]))
      setHotStocks(nextHot.map(item => ({ ...item, turnover_rate: rateByKey.get(keyFor(item.market || market, item.symbol)) ?? null })))
      setAsOf(new Date().toLocaleTimeString(locale, { hour: '2-digit', minute: '2-digit', second: '2-digit' }))
    }).catch(error => {
      if (!alive) return
      setMarketError(error instanceof Error ? error.message : tr('marketCenter.errors.marketFailed'))
      setHotStocks([])
      setBoards([])
    }).finally(() => { if (alive) setMarketBusy(false) })
    return () => { alive = false; controller.abort() }
  }, [market, hotMode, refreshTick, locale, tr])

  useEffect(() => {
    const trimmed = query.trim()
    if (!trimmed) { setSearchResults([]); setSearchBusy(false); return undefined }
    const controller = new AbortController()
    setSearchBusy(true)
    const timer = window.setTimeout(() => {
      desktopApi.searchStocks(trimmed, market, controller.signal)
        .then(items => { if (!controller.signal.aborted) { setSearchResults(items); setSearchOpen(true) } })
        .catch(() => { if (!controller.signal.aborted) setSearchResults([]) })
        .finally(() => { if (!controller.signal.aborted) setSearchBusy(false) })
    }, 250)
    return () => { window.clearTimeout(timer); controller.abort() }
  }, [query, market])

  useEffect(() => () => { boardController.current?.abort() }, [])

  const openBoard = useCallback(async (board: HotBoard) => {
    boardController.current?.abort()
    const controller = new AbortController()
    boardController.current = controller
    setActiveBoard(board)
    setBoardStocks([])
    setBoardError('')
    setBoardBusy(true)
    try {
      const rows = await desktopApi.boardStocks(board.code, { market, mode: 'gainers', limit: 30 }, controller.signal)
      if (!controller.signal.aborted) setBoardStocks(rows)
    } catch (error) {
      if (!controller.signal.aborted) setBoardError(error instanceof Error ? error.message : tr('marketCenter.industries.constituentsFailed'))
    } finally {
      if (!controller.signal.aborted) setBoardBusy(false)
    }
  }, [market, tr])

  const closeSearch = useCallback(() => { setSearchOpen(false); setQuery(''); setSearchResults([]) }, [])

  const chooseSearch = (item: StockSearchResult) => {
    closeSearch()
    onOpenStock({ symbol: item.symbol, market: item.market, name: item.name })
  }

  const refresh = () => onRefresh()

  const watchRows = stocks.slice(0, 3)
  const recentRows = recentStocks.slice(0, 3)
  const statusText = activeMarket ? `${tr(`markets.${activeMarket.code}`)} ${activeMarket.status_text}${activeMarket.local_time ? ` · ${activeMarket.local_time}` : ''}` : tr('market.closed')

  const navCount = (kind?: 'indices' | 'hot' | 'industries') => {
    if (kind === 'indices') return indices.length || undefined
    if (kind === 'hot') return hotStocks.length || undefined
    if (kind === 'industries') return boards.length || undefined
    return undefined
  }

  return <section className="market-shell">
    <div className="market-summary">
      <div className="market-select" role="group" aria-label={tr('marketCenter.marketSelect')}>
        {(['CN', 'HK', 'US'] as MarketCode[]).map(code => <button key={code} className={market === code ? 'market-select-active' : ''} onClick={() => setMarket(code)}>{tr(`markets.${code}`)}</button>)}
      </div>
      {indices.slice(0, 5).map(index => <button className="market-index-mini" key={index.symbol} onClick={() => setView('indices')} title={tr('marketCenter.actions.viewIndices')}>
        <span className="market-index-name">{index.name}</span>
        <span className="market-index-value">{numberText(index.current_price, locale)}</span>
        <span className={`market-index-change ${tone(index.change_pct)}`}>{signedPercent(index.change_pct, locale)}</span>
        <span className="market-index-spark">{index.spark?.length > 1 && <Sparkline data={index.spark} width={52} height={18} stroke={sparkColor(index.change_pct)} />}</span>
      </button>)}
      {!indices.length && <div className="market-summary-skeleton">{indicesBusy ? tr('actions.loading') : tr('marketCenter.status.pending')}</div>}
      <div className="market-summary-metric"><label>{tr('marketCenter.overview.breadth')}</label><b>{tr('marketCenter.status.pending')}</b><small>{tr('marketCenter.summary.breadthHint')}</small></div>
      <div className="market-summary-metric"><label>{tr('marketCenter.overview.limit')}</label><b>{tr('marketCenter.status.pending')}</b><small>{tr('marketCenter.summary.limitHint')}</small></div>
      <div className="market-status"><span className={activeMarket?.status === 'trading' ? 'status-dot live' : 'status-dot'}/>{statusText}</div>
    </div>

    <div className="market-grid">
      <aside className="market-sidebar">
        <div className="side-heading">{tr('marketCenter.title')}</div>
        {VIEWS.map(item => {
          const Icon = item.icon
          const count = navCount(item.count)
          return <button key={item.id} className={`market-nav-button ${view === item.id ? 'market-nav-active' : ''}`} onClick={() => setView(item.id)}>
            <Icon size={15}/>
            <span>{viewLabel(item.id)}</span>
            {count != null ? <small>{count}</small> : item.pending ? <i className="market-nav-pending" title={tr('marketCenter.status.pending')}/> : item.id === 'overview' ? <small>{tr('marketCenter.status.live')}</small> : null}
          </button>
        })}
        <div className="side-rule"/>
        <div className="side-heading">{tr('marketCenter.my.title')}</div>
        <button className="market-nav-button" onClick={onOpenWatch}><Star size={15}/><span>{tr('marketCenter.my.watch')}</span><small>{stocks.length}</small></button>
        <button className="market-nav-button" onClick={() => recentRows[0] && onOpenStock(recentRows[0])} disabled={!recentRows.length}><ClockIcon/><span>{tr('marketCenter.my.recent')}</span><small>{recentStocks.length}</small></button>
        <button className="market-nav-button" onClick={onOpenMessages}><Bell size={15}/><span>{tr('marketCenter.my.alerts')}</span><small>{unreadCount}</small></button>
      </aside>

      <div className="market-main">
        <div className="market-toolbar">
          <div className="market-title"><span className="eyebrow">MARKET / {view.toUpperCase()}</span><h1>{viewLabel(view)}<small>{view === 'overview' ? tr('marketCenter.status.live') : tr(`marketCenter.status.${VIEWS.find(item => item.id === view)?.pending ? 'pending' : 'available'}`)}</small></h1></div>
          <div className="market-toolbar-actions">
            <label className="market-search"><Search size={14}/><input value={query} onChange={event => setQuery(event.target.value)} onFocus={() => query.trim() && setSearchOpen(true)} onKeyDown={event => { if (event.key === 'Escape') closeSearch() }} placeholder={tr('marketCenter.actions.searchPlaceholder')} aria-label={tr('marketCenter.actions.search')}/>{searchBusy && <span className="mini-spinner"/>}</label>
            <button className="outline-button" onClick={refresh} disabled={refreshing || marketBusy || indicesBusy}><RefreshCw size={14} className={refreshing || marketBusy ? 'spin' : ''}/>{tr('marketCenter.actions.refresh')}</button>
          </div>
          {searchOpen && <div className="market-search-results">
            {searchResults.map(item => <button key={`${item.market}:${item.symbol}`} onClick={() => chooseSearch(item)}><span><b>{item.name}</b><small>{item.market}:{item.symbol}</small></span><ChevronRight size={14}/></button>)}
            {!searchBusy && !searchResults.length && <p>{tr('marketCenter.actions.searchEmpty')}</p>}
          </div>}
        </div>

        {marketError && <div className="market-alert" role="status"><span>{marketError}</span><button onClick={refresh}>{tr('stockDetail.retry')}</button></div>}
        {indicesError && <div className="market-alert" role="status"><span>{indicesError}</span><button onClick={refresh}>{tr('stockDetail.retry')}</button></div>}

        {view === 'overview' && <OverviewView indices={indices} hotStocks={hotStocks} boards={boards} watchRows={watchRows} recentRows={recentRows} quotes={quotes} unreadCount={unreadCount} locale={locale} tr={tr} asOf={asOf} indicesBusy={indicesBusy} marketBusy={marketBusy} onView={setView} onOpenStock={onOpenStock} onOpenBoard={openBoard} onOpenWatch={onOpenWatch} onOpenMessages={onOpenMessages}/>}
        {view === 'indices' && <IndicesView indices={indices} locale={locale} tr={tr} asOf={asOf} busy={indicesBusy}/>}
        {view === 'hot' && <HotView stocks={hotStocks} mode={hotMode} market={market} locale={locale} tr={tr} busy={marketBusy} onMode={setHotMode} onOpenStock={onOpenStock}/>}
        {view === 'industries' && <IndustriesView boards={boards} market={market} locale={locale} tr={tr} busy={marketBusy} onOpenBoard={openBoard}/>}
        {PENDING_VIEWS[view] && <PendingView view={view} tr={tr} asOf={asOf}/>}
      </div>
    </div>

    <Dialog open={!!activeBoard} onOpenChange={open => { if (!open) { boardController.current?.abort(); setActiveBoard(null) } }}>
      <DialogContent className="desktop-modal-content market-board-dialog">
        <DialogHeader><span className="eyebrow">MARKET / BOARD</span><DialogTitle>{activeBoard ? tr('marketCenter.industries.constituentsTitle', { name: activeBoard.name }) : ''}</DialogTitle></DialogHeader>
        {boardBusy ? <div className="market-dialog-empty">{tr('actions.loading')}</div> : boardError ? <div className="market-dialog-empty">{boardError}</div> : boardStocks.length ? <div className="market-dialog-table">
          <div className="market-dialog-head"><span>{tr('marketCenter.hot.stock')}</span><span>{tr('marketCenter.hot.price')}</span><span>{tr('marketCenter.hot.change')}</span></div>
          {boardStocks.map(item => <button key={`${item.market}:${item.symbol}`} onClick={() => { setActiveBoard(null); onOpenStock({ symbol: item.symbol, market: item.market || market, name: item.name }) }}>
            <span><b>{item.name}</b><small>{item.market || market}:{item.symbol}</small></span>
            <span>{numberText(item.price, locale)}</span>
            <span className={tone(item.change_pct)}>{signedPercent(item.change_pct, locale)}</span>
          </button>)}
        </div> : <div className="market-dialog-empty">{tr('marketCenter.industries.constituentsEmpty')}</div>}
      </DialogContent>
    </Dialog>
  </section>
}

function ClockIcon() {
  return <span className="market-clock" aria-hidden="true">◷</span>
}

function DataChip({ kind, children }: { kind: 'available' | 'partial' | 'pending'; children?: ReactNode }) {
  const { t } = useTranslation('desktop')
  const label = (t as unknown as (key: string) => string)(`marketCenter.status.${kind}`)
  return <span className={`data-chip ${kind}`}><i/>{children ?? label}</span>
}

function CardHead({ title, chip, action, onAction }: { title: string; chip: 'available' | 'partial' | 'pending'; action?: string; onAction?: () => void }) {
  return <div className="market-card-head"><div><b>{title}</b><DataChip kind={chip}/></div>{action && <button onClick={onAction}>{action}<ChevronRight size={12}/></button>}</div>
}

function OverviewView({ indices, hotStocks, boards, watchRows, recentRows, quotes, unreadCount, locale, tr, asOf, indicesBusy, marketBusy, onView, onOpenStock, onOpenBoard, onOpenWatch, onOpenMessages }: {
  indices: MarketIndex[]; hotStocks: HotStock[]; boards: HotBoard[]; watchRows: Stock[]; recentRows: StockRef[]; quotes: Record<string, Quote>; unreadCount: number; locale: string; tr: DesktopTr; asOf: string; indicesBusy: boolean; marketBusy: boolean; onView: (view: MarketView) => void; onOpenStock: (stock: StockRef) => void; onOpenBoard: (board: HotBoard) => void; onOpenWatch: () => void; onOpenMessages: () => void
}) {
  return <>
    <div className="market-stats">
      <StatCard label={tr('marketCenter.overview.turnover')} value={tr('marketCenter.status.pending')} hint={tr('marketCenter.overview.turnoverHint')} />
      <StatCard label={tr('marketCenter.overview.sentiment')} value={tr('marketCenter.status.pending')} hint={tr('marketCenter.overview.sentimentHint')} />
      <StatCard label={tr('marketCenter.overview.advanceDecline')} value={tr('marketCenter.status.pending')} hint={tr('marketCenter.summary.breadthHint')} />
      <StatCard label={tr('marketCenter.overview.limitCount')} value={tr('marketCenter.status.pending')} hint={tr('marketCenter.summary.limitHint')} />
    </div>

    <section className="market-card">
      <CardHead title={tr('marketCenter.overview.indexQuotes')} chip="available" action={tr('marketCenter.actions.viewAll')} onAction={() => onView('indices')}/>
      {indicesBusy && !indices.length ? <div className="market-loading">{tr('actions.loading')}</div> : <div className="market-index-grid">{indices.slice(0, 6).map(index => <button className="market-index-card" key={index.symbol} onClick={() => onView('indices')}>
        <span className="market-index-name">{index.name}<small>{index.symbol}</small></span>
        <span className="market-index-main">{numberText(index.current_price, locale)}<em className={tone(index.change_pct)}>{signedPercent(index.change_pct, locale)}</em></span>
        <span className="market-index-spark">{index.spark?.length > 1 ? <Sparkline data={index.spark} width={130} height={30} stroke={sparkColor(index.change_pct)} fill={sparkColor(index.change_pct)}/> : <small>{tr('stockDetail.trendUnavailable')}</small>}</span>
      </button>)}</div>}
    </section>

    <div className="market-two-col">
      <section className="market-card market-pending-card"><CardHead title={tr('marketCenter.overview.breadth')} chip="pending"/><PendingBody title={tr('marketCenter.pending.breadthTitle')} description={tr('marketCenter.pending.breadthDescription')} tr={tr}/></section>
      <section className="market-card market-pending-card"><CardHead title={tr('marketCenter.overview.limit')} chip="pending"/><PendingBody title={tr('marketCenter.pending.limitsTitle')} description={tr('marketCenter.pending.limitsDescription')} tr={tr}/></section>
    </div>

    <div className="market-two-col">
      <section className="market-card"><CardHead title={tr('marketCenter.overview.hot')} chip="available" action={tr('marketCenter.actions.viewAll')} onAction={() => onView('hot')}/>{marketBusy && !hotStocks.length ? <div className="market-loading">{tr('actions.loading')}</div> : hotStocks.length ? <div className="market-mini-list">{hotStocks.slice(0, 6).map((item, index) => <button key={`${item.market}:${item.symbol}`} onClick={() => onOpenStock({ symbol: item.symbol, market: item.market, name: item.name })}>
        <span className="market-rank">{index + 1}</span><span className="market-mini-stock"><b>{item.name}</b><small>{item.market}:{item.symbol}</small></span><span>{numberText(item.price, locale)}</span><span className={tone(item.change_pct)}>{signedPercent(item.change_pct, locale)}</span>
      </button>)}</div> : <div className="market-loading">{tr('marketCenter.overview.noHot')}</div>}<p className="market-note">{tr('marketCenter.hot.note')}</p></section>
      <section className="market-card"><CardHead title={tr('marketCenter.overview.industries')} chip="available" action={tr('marketCenter.actions.viewAll')} onAction={() => onView('industries')}/>{marketBusy && !boards.length ? <div className="market-loading">{tr('actions.loading')}</div> : boards.length ? <div className="market-mini-list">{boards.slice(0, 6).map((board, index) => <button key={board.code} onClick={() => onOpenBoard(board)}>
        <span className="market-rank">{index + 1}</span><span className="market-mini-stock"><b>{board.name}</b><small>{board.code}</small></span><span className="market-muted">{compactAmount(board.turnover, locale)}</span><span className={tone(board.change_pct)}>{signedPercent(board.change_pct, locale)}</span>
      </button>)}</div> : <div className="market-loading">{tr('marketCenter.overview.noBoards')}</div>}</section>
    </div>

    <div className="market-three-col">
      <MiniPending title={tr('marketCenter.overview.dragon')} tr={tr} onOpen={() => onView('dragon')}/>
      <MiniPending title={tr('marketCenter.overview.capital')} tr={tr} onOpen={() => onView('capital')}/>
      <MiniPending title={tr('marketCenter.overview.etf')} tr={tr} onOpen={() => onView('etf')}/>
    </div>

    <section className="market-card">
      <CardHead title={tr('marketCenter.my.title')} chip="available"/>
      <div className="market-my-grid">
        <div className="market-my-block"><div className="market-my-head"><b>{tr('marketCenter.my.watch')}</b><button onClick={onOpenWatch}>{tr('marketCenter.my.editWatch')}<ChevronRight size={12}/></button></div>{watchRows.length ? watchRows.map(stock => {
          const quote = quotes[keyFor(stock.market, stock.symbol)]
          return <button className="market-my-row" key={stock.id} onClick={() => onOpenStock({ symbol: stock.symbol, market: stock.market, name: stock.name })}><span>{stock.name}<small>{stock.market}:{stock.symbol}</small></span><span>{numberText(quote?.current_price, locale)}</span><span className={tone(quote?.change_pct)}>{signedPercent(quote?.change_pct, locale)}</span></button>
        }) : <p className="market-note">{tr('marketCenter.my.emptyWatch')}</p>}</div>
        <div className="market-my-block"><div className="market-my-head"><b>{tr('marketCenter.my.recent')}</b><small>{recentRows.length ? tr('marketCenter.my.recentCount', { count: recentRows.length }) : ''}</small></div>{recentRows.length ? recentRows.map(stock => <button className="market-my-row" key={`${stock.market}:${stock.symbol}`} onClick={() => onOpenStock(stock)}><span>{stock.name}<small>{stock.market}:{stock.symbol}</small></span><ChevronRight size={12}/></button>) : <p className="market-note">{tr('marketCenter.my.emptyRecent')}</p>}</div>
        <div className="market-my-block"><div className="market-my-head"><b>{tr('marketCenter.my.alerts')}</b><button onClick={onOpenMessages}>{tr('marketCenter.my.openAlerts')}<ChevronRight size={12}/></button></div><p className="market-my-alert"><b>{unreadCount}</b><span>{tr('marketCenter.my.unread')}</span></p><p className="market-note">{tr('marketCenter.my.alertsHint')}</p></div>
      </div>
    </section>
    <p className="market-footnote">{tr('marketCenter.footer', { time: asOf || '—' })}</p>
  </>
}

function StatCard({ label, value, hint }: { label: string; value: string; hint: string }) {
  return <div className="market-stat"><span>{label}</span><b>{value}</b><small>{hint}</small></div>
}

function PendingBody({ title, description, tr }: { title: string; description: string; tr: DesktopTr }) {
  return <div className="market-pending-body"><span className="market-pending-mark">∅</span><b>{title}</b><p>{description}</p><small>{tr('marketCenter.pending.noFake')}</small></div>
}

function MiniPending({ title, tr, onOpen }: { title: string; tr: DesktopTr; onOpen: () => void }) {
  return <button className="market-card market-mini-pending" onClick={onOpen}><div><b>{title}</b><DataChip kind="pending">{tr('marketCenter.status.pending')}</DataChip></div><p>{tr('marketCenter.pending.compactHint')}</p><span>{tr('marketCenter.actions.viewRequirements')}<ChevronRight size={12}/></span></button>
}

function IndicesView({ indices, locale, tr, asOf, busy }: { indices: MarketIndex[]; locale: string; tr: DesktopTr; asOf: string; busy: boolean }) {
  return <section className="market-card">
    <CardHead title={tr('marketCenter.views.indices')} chip="available"/>
    {busy && !indices.length ? <div className="market-loading">{tr('actions.loading')}</div> : <div className="market-index-grid market-index-grid-large">{indices.map(index => <div className="market-index-card market-index-card-static" key={index.symbol}>
      <span className="market-index-name">{index.name}<small>{index.market} · {index.symbol}</small></span>
      <span className="market-index-main">{numberText(index.current_price, locale)}<em className={tone(index.change_pct)}>{signedPercent(index.change_pct, locale)}</em></span>
      <span className="market-index-spark">{index.spark?.length > 1 ? <Sparkline data={index.spark} width={220} height={38} stroke={sparkColor(index.change_pct)} fill={sparkColor(index.change_pct)}/> : <small>{tr('stockDetail.trendUnavailable')}</small>}</span>
      <span className="market-index-foot">{tr('marketCenter.overview.changeAmount')} <b className={tone(index.change_amount)}>{numberText(index.change_amount, locale)}</b></span>
    </div>)}</div>}
    <p className="market-note">{tr('marketCenter.overview.indicesNote', { time: asOf || '—' })}</p>
  </section>
}

function HotView({ stocks, mode, market, locale, tr, busy, onMode, onOpenStock }: { stocks: HotStock[]; mode: 'turnover' | 'gainers'; market: MarketCode; locale: string; tr: DesktopTr; busy: boolean; onMode: (mode: 'turnover' | 'gainers') => void; onOpenStock: (stock: StockRef) => void }) {
  return <section className="market-card market-table-card">
    <div className="market-card-head"><div><b>{tr('marketCenter.views.hot')}</b><DataChip kind="available">{tr('marketCenter.status.available')}</DataChip></div><div className="market-segment"><button className={mode === 'turnover' ? 'segment-selected' : ''} onClick={() => onMode('turnover')}>{tr('marketCenter.hot.turnoverMode')}</button><button className={mode === 'gainers' ? 'segment-selected' : ''} onClick={() => onMode('gainers')}>{tr('marketCenter.hot.gainersMode')}</button></div></div>
    <p className="market-note">{tr('marketCenter.hot.note')}</p>
    {busy && !stocks.length ? <div className="market-loading">{tr('actions.loading')}</div> : <div className="market-table-scroll"><table className="market-table"><thead><tr><th>{tr('marketCenter.hot.rank')}</th><th>{tr('marketCenter.hot.stock')}</th><th>{tr('marketCenter.hot.price')}</th><th>{tr('marketCenter.hot.change')}</th><th>{tr('marketCenter.hot.turnover')}</th><th>{tr('marketCenter.hot.turnoverRate')}</th></tr></thead><tbody>
      {stocks.map((item, index) => <tr key={`${item.market}:${item.symbol}`} onClick={() => onOpenStock({ symbol: item.symbol, market: item.market || market, name: item.name })}>
        <td className="market-rank-cell">{index + 1}</td><td><b>{item.name}</b><small>{item.market || market}:{item.symbol}</small></td><td>{numberText(item.price, locale)}</td><td className={tone(item.change_pct)}>{signedPercent(item.change_pct, locale)}</td><td>{compactAmount(item.turnover, locale)}</td><td>{item.turnover_rate == null ? '—' : `${numberText(item.turnover_rate, locale)}%`}</td>
      </tr>)}
    </tbody></table>{!stocks.length && <div className="market-loading">{tr('marketCenter.overview.noHot')}</div>}</div>}
    <p className="market-note">{tr('marketCenter.hot.availability')}</p>
  </section>
}

function IndustriesView({ boards, market, locale, tr, busy, onOpenBoard }: { boards: HotBoard[]; market: MarketCode; locale: string; tr: DesktopTr; busy: boolean; onOpenBoard: (board: HotBoard) => void }) {
  return <section className="market-card market-table-card">
    <CardHead title={tr('marketCenter.views.industries')} chip="available"/>
    <p className="market-note">{tr(market === 'CN' ? 'marketCenter.industries.note' : 'marketCenter.industries.syntheticNote')}</p>
    {busy && !boards.length ? <div className="market-loading">{tr('actions.loading')}</div> : <div className="market-table-scroll"><table className="market-table"><thead><tr><th>{tr('marketCenter.hot.rank')}</th><th>{tr('marketCenter.industries.name')}</th><th>{tr('marketCenter.industries.change')}</th><th>{tr('marketCenter.industries.turnover')}</th></tr></thead><tbody>
      {boards.map((board, index) => <tr key={board.code} onClick={() => onOpenBoard(board)}><td className="market-rank-cell">{index + 1}</td><td><b>{board.name}</b><small>{board.code}</small></td><td className={tone(board.change_pct)}>{signedPercent(board.change_pct, locale)}</td><td>{compactAmount(board.turnover, locale)}</td></tr>)}
    </tbody></table>{!boards.length && <div className="market-loading">{tr('marketCenter.overview.noBoards')}</div>}</div>}
  </section>
}

function PendingView({ view, tr, asOf }: { view: string; tr: DesktopTr; asOf: string }) {
  const config = PENDING_VIEWS[view]
  return <section className="market-card market-pending-view">
    <div className="market-pending-hero"><span className="market-pending-mark">∅</span><div><span className="eyebrow">DATA / PENDING</span><h1>{tr(config.title)}</h1><p>{tr(config.description)}</p></div></div>
    <div className="market-requirement-grid">
      <div><b>{tr('marketCenter.pending.requirement')}</b><p>{tr(config.requirement)}</p></div>
      <div><b>{tr('marketCenter.pending.available')}</b><p>{tr(config.available)}</p></div>
      <div><b>{tr('marketCenter.pending.status')}</b><p>{tr('marketCenter.pending.noFake')}</p></div>
    </div>
    <p className="market-footnote">{tr('marketCenter.footer', { time: asOf || '—' })}</p>
  </section>
}
