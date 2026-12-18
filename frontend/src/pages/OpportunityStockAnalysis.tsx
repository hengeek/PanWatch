import { useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { ArrowLeft, BarChart3, Check, Clock3, Info, Loader2, ShieldAlert, Sparkles, Star, Target, TrendingDown, TrendingUp } from 'lucide-react'
import {
  insightApi,
  leftSideApi,
  recommendationsApi,
  stocksApi,
  type LeftSideBoard,
  type LeftSideRankingItem,
  type StrategySignalItem,
} from '@panwatch/api'
import { Button } from '@panwatch/base-ui/components/ui/button'
import { useToast } from '@panwatch/base-ui/components/ui/toast'
import StockInsightModal from '@panwatch/biz-ui/components/stock-insight-modal'
import InteractiveKline from '@panwatch/biz-ui/components/InteractiveKline'
import { useTranslation } from 'react-i18next'
import { marketSignTextClass } from '@/lib/market-colors'
import type { QuoteResponse } from '@/lib/portfolio-quotes'

type RouteState = { signal?: StrategySignalItem; name?: string; from?: string; hasPosition?: boolean; assetType?: 'stock' | 'etf' } | null

const LEFT_SIDE_BOARDS: LeftSideBoard[] = ['pe_percentile', 'low_composite', 'low_60', 'low_250', 'low_1000', 'drawdown_10', 'drawdown_30', 'drawdown_90']

const asNumber = (value: unknown): number | null => {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() && Number.isFinite(Number(value))) return Number(value)
  return null
}

const formatPrice = (value: number | null | undefined) => {
  if (value == null || !Number.isFinite(value)) return '--'
  const decimals = Math.abs(value) >= 100 ? 2 : Math.abs(value) >= 1 ? 3 : 4
  return Number(value).toFixed(decimals).replace(/\.?0+$/, '')
}

const isSameStock = (item: StrategySignalItem | undefined, market: string, symbol: string) =>
  !!item && item.stock_market.toUpperCase() === market && item.stock_symbol.toUpperCase() === symbol

export default function OpportunityStockAnalysisPage() {
  const { t } = useTranslation('configuration')
  const tr = t as unknown as (key: string, options?: Record<string, unknown>) => string
  const { t: leftSideT } = useTranslation('leftSide')
  const leftTr = leftSideT as unknown as (key: string, options?: Record<string, unknown>) => string
  const { market: marketParam = '', symbol: symbolParam = '' } = useParams()
  const market = marketParam.toUpperCase()
  const symbol = symbolParam.toUpperCase()
  const location = useLocation()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const routeState = location.state as RouteState
  const signalId = Number(searchParams.get('signal'))
  const snapshotDate = searchParams.get('snapshot') || ''
  const stateSignal = isSameStock(routeState?.signal, market, symbol)
    && (!(signalId > 0) || routeState?.signal?.id === signalId)
    && (!snapshotDate || routeState?.signal?.snapshot_date === snapshotDate)
    ? routeState?.signal ?? null
    : null
  const analysisSource = searchParams.get('source') === 'left-side' ? 'left-side' : 'opportunities'
  const boardParam = searchParams.get('board') as LeftSideBoard | null
  const leftSideBoard = boardParam && LEFT_SIDE_BOARDS.includes(boardParam) ? boardParam : 'low_composite'
  const rankParam = Number(searchParams.get('rank'))
  const assetTypeParam = searchParams.get('assetType')
  const assetType = routeState?.assetType || (assetTypeParam === 'etf' ? 'etf' : 'stock')
  const suppliedName = routeState?.name || searchParams.get('name') || ''
  const { toast } = useToast()

  const [signal, setSignal] = useState<StrategySignalItem | null>(stateSignal)
  const [signalLoading, setSignalLoading] = useState(!stateSignal)
  const [signalFailed, setSignalFailed] = useState(false)
  const [quote, setQuote] = useState<QuoteResponse | null>(null)
  const [leftSideCandidate, setLeftSideCandidate] = useState<LeftSideRankingItem | null>(null)
  const [leftSideLoading, setLeftSideLoading] = useState(false)
  const [leftSideLoadFailed, setLeftSideLoadFailed] = useState(false)
  const [leftSideSignalDate, setLeftSideSignalDate] = useState('')
  const [watchlisted, setWatchlisted] = useState<boolean | null>(null)
  const [adding, setAdding] = useState(false)
  const [insightOpen, setInsightOpen] = useState(false)

  useEffect(() => {
    let alive = true
    if (stateSignal) {
      setSignal(stateSignal)
      setSignalFailed(false)
      setSignalLoading(false)
      return () => { alive = false }
    }
    setSignal(null)
    setSignalFailed(false)
    setSignalLoading(true)
    recommendationsApi.listStrategySignals({
      market,
      status: 'all',
      limit: 1,
      snapshot_date: signalId > 0 ? snapshotDate || undefined : undefined,
      signal_id: signalId > 0 ? signalId : undefined,
      stock_symbol: signalId > 0 ? undefined : symbol,
      include_payload: true,
    }).then((result) => {
      if (!alive) return
      const match = result.items.find((item) => (signalId > 0 ? item.id === signalId : true) && isSameStock(item, market, symbol))
      setSignal(match || null)
      setSignalFailed(false)
    }).catch(() => {
      if (alive) {
        setSignal(null)
        setSignalFailed(true)
      }
    }).finally(() => {
      if (alive) setSignalLoading(false)
    })
    return () => { alive = false }
  }, [analysisSource, market, signalId, snapshotDate, stateSignal, symbol])

  useEffect(() => {
    let alive = true
    setQuote(null)
    insightApi.quote<QuoteResponse>(symbol, market)
      .then((result) => { if (alive) setQuote(result || null) })
      .catch(() => { if (alive) setQuote(null) })
    stocksApi.list()
      .then((rows) => {
        if (alive) setWatchlisted((rows || []).some((row) => row.watched !== false && row.market.toUpperCase() === market && row.symbol.toUpperCase() === symbol))
      })
      .catch(() => { if (alive) setWatchlisted(false) })
    return () => { alive = false }
  }, [market, symbol])

  useEffect(() => {
    let alive = true
    if (analysisSource !== 'left-side' || !snapshotDate) {
      setLeftSideCandidate(null)
      setLeftSideSignalDate('')
      setLeftSideLoading(false)
      setLeftSideLoadFailed(false)
      return () => { alive = false }
    }
    setLeftSideLoading(true)
    setLeftSideLoadFailed(false)
    leftSideApi.rankings(leftSideBoard, snapshotDate, 0, 1, symbol)
      .then((result) => {
        if (!alive) return
        setLeftSideCandidate(result.items.find((item) => item.symbol.toUpperCase() === symbol) || null)
        setLeftSideSignalDate(result.signal_date || '')
      })
      .catch(() => {
        if (alive) {
          setLeftSideCandidate(null)
          setLeftSideLoadFailed(true)
        }
      })
      .finally(() => { if (alive) setLeftSideLoading(false) })
    return () => { alive = false }
  }, [analysisSource, leftSideBoard, snapshotDate, symbol])

  const plan = useMemo(() => {
    const payload = signal?.payload && typeof signal.payload === 'object' ? signal.payload : {}
    const sourceMeta = payload.source_meta && typeof payload.source_meta === 'object'
      ? payload.source_meta as Record<string, unknown>
      : {}
    const sourcePlan = sourceMeta.plan && typeof sourceMeta.plan === 'object'
      ? sourceMeta.plan as Record<string, unknown>
      : {}
    const entryLow = asNumber(signal?.entry_low) ?? asNumber(sourcePlan.entry_low)
    const entryHigh = asNumber(signal?.entry_high) ?? asNumber(sourcePlan.entry_high)
    const stopLoss = asNumber(signal?.stop_loss) ?? asNumber(sourcePlan.stop_loss)
    const targetPrice = asNumber(signal?.target_price) ?? asNumber(sourcePlan.target_price)
    const referenceEntry = entryLow != null && entryHigh != null
      ? (entryLow + entryHigh) / 2
      : entryLow ?? entryHigh
    const risk = referenceEntry != null && stopLoss != null ? Math.abs(referenceEntry - stopLoss) : null
    const reward = referenceEntry != null && targetPrice != null ? Math.abs(targetPrice - referenceEntry) : null
    const rewardRisk = risk != null && risk > 0 && reward != null ? reward / risk : null
    return { entryLow, entryHigh, stopLoss, targetPrice, rewardRisk }
  }, [signal])

  const activeSignal = isSameStock(signal || undefined, market, symbol) ? signal : null
  const displayName = activeSignal?.stock_name || leftSideCandidate?.name || suppliedName || symbol
  const currentPrice = quote?.current_price
  const change = quote?.change_pct
  const quoteDate = quote?.quote_date
  const actionLabel = activeSignal
    ? tr(`opportunities.actionCodes.${activeSignal.action}`, { defaultValue: activeSignal.action_label || activeSignal.action })
    : ''
  const score = Math.round(activeSignal?.rank_score || activeSignal?.score || 0)
  const factors = activeSignal?.factor_explain
  const positiveFactors = factors?.positive || []
  const negativeFactors = factors?.negative || []

  const addToWatchlist = async () => {
    if (watchlisted || adding) return
    setAdding(true)
    try {
      await stocksApi.create({ symbol, market, name: displayName, asset_type: assetType })
      setWatchlisted(true)
      toast(tr('opportunities.detail.added'), 'success')
    } catch (error) {
      toast(error instanceof Error ? error.message : tr('opportunities.detail.addFailed'), 'error')
    } finally {
      setAdding(false)
    }
  }

  const goBack = () => {
    const requestedPath = routeState?.from || searchParams.get('from') || ''
    const fallback = analysisSource === 'left-side' ? '/opportunities?view=left-side' : '/opportunities'
    navigate(requestedPath.startsWith('/') && !requestedPath.startsWith('//') ? requestedPath : fallback)
  }

  return (
    <div className="page-container mx-auto max-w-6xl pb-10">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <Button variant="ghost" size="sm" onClick={goBack} className="-ml-2">
          <ArrowLeft className="mr-2 h-4 w-4" />{tr('opportunities.detail.back')}
        </Button>
        <div className="text-xs text-muted-foreground">
          {analysisSource === 'left-side'
            ? `${tr('opportunities.detail.leftSideSnapshot')}: ${leftSideSignalDate || '--'}`
            : activeSignal
              ? `${tr('opportunities.detail.snapshot')}: ${activeSignal.snapshot_date || '--'}`
              : ''}
        </div>
      </div>

      <section className="card overflow-hidden border-primary/20">
        <div className="flex flex-col gap-5 p-5 md:flex-row md:items-center md:justify-between md:p-7">
          <div className="min-w-0">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <span className="rounded-full border border-primary/20 bg-primary/10 px-2.5 py-1 text-[11px] font-medium text-primary">
                {tr(`opportunities.markets.${market}`, { defaultValue: market })}
              </span>
              {activeSignal && <>
                <span className={`rounded-full px-2.5 py-1 text-[11px] font-medium ${activeSignal.action === 'buy' || activeSignal.action === 'add' ? 'bg-market-up/15 text-market-up' : 'bg-accent text-muted-foreground'}`}>
                  {actionLabel}
                </span>
                <span className="text-[11px] text-muted-foreground">{tr('opportunities.detail.signalScore', { score })}</span>
              </>}
            </div>
            <h1 className="truncate text-2xl font-bold tracking-tight md:text-3xl">{displayName}</h1>
            <p className="mt-1 font-mono text-sm text-muted-foreground">{market}:{symbol}</p>
          </div>
          <div className="md:min-w-48 md:text-right">
            <div className="text-[11px] text-muted-foreground">{tr('opportunities.detail.latestQuote')}</div>
            <div className="mt-1 flex items-baseline gap-2 md:justify-end">
              <span className="font-mono text-3xl font-semibold">{formatPrice(currentPrice)}</span>
              {change != null && <span className={`inline-flex items-center gap-1 text-sm font-semibold ${marketSignTextClass(change)}`}>
                {change > 0 ? <TrendingUp className="h-4 w-4" /> : change < 0 ? <TrendingDown className="h-4 w-4" /> : null}
                {change > 0 ? '+' : ''}{change.toFixed(2)}%
              </span>}
            </div>
            <div className="mt-1 inline-flex items-center gap-1 text-[10px] text-muted-foreground">
              <Clock3 className="h-3 w-3" />
              {quoteDate ? tr('opportunities.detail.quoteDate', { date: quoteDate }) : tr('opportunities.detail.quoteUnavailable')}
            </div>
          </div>
        </div>
      </section>

      <section className="card mt-4 p-3 sm:p-5">
        <div className="mb-3 flex items-center gap-2 text-sm font-semibold">
          <BarChart3 className="h-4 w-4 text-primary" />{tr('opportunities.detail.kline')}
        </div>
        <InteractiveKline symbol={symbol} market={market} initialInterval="1d" initialDays="250" />
      </section>

      {analysisSource === 'left-side' && <LeftSideAnalysis
        candidate={leftSideCandidate}
        loading={leftSideLoading}
        failed={leftSideLoadFailed}
        board={leftSideBoard}
        rank={Number.isFinite(rankParam) && rankParam > 0 ? rankParam : null}
        tr={tr}
        leftTr={leftTr}
      />}

      {signalLoading && <div className="mt-4 flex items-center gap-2 rounded-xl border border-border/60 bg-card p-4 text-xs text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" />{tr('opportunities.detail.loading')}
      </div>}

      {activeSignal ? <SignalAnalysis signal={activeSignal} plan={plan} actionLabel={actionLabel} score={score} tr={tr} positiveFactors={positiveFactors} negativeFactors={negativeFactors} /> : !signalLoading && (signalId > 0 || analysisSource !== 'left-side') ? (
        <div className="card mt-4 flex items-start gap-3 p-5">
          <Info className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
          <div>
            <div className="text-sm font-semibold">{tr('opportunities.detail.noSignalTitle')}</div>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              {signalFailed ? tr('opportunities.detail.loadFailed') : signalId > 0 ? tr('opportunities.detail.notFound') : tr('opportunities.detail.noSignal')}
            </p>
          </div>
        </div>
      ) : null}

      <div className="mt-4 flex flex-col gap-2 sm:flex-row">
        <Button onClick={() => setInsightOpen(true)} className="flex-1">
          <Sparkles className="mr-2 h-4 w-4" />{tr('opportunities.detail.aiDiagnosis')}
        </Button>
        <Button variant={watchlisted ? 'secondary' : 'outline'} onClick={() => void addToWatchlist()} disabled={watchlisted === true || adding || watchlisted === null} className="flex-1">
          {adding ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : watchlisted ? <Check className="mr-2 h-4 w-4" /> : <Star className="mr-2 h-4 w-4" />}
          {watchlisted ? tr('opportunities.detail.added') : watchlisted === null ? tr('opportunities.detail.checkingWatchlist') : tr('opportunities.detail.addToWatchlist')}
        </Button>
      </div>

      <StockInsightModal
        open={insightOpen}
        onOpenChange={setInsightOpen}
        symbol={symbol}
        market={market}
        stockName={displayName}
        hasPosition={!!(activeSignal?.is_holding_snapshot || routeState?.hasPosition || searchParams.get('hasPosition') === 'true')}
      />
    </div>
  )
}

function LeftSideAnalysis({ candidate, loading, failed, board, rank, tr, leftTr }: {
  candidate: LeftSideRankingItem | null
  loading: boolean
  failed: boolean
  board: LeftSideBoard
  rank: number | null
  tr: (key: string, options?: Record<string, unknown>) => string
  leftTr: (key: string, options?: Record<string, unknown>) => string
}) {
  const metric = (label: string, value: string | number | null | undefined) => (
    <div className="rounded-lg border border-border/60 bg-background/70 p-3">
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className="mt-1 font-mono text-sm font-semibold">{value == null || value === '' ? '--' : value}</div>
    </div>
  )
  const number = (value: number | null | undefined, digits = 2) => value == null ? null : value.toFixed(digits)
  const selectedDrawdown = board === 'drawdown_10' ? candidate?.drawdown_10 : board === 'drawdown_30' ? candidate?.drawdown_30 : candidate?.drawdown_90

  return (
    <section className="card mt-4 p-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-sm font-semibold"><ShieldAlert className="h-4 w-4 text-primary" />{tr('opportunities.detail.leftSideAnalysis')}</div>
        <span className="rounded-full bg-accent px-2.5 py-1 text-[10px] text-muted-foreground">{leftTr(`boards.${board}`)}</span>
      </div>
      {loading ? <div className="flex items-center gap-2 py-5 text-xs text-muted-foreground"><Loader2 className="h-4 w-4 animate-spin" />{tr('opportunities.detail.loading')}</div> : !candidate ? (
        <p className="rounded-lg bg-accent/40 p-3 text-xs leading-5 text-muted-foreground">
          {failed ? tr('opportunities.detail.leftSideLoadFailed') : tr('opportunities.detail.leftSideUnavailable')}
        </p>
      ) : <>
        <p className="mb-3 text-xs leading-5 text-muted-foreground">{tr('opportunities.detail.leftSideHint')}</p>
        <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
          {metric(leftTr('columns.rank'), rank == null ? null : `#${rank}`)}
          {metric(leftTr('columns.close'), number(candidate.signal_close))}
          {metric(leftTr('columns.pe'), number(candidate.pe_ttm))}
          {metric(leftTr('columns.pePercentile'), candidate.pe_percentile == null ? null : `${candidate.pe_percentile.toFixed(1)}%`)}
          {metric(leftTr('columns.low60'), number(candidate.low_60))}
          {metric(leftTr('columns.low250'), number(candidate.low_250))}
          {metric(leftTr('columns.low1000'), number(candidate.low_1000))}
          {metric(leftTr('columns.score'), number(candidate.low_composite))}
          {metric(leftTr('columns.drawdown'), selectedDrawdown == null ? null : `${selectedDrawdown.toFixed(2)}%`)}
          {metric(leftTr('columns.forwardPe'), number(candidate.forward_pe))}
          {metric(leftTr('columns.peg'), number(candidate.peg))}
          {metric(leftTr('columns.sample'), `${candidate.sample_start || '--'} — ${candidate.sample_end || '--'}`)}
        </div>
        <div className="mt-3 text-[10px] text-muted-foreground">{tr('opportunities.detail.leftSideDataDate', { date: candidate.signal_date || '--' })}</div>
      </>}
    </section>
  )
}

function SignalAnalysis({ signal, plan, actionLabel, score, tr, positiveFactors, negativeFactors }: {
  signal: StrategySignalItem
  plan: { entryLow: number | null; entryHigh: number | null; stopLoss: number | null; targetPrice: number | null; rewardRisk: number | null }
  actionLabel: string
  score: number
  tr: (key: string, options?: Record<string, unknown>) => string
  positiveFactors: NonNullable<NonNullable<StrategySignalItem['factor_explain']>['positive']>
  negativeFactors: NonNullable<NonNullable<StrategySignalItem['factor_explain']>['negative']>
}) {
  return <>
    <section className="card mt-4 overflow-hidden">
      <div className="border-b border-border/60 bg-accent/30 px-5 py-4 md:px-7">
        <div className="flex items-start gap-3">
          <div className="mt-0.5 rounded-lg bg-primary/10 p-2 text-primary"><Sparkles className="h-4 w-4" /></div>
          <div className="min-w-0">
            <div className="text-xs font-semibold">{tr('opportunities.detail.strategyMatch')}</div>
            <div className="mt-1 text-sm font-medium">{signal.strategy_name || signal.strategy_code} · {actionLabel} · {tr('opportunities.detail.signalScore', { score })}</div>
            {signal.signal && <p className="mt-1 text-sm text-muted-foreground">{signal.signal}</p>}
            <p className="mt-1 text-[10px] text-muted-foreground">{tr('opportunities.detail.snapshot')}: {signal.snapshot_date || '--'}</p>
          </div>
        </div>
      </div>
    </section>

    <section className="mt-4">
      <div className="mb-2 flex items-center gap-2 text-sm font-semibold"><Target className="h-4 w-4 text-primary" />{tr('opportunities.detail.tradePlan')}</div>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <PlanCard title={tr('opportunities.entry')} value={plan.entryLow != null || plan.entryHigh != null ? `${formatPrice(plan.entryLow)} – ${formatPrice(plan.entryHigh)}` : tr('opportunities.detail.notAvailable')} hint={tr('opportunities.detail.entryHint')} tone="green" />
        <PlanCard title={tr('opportunities.stopLoss')} value={formatPrice(plan.stopLoss)} hint={signal.invalidation || tr('opportunities.detail.stopHint')} tone="red" />
        <PlanCard title={tr('opportunities.target')} value={formatPrice(plan.targetPrice)} hint={tr('opportunities.detail.targetHint')} tone="blue" />
        <PlanCard title={tr('opportunities.detail.riskReward')} value={plan.rewardRisk != null ? `1 : ${plan.rewardRisk.toFixed(2)}` : tr('opportunities.detail.notAvailable')} hint={tr('opportunities.detail.riskRewardHint')} tone="violet" />
      </div>
    </section>

    <div className="mt-5 grid gap-4 lg:grid-cols-[minmax(0,1.6fr)_minmax(260px,0.8fr)]">
      <div className="space-y-4">
        <section className="card p-5">
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold"><BarChart3 className="h-4 w-4 text-primary" />{tr('opportunities.detail.whySelected')}</div>
          <p className="whitespace-pre-line text-sm leading-6 text-foreground">{signal.reason || signal.signal || tr('opportunities.detail.noReason')}</p>
          {!!signal.evidence?.length && <div className="mt-4 space-y-2">
            <div className="text-xs font-medium text-muted-foreground">{tr('opportunities.detail.evidence')}</div>
            <ul className="space-y-2">{signal.evidence.map((entry, index) => <li key={`${index}-${entry}`} className="flex items-start gap-2 rounded-lg bg-accent/45 px-3 py-2 text-xs leading-5"><Check className="mt-0.5 h-3.5 w-3.5 shrink-0 text-market-up" />{entry}</li>)}</ul>
          </div>}
        </section>

        {(positiveFactors.length > 0 || negativeFactors.length > 0) && <section className="card p-5">
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold"><TrendingUp className="h-4 w-4 text-primary" />{tr('opportunities.detail.factorBreakdown')}</div>
          <div className="grid gap-3 sm:grid-cols-2">{[...positiveFactors.map(factor => ({ ...factor, positive: true })), ...negativeFactors.map(factor => ({ ...factor, positive: false }))].map((factor, index) => <div key={`${factor.factor}-${index}`} className="flex items-center justify-between gap-3 rounded-lg border border-border/60 bg-card/70 px-3 py-2 text-xs">
            <span>{tr(`opportunities.factors.${factor.factor}`, { defaultValue: factor.label || factor.factor })}</span>
            <span className={`font-mono font-semibold ${factor.positive ? 'text-market-up' : 'text-market-down'}`}>{factor.positive ? '+' : ''}{Number(factor.contribution).toFixed(1)}</span>
          </div>)}</div>
        </section>}
      </div>

      <aside className="space-y-4">
        <section className="card p-5">
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold"><ShieldAlert className="h-4 w-4 text-amber-500" />{tr('opportunities.detail.riskAndSource')}</div>
          <dl className="space-y-3 text-xs">
            <DetailRow label={tr('opportunities.risk')} value={tr(`opportunities.riskLevels.${signal.risk_level || 'medium'}`, { defaultValue: signal.risk_level || '--' })} />
            <DetailRow label={tr('opportunities.sourcePool')} value={signal.source_pool_label || tr(`opportunities.sourcePools.${signal.source_pool}`, { defaultValue: signal.source_pool || '--' })} />
            <DetailRow label={tr('opportunities.sourceAgent')} value={signal.source_agent ? tr(`opportunities.agents.${signal.source_agent}`, { defaultValue: signal.source_agent }) : '--'} />
            <DetailRow label={tr('opportunities.detail.confidence')} value={signal.confidence != null ? `${Math.round(signal.confidence * 100)}%` : '--'} />
            <DetailRow label={tr('opportunities.detail.planQuality')} value={signal.plan_quality != null ? `${Math.round(signal.plan_quality)}/100` : '--'} />
          </dl>
          {signal.constrained && <div className="mt-4 rounded-lg border border-amber-500/25 bg-amber-500/10 p-3 text-xs leading-5 text-amber-600 dark:text-amber-300">{tr('opportunities.constraint')}: {(signal.constraint_reasons || []).join('；') || tr('opportunities.autoDowngraded')}</div>}
        </section>
        <section className="card p-5">
          <div className="mb-2 flex items-center gap-2 text-xs font-semibold"><Info className="h-4 w-4 text-muted-foreground" />{tr('opportunities.detail.noticeTitle')}</div>
          <p className="text-xs leading-5 text-muted-foreground">{tr('opportunities.detail.notice')}</p>
        </section>
      </aside>
    </div>
  </>
}

function PlanCard({ title, value, hint, tone }: { title: string; value: string; hint: string; tone: 'green' | 'red' | 'blue' | 'violet' }) {
  const tones = {
    green: 'border-market-up/25 bg-market-up/5 text-market-up',
    red: 'border-market-down/25 bg-market-down/5 text-market-down',
    blue: 'border-blue-500/25 bg-blue-500/5 text-blue-500',
    violet: 'border-violet-500/25 bg-violet-500/5 text-violet-500',
  }
  return <div className={`rounded-xl border p-4 ${tones[tone]}`}>
    <div className="text-xs font-medium">{title}</div>
    <div className="mt-2 font-mono text-lg font-semibold text-foreground">{value}</div>
    <div className="mt-1 line-clamp-2 text-[11px] leading-4 text-muted-foreground">{hint}</div>
  </div>
}

function DetailRow({ label, value }: { label: string; value: string }) {
  return <div className="flex items-start justify-between gap-3"><dt className="text-muted-foreground">{label}</dt><dd className="text-right font-medium text-foreground">{value}</dd></div>
}
