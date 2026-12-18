import { useCallback, useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { AlertTriangle, BarChart3, Bell, CalendarClock, CreditCard, Play, Plus, Power, RefreshCw, RotateCcw, SlidersHorizontal, TrendingUp, Trophy, Wallet, type LucideIcon } from 'lucide-react'
import {
  leftSideApi,
  type LeftSideExperimentAccount,
  type LeftSideExperimentAccountDetail,
  type LeftSideExperimentPosition,
  type LeftSideExperimentRunResult,
  type LeftSideExperimentTrade,
  type LeftSideNotificationChannel,
} from '@panwatch/api'
import { Button } from '@panwatch/base-ui/components/ui/button'
import { Input } from '@panwatch/base-ui/components/ui/input'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@panwatch/base-ui/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@panwatch/base-ui/components/ui/select'
import { Switch } from '@panwatch/base-ui/components/ui/switch'
import { useConfirm } from '@panwatch/base-ui/components/ui/confirm-dialog'
import { useToast } from '@panwatch/base-ui/components/ui/toast'
import { useTranslation } from 'react-i18next'
import { marketSignTextClass } from '@/lib/market-colors'

type HistoryView = 'open' | 'closed' | 'trades'
type AccountForm = {
  name: string
  startingCash: string
  commissionRate: string
  minimumCommission: string
  stampTaxRate: string
  transferFeeRate: string
}

type AccountSettingsForm = Omit<AccountForm, 'name'>

const emptyForm: AccountForm = {
  name: '',
  startingCash: '',
  commissionRate: '',
  minimumCommission: '',
  stampTaxRate: '',
  transferFeeRate: '',
}

const emptySettingsForm: AccountSettingsForm = {
  startingCash: '',
  commissionRate: '',
  minimumCommission: '',
  stampTaxRate: '',
  transferFeeRate: '',
}

function day(value?: string | null): string {
  return value ? value.slice(0, 10) : '—'
}

function formatMoney(value: number | null | undefined, locale: string): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return new Intl.NumberFormat(locale, { style: 'currency', currency: 'CNY', maximumFractionDigits: 2 }).format(value)
}

function formatPnl(value: number | null | undefined, locale: string): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${formatMoney(value, locale)}`
}

function MetricCard({ label, value, detail, tone, icon: Icon = Wallet }: { label: string; value: string; detail?: string; tone?: string; icon?: LucideIcon }) {
  return (
    <div className="card min-w-0 p-3">
      <div className="mb-1 flex items-center gap-1.5 text-xs text-muted-foreground">
        <Icon className="h-3.5 w-3.5 shrink-0" />
        <span className="truncate">{label}</span>
      </div>
      <div className={`truncate text-base font-semibold md:text-lg ${tone || ''}`}>{value}</div>
      {detail && <div className="mt-1 truncate text-[11px] text-muted-foreground">{detail}</div>}
    </div>
  )
}

function Pnl({ value, locale }: { value: number | null | undefined; locale: string }) {
  return <span className={value == null ? 'text-muted-foreground' : marketSignTextClass(value)}>{formatPnl(value, locale)}</span>
}

export default function LeftSidePaperTradingPage() {
  const { t, i18n } = useTranslation('leftSide')
  const tr = useCallback(
    (key: string, options?: Record<string, unknown>) =>
      (t as unknown as (key: string, options?: Record<string, unknown>) => string)(`paperSimulation.${key}`, options),
    [t],
  )
  const { toast } = useToast()
  const confirmAction = useConfirm()
  const locale = i18n.resolvedLanguage === 'en-US' ? 'en-US' : 'zh-CN'

  const [accounts, setAccounts] = useState<LeftSideExperimentAccount[]>([])
  const [selectedAccountId, setSelectedAccountId] = useState('')
  const [detail, setDetail] = useState<LeftSideExperimentAccountDetail | null>(null)
  const [historyView, setHistoryView] = useState<HistoryView>('open')
  const [runResult, setRunResult] = useState<LeftSideExperimentRunResult | null>(null)
  const [accountDialogOpen, setAccountDialogOpen] = useState(false)
  const [form, setForm] = useState<AccountForm>(emptyForm)
  const [settingsDialogOpen, setSettingsDialogOpen] = useState(false)
  const [settingsForm, setSettingsForm] = useState<AccountSettingsForm>(emptySettingsForm)
  const [loadingIndex, setLoadingIndex] = useState(true)
  const [loadingDetail, setLoadingDetail] = useState(false)
  const [running, setRunning] = useState(false)
  const [savingStatus, setSavingStatus] = useState(false)
  const [savingSettings, setSavingSettings] = useState(false)
  const [creatingAccount, setCreatingAccount] = useState(false)
  const [notificationsOpen, setNotificationsOpen] = useState(false)
  const [notificationsEnabled, setNotificationsEnabled] = useState(false)
  const [notificationChannels, setNotificationChannels] = useState<LeftSideNotificationChannel[]>([])
  const [selectedNotificationChannelIds, setSelectedNotificationChannelIds] = useState<Set<number>>(new Set())
  const [savingNotifications, setSavingNotifications] = useState(false)
  const [testingNotification, setTestingNotification] = useState(false)
  const [resettingAccount, setResettingAccount] = useState(false)
  const [reloadVersion, setReloadVersion] = useState(0)

  const loadIndex = useCallback(async () => {
    setLoadingIndex(true)
    try {
      const accountResult = await leftSideApi.accounts()
      setAccounts(accountResult.items)
      setSelectedAccountId(current => current && accountResult.items.some(account => account.id === current)
        ? current
        : accountResult.items[0]?.id || '')
    } catch {
      toast(tr('operationFailed'), 'error')
    } finally {
      setLoadingIndex(false)
    }
  }, [toast, tr])

  useEffect(() => {
    void loadIndex()
  }, [loadIndex, reloadVersion])

  useEffect(() => {
    setRunResult(null)
  }, [selectedAccountId])

  useEffect(() => {
    let active = true
    setDetail(null)
    if (!selectedAccountId) {
      setLoadingDetail(false)
      return () => { active = false }
    }
    setLoadingDetail(true)
    void leftSideApi.account(selectedAccountId)
      .then(value => { if (active) setDetail(value) })
      .catch(() => { if (active) toast(tr('operationFailed'), 'error') })
      .finally(() => { if (active) setLoadingDetail(false) })
    return () => { active = false }
  }, [selectedAccountId, reloadVersion, toast, tr])

  const selectedDetail = detail?.account.id === selectedAccountId ? detail : null
  const selectedAccount = accounts.find(account => account.id === selectedAccountId) || selectedDetail?.account || null
  const openPositions = selectedDetail?.positions.filter(position => position.status === 'open') || []
  const closedPositions = selectedDetail?.positions.filter(position => position.status === 'closed') || []
  const closedWithPnl = closedPositions.filter(position => position.realized_pnl != null)
  const winningPositions = closedWithPnl.filter(position => (position.realized_pnl || 0) > 0).length
  const winRate = closedWithPnl.length ? winningPositions / closedWithPnl.length * 100 : null
  const canRun = Boolean(
    selectedAccountId
    && selectedAccount?.status === 'active'
    && !running
    && !resettingAccount,
  )

  const refresh = () => setReloadVersion(value => value + 1)

  const openAccountSettings = () => {
    if (!selectedAccount) return
    const config = selectedAccount.config || {}
    const configValue = (key: string) => config[key] == null ? '' : String(config[key])
    setSettingsForm({
      startingCash: String(selectedAccount.starting_cash),
      commissionRate: configValue('commission_rate'),
      minimumCommission: configValue('minimum_commission'),
      stampTaxRate: configValue('stamp_tax_rate'),
      transferFeeRate: configValue('transfer_fee_rate'),
    })
    setSettingsDialogOpen(true)
  }

  const saveAccountSettings = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!selectedAccount) return
    const startingCash = Number(settingsForm.startingCash)
    const feeValues = [settingsForm.commissionRate, settingsForm.minimumCommission, settingsForm.stampTaxRate, settingsForm.transferFeeRate]
    if (!Number.isFinite(startingCash) || startingCash <= 0) {
      toast(tr('invalidStartingCash'), 'error')
      return
    }
    if (feeValues.some(value => !value.trim() || !Number.isFinite(Number(value)) || Number(value) < 0)) {
      toast(tr('invalidFee'), 'error')
      return
    }
    setSavingSettings(true)
    try {
      const updated = await leftSideApi.updateAccountSettings(selectedAccount.id, {
        starting_cash: startingCash,
        commission_rate: Number(settingsForm.commissionRate),
        minimum_commission: Number(settingsForm.minimumCommission),
        stamp_tax_rate: Number(settingsForm.stampTaxRate),
        transfer_fee_rate: Number(settingsForm.transferFeeRate),
      })
      setAccounts(current => current.map(account => account.id === updated.id ? updated : account))
      setDetail(current => current ? { ...current, account: updated } : current)
      setSettingsDialogOpen(false)
      toast(tr('settingsUpdated'), 'success')
      refresh()
    } catch (error) {
      toast(error instanceof Error ? error.message : tr('settingsFailed'), 'error')
    } finally {
      setSavingSettings(false)
    }
  }

  const changeAccountStatus = async () => {
    if (!selectedAccount) return
    setSavingStatus(true)
    const nextStatus = selectedAccount.status === 'active' ? 'paused' : 'active'
    try {
      const updated = await leftSideApi.setAccountStatus(selectedAccount.id, nextStatus)
      setAccounts(current => current.map(account => account.id === updated.id ? updated : account))
      setDetail(current => current ? { ...current, account: updated } : current)
      toast(tr('statusUpdated'), 'success')
    } catch {
      toast(tr('operationFailed'), 'error')
    } finally {
      setSavingStatus(false)
    }
  }

  const createAccount = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const startingCash = Number(form.startingCash)
    const feeValues = [form.commissionRate, form.minimumCommission, form.stampTaxRate, form.transferFeeRate]
    if (!Number.isFinite(startingCash) || startingCash <= 0) {
      toast(tr('invalidStartingCash'), 'error')
      return
    }
    if (feeValues.some(value => !value.trim() || !Number.isFinite(Number(value)) || Number(value) < 0)) {
      toast(tr('invalidFee'), 'error')
      return
    }
    setCreatingAccount(true)
    try {
      const created = await leftSideApi.createAccount({
        name: form.name.trim() || tr('account'),
        starting_cash: startingCash,
        commission_rate: Number(form.commissionRate),
        minimum_commission: Number(form.minimumCommission),
        stamp_tax_rate: Number(form.stampTaxRate),
        transfer_fee_rate: Number(form.transferFeeRate),
      })
      setAccounts(current => [created, ...current.filter(account => account.id !== created.id)])
      setSelectedAccountId(created.id)
      setForm(emptyForm)
      setAccountDialogOpen(false)
      toast(tr('createSuccess'), 'success')
    } catch {
      toast(tr('createFailed'), 'error')
    } finally {
      setCreatingAccount(false)
    }
  }

  const runSimulation = async () => {
    if (!selectedAccountId || !canRun) return
    setRunning(true)
    try {
      const result = await leftSideApi.runAutomaticSimulation(selectedAccountId)
      setRunResult(result)
      setReloadVersion(value => value + 1)
      if (result.replay_complete) {
        toast(tr('runSuccess', { buys: result.buys_created, sells: result.sells_created }), 'success')
      } else {
        toast(tr('runPartial'), 'error')
      }
    } catch {
      toast(tr('runFailed'), 'error')
    } finally {
      setRunning(false)
    }
  }

  const openNotifications = async () => {
    if (!selectedAccountId) return
    setNotificationsOpen(true)
    try {
      const settings = await leftSideApi.notificationSettings(selectedAccountId)
      setNotificationsEnabled(settings.enabled)
      setNotificationChannels(settings.channels)
      setSelectedNotificationChannelIds(new Set(settings.channel_ids))
    } catch {
      toast(tr('notificationSettingsFailed'), 'error')
    }
  }

  const saveNotifications = async () => {
    if (!selectedAccountId) return
    setSavingNotifications(true)
    try {
      const settings = await leftSideApi.updateNotificationSettings(selectedAccountId, {
        enabled: notificationsEnabled,
        channel_ids: Array.from(selectedNotificationChannelIds),
      })
      setNotificationsEnabled(settings.enabled)
      setNotificationChannels(settings.channels)
      setSelectedNotificationChannelIds(new Set(settings.channel_ids))
      setNotificationsOpen(false)
      toast(tr('notificationSettingsSaved'), 'success')
    } catch (error) {
      toast(error instanceof Error ? error.message : tr('notificationSettingsFailed'), 'error')
    } finally {
      setSavingNotifications(false)
    }
  }

  const sendTestNotification = async () => {
    if (!selectedAccountId) return
    setTestingNotification(true)
    try {
      const saved = await leftSideApi.updateNotificationSettings(selectedAccountId, {
        enabled: notificationsEnabled,
        channel_ids: Array.from(selectedNotificationChannelIds),
      })
      setNotificationChannels(saved.channels)
      await leftSideApi.testNotification(selectedAccountId)
      toast(tr('notificationTestSent'), 'success')
    } catch (error) {
      toast(error instanceof Error ? error.message : tr('notificationTestFailed'), 'error')
    } finally {
      setTestingNotification(false)
    }
  }

  const toggleNotificationChannel = (channelId: number) => {
    setSelectedNotificationChannelIds(current => {
      const next = new Set(current)
      if (next.has(channelId)) next.delete(channelId)
      else next.add(channelId)
      return next
    })
  }

  const resetSimulation = async () => {
    if (!selectedAccountId || !(await confirmAction(tr('resetConfirm'), { destructive: true }))) return
    setResettingAccount(true)
    try {
      await leftSideApi.resetAccount(selectedAccountId)
      setRunResult(null)
      setReloadVersion(value => value + 1)
      toast(tr('resetDone'), 'success')
    } catch (error) {
      toast(error instanceof Error ? error.message : tr('resetFailed'), 'error')
    } finally {
      setResettingAccount(false)
    }
  }

  const formatDate = (value?: string | null) => day(value)
  const valueOrDash = (value: number | null | undefined) => value == null ? tr('unavailable') : formatMoney(value, locale)

  const renderPositionRows = (rows: LeftSideExperimentPosition[], closed: boolean) => rows.map(position => (
    <tr key={position.id} className="border-b border-border/50 last:border-0">
      <td className="whitespace-nowrap py-3 pr-3">
        <div className="font-medium">{position.name || position.symbol}</div>
        <div className="text-xs text-muted-foreground">{position.symbol}</div>
      </td>
      <td className="whitespace-nowrap px-3 py-3 text-right">{position.quantity.toLocaleString(locale)}</td>
      <td className="whitespace-nowrap px-3 py-3 text-right">
        {formatDate(position.opened_at)}<div className="text-xs text-muted-foreground">{formatMoney(position.entry_price, locale)}</div>
      </td>
      {closed ? (
        <>
          <td className="whitespace-nowrap px-3 py-3 text-right">
            {formatDate(position.closed_at)}<div className="text-xs text-muted-foreground">{position.exit_price == null ? '—' : formatMoney(position.exit_price, locale)}</div>
          </td>
          <td className="whitespace-nowrap px-3 py-3 text-right"><Pnl value={position.realized_pnl} locale={locale} /></td>
        </>
      ) : (
        <>
          <td className="whitespace-nowrap px-3 py-3 text-right">
            {position.mark_price == null ? '—' : formatMoney(position.mark_price, locale)}
            <div className="text-xs text-muted-foreground">{formatDate(position.mark_date)}</div>
          </td>
          <td className="whitespace-nowrap px-3 py-3 text-right">{formatMoney(position.take_profit_price, locale)}</td>
          <td className="whitespace-nowrap px-3 py-3 text-right">{position.holding_days}</td>
          <td className="whitespace-nowrap px-3 py-3 text-right"><Pnl value={position.unrealized_pnl} locale={locale} /></td>
        </>
      )}
    </tr>
  ))

  const renderTradeRows = (rows: LeftSideExperimentTrade[]) => rows.map(trade => (
    <tr key={trade.id} className="border-b border-border/50 last:border-0">
      <td className="whitespace-nowrap py-3 pr-3">
        <div className="font-medium">{trade.symbol}</div>
      </td>
      <td className="whitespace-nowrap px-3 py-3">{trade.side === 'buy' ? tr('buy') : tr('sell')}</td>
      <td className="whitespace-nowrap px-3 py-3 text-right">{formatDate(trade.quote_time || trade.created_at)}</td>
      <td className="whitespace-nowrap px-3 py-3 text-right">{trade.quantity.toLocaleString(locale)}</td>
      <td className="whitespace-nowrap px-3 py-3 text-right">{formatMoney(trade.price, locale)}</td>
      <td className="whitespace-nowrap px-3 py-3 text-right">{formatMoney(trade.fees, locale)}</td>
      <td className="min-w-48 px-3 py-3 text-muted-foreground">{trade.reason}</td>
    </tr>
  ))

  const currentRows = historyView === 'open' ? openPositions : historyView === 'closed' ? closedPositions : []
  const tradeRows = selectedDetail?.trades || []
  const drawdown = selectedDetail?.valuation
  const drawdownDetail = drawdown?.max_drawdown_pct == null
    ? tr('drawdownNeedsSnapshots')
    : `${tr('drawdownSnapshotRange', {
      count: drawdown.drawdown_snapshot_count,
      from: day(drawdown.drawdown_from),
      to: day(drawdown.drawdown_as_of),
    })}${drawdown.drawdown_incomplete_count > 0 ? ` · ${tr('drawdownIncompleteHint', { count: drawdown.drawdown_incomplete_count })}` : ''}`

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 rounded-2xl border border-border/60 bg-card/70 p-3 md:flex-row md:items-center md:justify-between">
        <div className="flex min-w-0 flex-col gap-2 sm:flex-row sm:items-center">
          <span className="shrink-0 text-xs text-muted-foreground">{tr('account')}</span>
          <Select value={selectedAccountId || 'none'} onValueChange={value => setSelectedAccountId(value === 'none' ? '' : value)}>
            <SelectTrigger aria-label={tr('account')} className="h-9 w-full sm:w-[250px]">
              <SelectValue placeholder={tr('chooseAccount')} />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="none">{tr('chooseAccount')}</SelectItem>
              {accounts.map(account => <SelectItem key={account.id} value={account.id}>{account.name}</SelectItem>)}
            </SelectContent>
          </Select>
          <Button variant="outline" size="sm" className="h-9 shrink-0" onClick={() => setAccountDialogOpen(true)}>
            <Plus className="mr-1 h-4 w-4" />{tr('createAccount')}
          </Button>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {selectedAccount && <span className={`mr-1 rounded-full px-2.5 py-1 text-xs ${selectedAccount.status === 'active' ? 'bg-success/10 text-success' : 'bg-muted text-muted-foreground'}`}>
            {selectedAccount.status === 'active' ? tr('active') : tr('paused')}
          </span>}
          <Button aria-label={tr('notifications')} variant="outline" size="sm" className="h-9 rounded-xl px-3 sm:px-4" onClick={() => void openNotifications()} disabled={!selectedAccountId}>
            <Bell className="h-4 w-4 sm:mr-2" /><span className="hidden sm:inline">{tr('notifications')}</span>
          </Button>
          <Button variant="outline" size="sm" className="h-9 rounded-xl px-3 sm:px-4" onClick={() => void runSimulation()} disabled={!canRun}>
            <Play className="h-4 w-4 sm:mr-2" /><span>{running ? tr('scanning') : tr('scanNow')}</span>
          </Button>
          <Button aria-label={tr('refresh')} variant="outline" size="sm" className="h-9 rounded-xl px-3 sm:px-4" onClick={refresh} disabled={loadingIndex || loadingDetail || resettingAccount}>
            <RefreshCw className={`h-4 w-4 sm:mr-2 ${loadingIndex || loadingDetail ? 'animate-spin' : ''}`} /><span className="hidden sm:inline">{tr('refresh')}</span>
          </Button>
          <Button aria-label={selectedAccount?.status === 'active' ? tr('pause') : tr('resume')} variant="outline" size="sm" className="h-9 rounded-xl px-3 sm:px-4" onClick={() => void changeAccountStatus()} disabled={!selectedAccount || savingStatus || resettingAccount || running}>
            {selectedAccount?.status === 'active' ? <Power className="h-4 w-4 sm:mr-2" /> : <Play className="h-4 w-4 sm:mr-2" />}
            <span className="hidden sm:inline">{selectedAccount?.status === 'active' ? tr('pause') : tr('resume')}</span>
          </Button>
          <Button aria-label={tr('reset')} variant="outline" size="sm" className="h-9 rounded-xl px-3 sm:px-4 text-destructive hover:text-destructive" onClick={() => void resetSimulation()} disabled={!selectedAccount || resettingAccount || running}>
            <RotateCcw className={`h-4 w-4 sm:mr-2 ${resettingAccount ? 'animate-spin' : ''}`} /><span className="hidden sm:inline">{resettingAccount ? tr('resetting') : tr('reset')}</span>
          </Button>
        </div>
      </div>

      {loadingIndex && !accounts.length ? (
        <div className="card flex min-h-40 items-center justify-center text-sm text-muted-foreground">{tr('loading')}</div>
      ) : !selectedAccount ? (
        <div className="card flex min-h-64 flex-col items-center justify-center gap-3 p-6 text-center">
          <Wallet className="h-8 w-8 text-muted-foreground" />
          <div className="text-base font-semibold">{tr('noAccount')}</div>
          <p className="max-w-md text-sm text-muted-foreground">{tr('noAccountHint')}</p>
          <Button onClick={() => setAccountDialogOpen(true)}><Plus className="mr-1 h-4 w-4" />{tr('createAccount')}</Button>
        </div>
      ) : (
        <>
          <section className="flex flex-col gap-3 rounded-2xl border border-border/60 bg-muted/20 p-3 md:flex-row md:items-center md:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-muted-foreground">{tr('tradingMarket')}</span>
              <span className="rounded-full bg-primary px-3 py-1.5 text-xs font-medium text-primary-foreground">{tr('aShareAllocation')}</span>
              <span className="text-xs text-muted-foreground">{tr('independentAccountHint')}</span>
            </div>
            <Button variant="outline" size="sm" className="h-9 self-start md:self-auto" onClick={openAccountSettings} disabled={!selectedAccount || savingSettings}>
              <SlidersHorizontal className="mr-2 h-4 w-4" />{tr('capitalSettings')}
            </Button>
          </section>

          <div className="grid grid-cols-2 gap-3 xl:grid-cols-5">
            <MetricCard
              label={tr('totalAssets')}
              value={valueOrDash(selectedDetail?.valuation.total_equity)}
              detail={selectedDetail?.valuation.valuation_complete
                ? `${tr('startingCapitalMetric')} ${formatMoney(selectedAccount.starting_cash, locale)} · ${tr('marketValue')} ${formatMoney(selectedDetail.valuation.market_value, locale)}`
                : tr('valuationIncomplete')}
              icon={Wallet}
            />
            <MetricCard
              label={tr('totalReturn')}
              value={formatPnl(selectedDetail?.valuation.total_pnl, locale)}
              detail={selectedDetail?.valuation.total_pnl == null
                ? tr('unavailable')
                : `${tr('returnRate')} ${selectedAccount.starting_cash > 0 ? ((selectedDetail.valuation.total_pnl / selectedAccount.starting_cash) * 100).toFixed(2) : '—'}%`}
              tone={selectedDetail?.valuation.total_pnl == null ? 'text-muted-foreground' : marketSignTextClass(selectedDetail.valuation.total_pnl)}
              icon={TrendingUp}
            />
            <MetricCard
              label={tr('winRate')}
              value={winRate == null ? tr('unavailable') : `${winRate.toFixed(1)}%`}
              detail={closedWithPnl.length ? tr('closedWinCount', { wins: winningPositions, total: closedWithPnl.length }) : tr('noClosedTrades')}
              tone={winRate == null ? 'text-muted-foreground' : undefined}
              icon={Trophy}
            />
            <MetricCard
              label={tr('maxDrawdown')}
              value={drawdown?.max_drawdown_pct == null ? tr('unavailable') : `${drawdown.max_drawdown_pct.toFixed(2)}%`}
              detail={drawdownDetail}
              tone={drawdown?.max_drawdown_pct == null ? 'text-muted-foreground' : 'text-destructive'}
              icon={BarChart3}
            />
            <MetricCard
              label={tr('buyingPower')}
              value={formatMoney(selectedAccount.cash, locale)}
              detail={tr('openPositionCount', { count: selectedAccount.open_positions })}
              icon={CreditCard}
            />
          </div>

          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-border/60 bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1.5"><CalendarClock className="h-3.5 w-3.5" />{tr('cnDailySimulation')}</span>
            <span>{selectedAccount.last_simulated_date ? tr('lastProcessed', { date: day(selectedAccount.last_simulated_date) }) : tr('notRunYet')}</span>
            <span>{selectedDetail?.valuation.latest_complete_date ? tr('valuationAsOf', { date: day(selectedDetail.valuation.as_of || selectedDetail.valuation.latest_complete_date) }) : tr('notRunYet')}</span>
            {selectedDetail && <span className={selectedDetail.valuation.valuation_complete ? 'text-success' : 'text-warning'}>{selectedDetail.valuation.valuation_complete ? tr('valuationComplete') : tr('valuationIncomplete')}</span>}
          </div>

          {selectedDetail?.valuation.missing_symbols.length ? (
            <div className="flex items-start gap-2 rounded-xl border border-warning/30 bg-warning/5 px-3 py-2 text-sm text-warning">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <span>{tr('missingValuation', { symbols: selectedDetail.valuation.missing_symbols.join('、') })}</span>
            </div>
          ) : null}

          <section className="card space-y-3 p-3 md:p-4">
            <div>
              <h2 className="text-sm font-semibold">{tr('automaticRulesTitle')}</h2>
              <p className="mt-1 text-xs text-muted-foreground">{tr('automaticRulesSummary')}</p>
            </div>
            <div className="flex flex-wrap gap-2 text-xs">
              <span className="rounded-full bg-muted px-2.5 py-1">{tr('automaticScoreRule')}</span>
              <span className="rounded-full bg-muted px-2.5 py-1">{tr('automaticOrderRule')}</span>
              <span className="rounded-full bg-muted px-2.5 py-1">{tr('automaticTakeProfitRule')}</span>
              <span className="rounded-full bg-muted px-2.5 py-1">{tr('automaticAddRule')}</span>
            </div>
            <p className="text-xs text-muted-foreground">{tr('automaticRiskBoundary')}</p>
          </section>

          {runResult && (
            <section className={`card space-y-2 border p-3 md:p-4 ${runResult.replay_complete ? 'border-success/20' : 'border-warning/30'}`}>
              <h2 className="text-sm font-semibold">{tr('runResult')}</h2>
              {runResult.processed_from && runResult.processed_to
                ? <p className="text-sm">{tr('processingRange', { from: runResult.processed_from, to: runResult.processed_to })}</p>
                : <p className="text-sm text-muted-foreground">{runResult.data_errors.length ? tr('noProcessedDays') : tr('noNewDays')}</p>}
              <p className="text-sm">{tr('tradeCounts', { buys: runResult.buys_created, sells: runResult.sells_created })}</p>
              {runResult.signal_summary && (
                <p className="text-sm text-muted-foreground">
                  {tr('automaticCandidateSummary', {
                    scanned: runResult.signal_summary.scored_candidates,
                    qualified: runResult.signal_summary.score_qualified_candidates,
                    riskPassed: runResult.signal_summary.risk_qualified_candidates,
                    riskBlocked: runResult.signal_summary.risk_blocked_candidates,
                  })}
                </p>
              )}
              {runResult.skipped.length > 0 && (
                <div className="space-y-1 text-xs text-muted-foreground">
                  <div className="font-medium text-foreground">{tr('skippedSignals')}</div>
                  {runResult.skipped.map((item, index) => <div key={`${item.symbol}-${index}`}>{item.symbol} · {item.reason}</div>)}
                </div>
              )}
              {runResult.data_errors.length > 0 && (
                <div className="space-y-1 text-xs text-warning">
                  <div className="font-medium">{tr('dataIssues')}</div>
                  {runResult.data_errors.map((item, index) => <div key={`${item.symbol}-${index}`}>{item.symbol} · {item.reason}</div>)}
                </div>
              )}
            </section>
          )}

          <section className="card overflow-hidden">
            <div className="flex gap-1 border-b border-border px-3 pt-3 md:px-4">
              {([
                ['open', tr('positionsTab', { count: openPositions.length })],
                ['closed', tr('closedTab')],
                ['trades', tr('tradesTab')],
              ] as Array<[HistoryView, string]>).map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  aria-current={historyView === value ? 'page' : undefined}
                  onClick={() => setHistoryView(value)}
                  className={`rounded-t-lg border-b-2 px-3 py-2 text-sm ${historyView === value ? 'border-primary font-medium text-foreground' : 'border-transparent text-muted-foreground hover:text-foreground'}`}
                >{label}</button>
              ))}
            </div>
            {historyView === 'trades' ? (
              tradeRows.length ? (
                <div className="overflow-x-auto scrollbar p-3 md:p-4">
                  <table className="min-w-[760px] w-full text-sm">
                    <thead><tr className="border-b border-border text-xs text-muted-foreground">
                      <th className="py-2 pr-3 text-left">{tr('planStock')}</th><th className="px-3 py-2 text-left">{tr('side')}</th><th className="px-3 py-2 text-right">{tr('date')}</th><th className="px-3 py-2 text-right">{tr('quantity')}</th><th className="px-3 py-2 text-right">{tr('price')}</th><th className="px-3 py-2 text-right">{tr('fees')}</th><th className="px-3 py-2 text-left">{tr('reason')}</th>
                    </tr></thead>
                    <tbody>{renderTradeRows(tradeRows)}</tbody>
                  </table>
                </div>
              ) : <div className="p-8 text-center text-sm text-muted-foreground">{tr('noTrades')}</div>
            ) : currentRows.length ? (
              <div className="overflow-x-auto scrollbar p-3 md:p-4">
                <table className="min-w-[760px] w-full text-sm">
                  <thead><tr className="border-b border-border text-xs text-muted-foreground">
                    <th className="py-2 pr-3 text-left">{tr('planStock')}</th><th className="px-3 py-2 text-right">{tr('quantity')}</th><th className="px-3 py-2 text-right">{tr('entryDatePrice')}</th>
                    {historyView === 'open'
                      ? <><th className="px-3 py-2 text-right">{tr('markDatePrice')}</th><th className="px-3 py-2 text-right">{tr('targetPrice')}</th><th className="px-3 py-2 text-right">{tr('holdingDays')}</th><th className="px-3 py-2 text-right">{tr('pnl')}</th></>
                      : <><th className="px-3 py-2 text-right">{tr('exitDatePrice')}</th><th className="px-3 py-2 text-right">{tr('pnl')}</th></>}
                  </tr></thead>
                  <tbody>{renderPositionRows(currentRows, historyView === 'closed')}</tbody>
                </table>
              </div>
            ) : <div className="p-8 text-center text-sm text-muted-foreground">{historyView === 'open' ? tr('noPositions') : tr('noClosedPositions')}</div>}
          </section>
        </>
      )}

      {loadingDetail && selectedAccount && <div className="text-center text-xs text-muted-foreground">{tr('loading')}</div>}

      <Dialog open={accountDialogOpen} onOpenChange={open => { if (!creatingAccount) setAccountDialogOpen(open) }}>
        <DialogContent className="max-h-[90vh] overflow-y-auto scrollbar sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{tr('createAccount')}</DialogTitle>
            <DialogDescription>{tr('feeHint')}</DialogDescription>
          </DialogHeader>
          <form className="space-y-4" onSubmit={event => void createAccount(event)}>
            <div className="grid gap-3 sm:grid-cols-2">
              {([
                ['name', tr('accountName'), 'text'],
                ['startingCash', tr('startingCash'), 'number'],
                ['commissionRate', tr('commissionRate'), 'number'],
                ['minimumCommission', tr('minimumCommission'), 'number'],
                ['stampTaxRate', tr('stampTaxRate'), 'number'],
                ['transferFeeRate', tr('transferFeeRate'), 'number'],
              ] as Array<[keyof AccountForm, string, 'text' | 'number']>).map(([field, label, type]) => (
                <label key={field} className="space-y-1.5 text-sm">
                  <span className="text-muted-foreground">{label}</span>
                  <Input
                    type={type}
                    min={type === 'number' ? 0 : undefined}
                    step={type === 'number' ? 'any' : undefined}
                    required={field !== 'name'}
                    value={form[field]}
                    onChange={event => setForm(current => ({ ...current, [field]: event.target.value }))}
                  />
                </label>
              ))}
            </div>
            <p className="rounded-lg bg-muted/50 p-3 text-xs text-muted-foreground">{tr('accountRules')}</p>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setAccountDialogOpen(false)} disabled={creatingAccount}>{tr('cancel')}</Button>
              <Button type="submit" disabled={creatingAccount}>{creatingAccount ? tr('running') : tr('saveAccount')}</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={settingsDialogOpen} onOpenChange={open => { if (!savingSettings) setSettingsDialogOpen(open) }}>
        <DialogContent className="max-h-[90vh] overflow-y-auto scrollbar sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{tr('capitalSettings')}</DialogTitle>
            <DialogDescription>{tr('capitalSettingsHint')}</DialogDescription>
          </DialogHeader>
          <form className="space-y-4" onSubmit={event => void saveAccountSettings(event)}>
            <div className="grid gap-3 sm:grid-cols-2">
              {([
                ['startingCash', tr('startingCash')],
                ['commissionRate', tr('commissionRate')],
                ['minimumCommission', tr('minimumCommission')],
                ['stampTaxRate', tr('stampTaxRate')],
                ['transferFeeRate', tr('transferFeeRate')],
              ] as Array<[keyof AccountSettingsForm, string]>).map(([field, label]) => (
                <label key={field} className="space-y-1.5 text-sm">
                  <span className="text-muted-foreground">{label}</span>
                  <Input
                    type="number"
                    min={field === 'startingCash' ? 0.01 : 0}
                    step="any"
                    required
                    value={settingsForm[field]}
                    onChange={event => setSettingsForm(current => ({ ...current, [field]: event.target.value }))}
                  />
                </label>
              ))}
            </div>
            <p className="rounded-lg bg-muted/50 p-3 text-xs text-muted-foreground">{tr('capitalSettingsCashFlowHint')}</p>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setSettingsDialogOpen(false)} disabled={savingSettings}>{tr('cancel')}</Button>
              <Button type="submit" disabled={savingSettings}>{savingSettings ? tr('running') : tr('saveSettings')}</Button>
            </div>
          </form>
        </DialogContent>
      </Dialog>

      <Dialog open={notificationsOpen} onOpenChange={open => { if (!savingNotifications && !testingNotification) setNotificationsOpen(open) }}>
        <DialogContent className="max-h-[90vh] overflow-y-auto scrollbar sm:max-w-lg">
          <DialogHeader>
            <DialogTitle>{tr('notifications')}</DialogTitle>
            <DialogDescription>{tr('notificationSettingsHint')}</DialogDescription>
          </DialogHeader>
          <div className="space-y-5">
            <div className="flex items-center justify-between gap-4">
              <div>
                <div className="text-sm font-medium">{tr('enableNotifications')}</div>
                <div className="text-xs text-muted-foreground">{tr('enableNotificationsHint')}</div>
              </div>
              <Switch aria-label={tr('enableNotifications')} checked={notificationsEnabled} onCheckedChange={setNotificationsEnabled} />
            </div>
            {notificationsEnabled && (
              <div className="space-y-2">
                <div className="text-sm font-medium">{tr('notificationChannels')}</div>
                {notificationChannels.length ? (
                  <div className="flex flex-wrap gap-2">
                    {notificationChannels.map(channel => (
                      <button
                        key={channel.id}
                        type="button"
                        aria-pressed={selectedNotificationChannelIds.has(channel.id)}
                        onClick={() => toggleNotificationChannel(channel.id)}
                        className={`rounded-lg px-2.5 py-1.5 text-xs transition-colors ${selectedNotificationChannelIds.has(channel.id) ? 'bg-primary/10 text-primary ring-1 ring-primary/20' : 'bg-muted/60 text-muted-foreground hover:text-foreground'}`}
                      >{channel.name}{channel.is_default && selectedNotificationChannelIds.size === 0 ? ` · ${tr('defaultChannel')}` : ''}</button>
                    ))}
                  </div>
                ) : <p className="text-xs text-muted-foreground">{tr('noNotificationChannels')}</p>}
                {selectedNotificationChannelIds.size === 0 && notificationChannels.length > 0 && <p className="text-xs text-muted-foreground">{tr('defaultChannelHint')}</p>}
              </div>
            )}
            <div className="flex flex-wrap justify-end gap-2 pt-1">
              <Button variant="outline" size="sm" onClick={() => void sendTestNotification()} disabled={!notificationsEnabled || testingNotification || notificationChannels.length === 0}>
                {testingNotification ? tr('sendingNotification') : tr('testNotification')}
              </Button>
              <Button size="sm" onClick={() => void saveNotifications()} disabled={savingNotifications || testingNotification}>
                {savingNotifications ? tr('savingNotifications') : tr('saveNotifications')}
              </Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
