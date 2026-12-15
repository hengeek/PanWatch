import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { ArrowLeft, Bell, ChevronRight, ExternalLink, RefreshCw, Star } from 'lucide-react'
import { useToast } from '@panwatch/base-ui/components/ui/toast'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@panwatch/base-ui/components/ui/dialog'
import StockPriceAlertPanel from '@panwatch/biz-ui/components/stock-price-alert-panel'
import { desktopApi, type Insight, type KlineResponse, type Market, type Portfolio, type Quote, type Stock, type StockRef } from '../api'
import { compactAmount, formatYi, keyFor, normalizeTurnover, numberText, signedPercent, tone, volumeText, type DesktopTr } from '../lib/format'
import { highLow, toBars, yearToDateReturn, type Bar } from '../lib/indicators'
import KLineChart from '../components/KLineChart'

type Interval = '1d' | '1w' | '1m'
type DetailTab = 'overview' | 'board' | 'capital' | 'dragon' | 'heat' | 'limit'

interface Props {
  stock: StockRef
  stocks: Stock[]
  quotes: Record<string, Quote>
  markets: Record<string, Market>
  portfolio: Portfolio | null
  locale: string
  tr: DesktopTr
  privacy: boolean
  onBack: () => void
  onOpenStock: (stock: StockRef) => void
  onOpenWatch: () => void
  onOpenWeb: (route: '/assistant' | '/portfolio') => void
  onWatchlistChanged: () => void
}

const INTERVALS: Array<{ id: Interval; key: string; days: number }> = [
  { id: '1d', key: 'day', days: 250 },
  { id: '1w', key: 'week', days: 250 },
  { id: '1m', key: 'month', days: 750 },
]

const TABS: Array<{ id: DetailTab; key: string }> = [
  { id: 'overview', key: 'overview' },
  { id: 'board', key: 'board' },
  { id: 'capital', key: 'capital' },
  { id: 'dragon', key: 'dragon' },
  { id: 'heat', key: 'heat' },
  { id: 'limit', key: 'limit' },
]

export default function StockDetail({ stock, stocks, quotes, markets, portfolio, locale, tr, privacy, onBack, onOpenStock, onOpenWatch, onOpenWeb, onWatchlistChanged }: Props) {
  const { toast } = useToast()
  const [quote, setQuote] = useState<Quote | undefined>(quotes[keyFor(stock.market, stock.symbol)])
  const [interval, setInterval] = useState<Interval>('1d')
  const [klines, setKlines] = useState<KlineResponse | null>(null)
  const [dailyBars, setDailyBars] = useState<Bar[]>([])
  const [insight, setInsight] = useState<Insight | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [tab, setTab] = useState<DetailTab>('overview')
  const [alertOpen, setAlertOpen] = useState(false)
  const [addBusy, setAddBusy] = useState(false)
  const [refreshTick, setRefreshTick] = useState(0)

  const watchedStock = stocks.find(item => item.symbol === stock.symbol && item.market === stock.market)
  const isWatched = !!watchedStock
  const bars = useMemo(() => toBars(klines?.klines), [klines])
  const range = useMemo(() => highLow(dailyBars), [dailyBars])
  const ytd = useMemo(() => yearToDateReturn(dailyBars), [dailyBars])
  const positionRows = useMemo(() => (portfolio?.accounts ?? []).flatMap(account => (account.positions ?? [])
    .filter(position => position.symbol === stock.symbol && position.market === stock.market)
    .map(position => ({ ...position, accountName: account.name }))), [portfolio, stock.market, stock.symbol])
  const positionsPnl = positionRows.reduce((sum, position) => sum + (position.pnl ?? 0), 0)
  const positionsDaily = positionRows.reduce((sum, position) => sum + (position.daily_pnl ?? 0), 0)
  const marketInfo = markets[stock.market]
  const watchedRows = stocks.slice(0, 12)

  useEffect(() => {
    setQuote(quotes[keyFor(stock.market, stock.symbol)])
  }, [quotes, stock.market, stock.symbol])

  useEffect(() => {
    setTab('overview')
    setKlines(null)
    setDailyBars([])
    setInsight(null)
    setError('')
  }, [stock.market, stock.symbol])

  useEffect(() => {
    let alive = true
    desktopApi.quotes([{ symbol: stock.symbol, market: stock.market }])
      .then(rows => { if (alive && rows[0]) setQuote(rows[0]) })
      .catch(() => undefined)
    return () => { alive = false }
  }, [stock.market, stock.symbol, refreshTick])

  useEffect(() => {
    const controller = new AbortController()
    let alive = true
    const current = INTERVALS.find(item => item.id === interval) ?? INTERVALS[0]
    setBusy(true)
    setError('')
    desktopApi.klines(stock.symbol, stock.market, current.days, interval, controller.signal)
      .then(value => { if (alive) { setKlines(value); if (interval === '1d') setDailyBars(toBars(value.klines)) } })
      .catch(err => { if (alive) { setKlines(null); setError(err instanceof Error ? err.message : tr('stockDetail.loadFailed')) } })
      .finally(() => { if (alive) setBusy(false) })
    return () => { alive = false; controller.abort() }
  }, [stock.market, stock.symbol, interval, refreshTick, tr])

  useEffect(() => {
    if (interval === '1d') return undefined
    const controller = new AbortController()
    let alive = true
    desktopApi.klines(stock.symbol, stock.market, 250, '1d', controller.signal)
      .then(value => { if (alive) setDailyBars(toBars(value.klines)) })
      .catch(() => undefined)
    return () => { alive = false; controller.abort() }
  }, [stock.market, stock.symbol, interval, refreshTick])

  useEffect(() => {
    const controller = new AbortController()
    let alive = true
    desktopApi.stockInsight(stock.symbol, stock.market, controller.signal)
      .then(items => { if (alive) setInsight(items[0] ?? null) })
      .catch(() => { if (alive) setInsight(null) })
    return () => { alive = false; controller.abort() }
  }, [stock.market, stock.symbol, refreshTick])

  const refresh = () => setRefreshTick(value => value + 1)

  const addToWatchlist = async () => {
    if (isWatched || addBusy) return
    setAddBusy(true)
    try {
      await desktopApi.addStock({ symbol: stock.symbol, market: stock.market, name: stock.name })
      toast(tr('stockDetail.actions.watchAdded'), 'success')
      onWatchlistChanged()
    } catch (err) {
      toast(err instanceof Error ? err.message : tr('stockDetail.actions.watchAddFailed'), 'error')
    } finally {
      setAddBusy(false)
    }
  }

  const openAlert = () => {
    if (!watchedStock) { toast(tr('stockDetail.actions.alertNeedsWatch'), 'info'); return }
    setAlertOpen(true)
  }

  const suggestion = insight?.suggestion
  const suggestionLabel = suggestion && typeof suggestion === 'object'
    ? String(suggestion.summary ?? suggestion.suggestion ?? suggestion.action ?? '')
    : ''
  const changePct = quote?.change_pct ?? null
  const changeAmount = quote?.change_amount ?? null
  const statusText = marketInfo ? `${marketInfo.status_text}${marketInfo.local_time ? ` · ${marketInfo.local_time}` : ''}` : tr('market.unknown')
  const sourceLabel = quote?.source ? tr('stockDetail.chart.sourceWith', { source: quote.source }) : tr('stockDetail.chart.source')

  return <section className="stock-detail-shell">
    <div className="sd-summary">
      <div className="sd-summary-tags"><span>{tr(`markets.${stock.market}`)}</span><span>{tr('stockDetail.tags.primary')}</span>{stock.market === 'CN' && <span>{tr('stockDetail.tags.benchmarkCN')}</span>}</div>
      <div className="sd-summary-metrics">
        <SummaryMetric label={tr('stockDetail.summary.open')} value={numberText(quote?.open_price, locale)}/>
        <SummaryMetric label={tr('stockDetail.summary.high')} value={numberText(quote?.high_price, locale)}/>
        <SummaryMetric label={tr('stockDetail.summary.low')} value={numberText(quote?.low_price, locale)}/>
        <SummaryMetric label={tr('stockDetail.summary.prevClose')} value={numberText(quote?.prev_close, locale)}/>
        <SummaryMetric label={tr('stockDetail.summary.volume')} value={volumeText(quote?.volume, locale, stock.market === 'CN' ? tr('stockDetail.units.lots') : '')}/>
        <SummaryMetric label={tr('stockDetail.summary.turnover')} value={compactAmount(normalizeTurnover(quote), locale)}/>
        <SummaryMetric label={tr('stockDetail.summary.turnoverRate')} value={quote?.turnover_rate == null ? '—' : `${numberText(quote.turnover_rate, locale)}%`}/>
        <SummaryMetric label={tr('stockDetail.summary.volumeRatio')} value={numberText(quote?.volume_ratio, locale)}/>
      </div>
      <div className="market-status"><span className={marketInfo?.status === 'trading' ? 'status-dot live' : 'status-dot'}/>{statusText}</div>
    </div>

    <div className="sd-grid">
      <aside className="sd-sidebar">
        <button className="sd-back" onClick={onBack}><ArrowLeft size={14}/>{tr('stockDetail.back')}</button>
        <div className="side-heading">{tr('stockDetail.sidebar.watch')}<button className="add-group" onClick={onOpenWatch}>{tr('stockDetail.sidebar.edit')}</button></div>
        <div className="sd-watch-list">{watchedRows.map(item => {
          const itemQuote = quotes[keyFor(item.market, item.symbol)]
          const selected = item.symbol === stock.symbol && item.market === stock.market
          return <button key={item.id} className={selected ? 'sd-watch-row sd-watch-selected' : 'sd-watch-row'} onClick={() => onOpenStock({ symbol: item.symbol, market: item.market, name: item.name })}>
            <span><b>{item.name}</b><small>{item.market}:{item.symbol}</small></span>
            <span><b>{numberText(itemQuote?.current_price, locale)}</b><small className={tone(itemQuote?.change_pct)}>{signedPercent(itemQuote?.change_pct, locale)}</small></span>
          </button>
        })}{!watchedRows.length && <p className="market-note">{tr('stockDetail.sidebar.empty')}</p>}</div>
      </aside>

      <main className="sd-main">
        <div className="sd-breadcrumb"><button onClick={onBack}>{tr('stockDetail.breadcrumb')}</button><ChevronRight size={12}/><span>{tr(`markets.${stock.market}`)}</span><ChevronRight size={12}/><b>{stock.name}</b></div>
        <div className="sd-headline">
          <div className="sd-identity"><h1>{stock.name}<small>{stock.symbol}</small></h1><div className="sd-tags"><span>{tr(`markets.${stock.market}`)}</span>{isWatched && <span>{tr('stockDetail.tags.watched')}</span>}{watchedStock?.asset_type && <span>{watchedStock.asset_type.toUpperCase()}</span>}</div></div>
          <div className="sd-actions"><button className="outline-button" onClick={() => void addToWatchlist()} disabled={isWatched || addBusy}><Star size={14}/>{isWatched ? tr('stockDetail.actions.inWatch') : addBusy ? tr('actions.loading') : tr('stockDetail.actions.addWatch')}</button><button className="outline-button" onClick={openAlert}><Bell size={14}/>{tr('stockDetail.actions.alert')}</button><button className="detail-primary sd-ask" onClick={() => onOpenWeb('/assistant')}>{tr('stockDetail.actions.ask')}<ExternalLink size={13}/></button></div>
        </div>
        <div className="sd-price-row"><b className="sd-price">{numberText(quote?.current_price, locale)}</b><span className={`change-pill ${tone(changePct)}`}>{changeAmount != null ? `${changeAmount > 0 ? '+' : ''}${numberText(changeAmount, locale)} ` : ''}{signedPercent(changePct, locale)}</span><small>{quote?.quote_date ? tr('stockDetail.quoteDate', { date: quote.quote_date }) : tr('stockDetail.quoteMissing')}</small><button className="sd-refresh" onClick={refresh} disabled={busy} aria-label={tr('stockDetail.refresh')}><RefreshCw size={13} className={busy ? 'spin' : ''}/></button></div>

        <section className="sd-chart-card">
          <div className="sd-chart-toolbar">
            <div className="sd-chart-tabs"><button disabled title={tr('stockDetail.chart.minutePending')}>{tr('stockDetail.chart.minute')}<small>{tr('stockDetail.status.pending')}</small></button>{INTERVALS.map(item => <button key={item.id} className={interval === item.id ? 'sd-tab-active' : ''} onClick={() => setInterval(item.id)}>{tr(`stockDetail.chart.${item.key}`)}</button>)}</div>
            <div className="sd-chart-legend"><span>{tr('stockDetail.chart.ma')}</span><span>{tr('stockDetail.chart.macd')}</span></div>
          </div>
          {busy && !bars.length ? <div className="kline-empty">{tr('stockDetail.chart.loading')}</div> : error && !bars.length ? <div className="kline-empty">{error}<button onClick={refresh}>{tr('stockDetail.retry')}</button></div> : <KLineChart bars={bars} locale={locale} tr={tr}/>}
          <div className="sd-chart-foot"><span>{tr('stockDetail.chart.range', { interval: tr(`stockDetail.chart.${INTERVALS.find(item => item.id === interval)?.key ?? 'day'}`), count: bars.length })}</span><span>{sourceLabel}</span></div>
        </section>

        <div className="sd-content-tabs" role="tablist">{TABS.map(item => <button key={item.id} role="tab" aria-selected={tab === item.id} className={tab === item.id ? 'sd-tab-active' : ''} onClick={() => setTab(item.id)}>{tr(`stockDetail.tabs.${item.key}`)}</button>)}</div>

        {tab === 'overview' ? <div className="sd-overview">
          <div className="sd-metrics-grid">
            <Metric label={tr('stockDetail.metrics.totalMarketValue')} value={formatYi(quote?.total_market_value, locale, stock.market)}/>
            <Metric label={tr('stockDetail.metrics.circulatingMarketValue')} value={formatYi(quote?.circulating_market_value, locale, stock.market)}/>
            <Metric label={tr('stockDetail.metrics.pe')} value={numberText(quote?.pe_ratio, locale)}/>
            <Metric label={tr('stockDetail.metrics.pb')} value={tr('marketCenter.status.pending')}/>
            <Metric label={tr('stockDetail.metrics.turnoverRate')} value={quote?.turnover_rate == null ? '—' : `${numberText(quote.turnover_rate, locale)}%`}/>
            <Metric label={tr('stockDetail.metrics.volumeRatio')} value={numberText(quote?.volume_ratio, locale)}/>
            <Metric label={tr('stockDetail.metrics.high52')} value={range ? numberText(range.high, locale) : '—'}/>
            <Metric label={tr('stockDetail.metrics.low52')} value={range ? numberText(range.low, locale) : '—'}/>
            <Metric label={tr('stockDetail.metrics.ytd')} value={ytd == null ? '—' : signedPercent(ytd, locale)} valueClass={tone(ytd)}/>
            <Metric label={tr('stockDetail.metrics.dividend')} value={tr('marketCenter.status.pending')}/>
          </div>
          <div className="sd-overview-grid">
            <section className="sd-card"><div className="sd-card-head"><b>{tr('stockDetail.position.title')}</b><span className="micro-tag">{tr('stockDetail.position.accounts', { count: positionRows.length })}</span></div>
              {positionRows.length ? <>{positionRows.map(position => <div className="holding-row" key={position.id}><span>{position.accountName} · {privacy ? '••••' : `${numberText(position.quantity, locale, 0)} ${tr('detail.shares')}`}</span><b className={tone(position.pnl)}>{privacy ? '••••' : compactAmount(position.pnl, locale)}</b></div>)}<div className="holding-row"><span>{tr('stockDetail.position.total')}</span><b className={tone(positionsPnl)}>{privacy ? '••••' : compactAmount(positionsPnl, locale)}</b></div><div className="holding-row"><span>{tr('stockDetail.position.today')}</span><b className={tone(positionsDaily)}>{privacy ? '••••' : compactAmount(positionsDaily, locale)}</b></div></> : <p className="detail-note">{tr('stockDetail.position.notHeld')}</p>}
            </section>
            <section className="sd-card"><div className="sd-card-head"><b>{tr('stockDetail.company.title')}</b><span className="micro-tag">{tr('marketCenter.status.pending')}</span></div><p className="detail-note">{tr('stockDetail.company.description')}</p></section>
            <section className="sd-card"><div className="sd-card-head"><b>{tr('stockDetail.industry.title')}</b><span className="micro-tag">{tr('marketCenter.status.pending')}</span></div><p className="detail-note">{tr('stockDetail.industry.description')}</p></section>
          </div>
        </div> : <PendingTab tab={tab} tr={tr}/>}

        <p className="sd-disclaimer">{tr('marketCenter.footer', { time: quote?.quote_date ?? '—' })}</p>
      </main>

      <aside className="sd-rail">
        <RailCard title={tr('stockDetail.metrics.title')} chip={tr('marketCenter.status.partial')}>
          <RailRow label={tr('stockDetail.metrics.totalMarketValue')} value={formatYi(quote?.total_market_value, locale, stock.market)}/>
          <RailRow label={tr('stockDetail.metrics.pe')} value={numberText(quote?.pe_ratio, locale)}/>
          <RailRow label={tr('stockDetail.metrics.turnoverRate')} value={quote?.turnover_rate == null ? '—' : `${numberText(quote.turnover_rate, locale)}%`}/>
          <RailRow label={tr('stockDetail.metrics.volumeRatio')} value={numberText(quote?.volume_ratio, locale)}/>
          <RailRow label={tr('stockDetail.metrics.high52')} value={range ? numberText(range.high, locale) : '—'}/>
          <RailRow label={tr('stockDetail.metrics.low52')} value={range ? numberText(range.low, locale) : '—'}/>
          <RailRow label={tr('stockDetail.metrics.ytd')} value={ytd == null ? '—' : signedPercent(ytd, locale)} valueClass={tone(ytd)}/>
        </RailCard>
        <RailCard title={tr('stockDetail.rail.capital')} chip={tr('marketCenter.status.pending')}><p className="detail-note">{tr('stockDetail.rail.capitalEmpty')}</p></RailCard>
        <RailCard title={tr('stockDetail.rail.dragon')} chip={tr('marketCenter.status.pending')}><p className="detail-note">{tr('stockDetail.rail.dragonEmpty')}</p></RailCard>
        <RailCard title={tr('stockDetail.rail.heat')} chip={tr('marketCenter.status.pending')}><p className="detail-note">{tr('stockDetail.rail.heatEmpty')}</p></RailCard>
        <RailCard title={tr('stockDetail.rail.notes')} chip={tr('marketCenter.status.pending')}><p className="detail-note">{tr('stockDetail.rail.notesEmpty')}</p></RailCard>
        <RailCard title={tr('stockDetail.rail.ai')} chip={suggestionLabel ? tr('marketCenter.status.available') : tr('marketCenter.status.pending')}>
          {suggestionLabel ? <p className="detail-note">{suggestionLabel}</p> : <p className="detail-note">{tr('stockDetail.rail.aiEmpty')}</p>}
          <button className="report-link" onClick={() => onOpenWeb('/assistant')}>{tr('stockDetail.rail.ask')}<ExternalLink size={12}/></button>
          <p className="sd-disclaimer">{tr('stockDetail.rail.aiDisclaimer')}</p>
        </RailCard>
      </aside>
    </div>

    <Dialog open={alertOpen} onOpenChange={setAlertOpen}>
      <DialogContent className="desktop-modal-content stock-alert-dialog">
        <DialogHeader><span className="eyebrow">{tr('stockDetail.alertEyebrow')}</span><DialogTitle>{stock.name} · {tr('stockDetail.actions.alert')}</DialogTitle></DialogHeader>
        {watchedStock && <StockPriceAlertPanel symbol={stock.symbol} market={stock.market} stockName={stock.name} stockId={watchedStock.id} mode="inline"/>}
      </DialogContent>
    </Dialog>
  </section>
}

function SummaryMetric({ label, value }: { label: string; value: string }) {
  return <div className="sd-summary-metric"><label>{label}</label><b>{value}</b></div>
}

function Metric({ label, value, valueClass }: { label: string; value: string; valueClass?: string }) {
  return <div className="sd-metric"><span>{label}</span><b className={valueClass}>{value}</b></div>
}

function RailCard({ title, chip, children }: { title: string; chip: string; children: ReactNode }) {
  return <section className="sd-rail-card"><div className="sd-card-head"><b>{title}</b><span className="micro-tag">{chip}</span></div>{children}</section>
}

function RailRow({ label, value, valueClass }: { label: string; value: string; valueClass?: string }) {
  return <div className="sd-rail-row"><span>{label}</span><b className={valueClass}>{value}</b></div>
}

function PendingTab({ tab, tr }: { tab: DetailTab; tr: DesktopTr }) {
  return <section className="sd-card sd-pending-tab"><span className="market-pending-mark">∅</span><div><b>{tr(`stockDetail.tabs.${tab}`)}</b><p>{tr(`stockDetail.pendingTab.${tab}`)}</p><small>{tr('marketCenter.pending.noFake')}</small></div></section>
}
