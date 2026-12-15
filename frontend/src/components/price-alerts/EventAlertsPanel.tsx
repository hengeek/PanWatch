import { useEffect, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { BellRing, CalendarClock, ExternalLink, History, Plus, RefreshCw, Trash2 } from 'lucide-react'
import { fetchAPI, type NotifyChannel } from '@panwatch/api'
import { Button } from '@panwatch/base-ui/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@panwatch/base-ui/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@panwatch/base-ui/components/ui/select'
import { useToast } from '@panwatch/base-ui/components/ui/toast'
import { useConfirm } from '@panwatch/base-ui/components/ui/confirm-dialog'
import { getCurrentLocale } from '@/i18n'

const EVENT_TYPES = ['earnings_forecast', 'institution_survey', 'holder_trade', 'buyback', 'pledge', 'ipo'] as const
const IMPORTANCE_LEVELS = [0, 1, 2, 3] as const

interface StockItem {
  id: number
  symbol: string
  name: string
  market: string
}

interface EventRule {
  id: number
  name: string
  enabled: boolean
  scope: 'all_watchlist' | 'symbols'
  symbols: string[]
  event_types: string[]
  min_importance: number
  notify_channel_ids: number[]
  cooldown_minutes: number
  max_triggers_per_day: number
  expire_at: string | null
  last_trigger_at: string | null
  trigger_count_today: number
  created_at: string | null
  updated_at: string | null
}

interface EventDelivery {
  id: number
  event_id: string
  channel_id: number | null
  status: string
  attempts: number
  max_attempts: number
  next_attempt_at: string | null
  delivered_at: string | null
  error_code: string
}

interface EventHit {
  id: number
  rule_id: number
  event_id: number
  created_at: string
  trigger_snapshot: Record<string, unknown>
  notify_success: boolean
  notify_error: string
  event: {
    id: number
    source: string
    external_id: string
    event_type: string
    symbol: string
    name: string
    title: string
    summary: string
    event_date: string | null
    notice_date: string | null
    importance: number
    url: string
  } | null
  deliveries: EventDelivery[]
}

interface Health {
  rule_count: number
  hit_count: number
  delivery_counts: Record<string, number>
  latest_hit_at: string | null
}

interface FormState {
  name: string
  enabled: boolean
  scope: 'all_watchlist' | 'symbols'
  symbols: string[]
  event_types: string[]
  min_importance: number
  notify_channel_ids: number[]
  cooldown_minutes: number
  max_triggers_per_day: number
  expire_at: string
}

const DEFAULT_FORM: FormState = {
  name: '',
  enabled: true,
  scope: 'all_watchlist',
  symbols: [],
  event_types: ['earnings_forecast', 'holder_trade', 'buyback', 'pledge'],
  min_importance: 1,
  notify_channel_ids: [],
  cooldown_minutes: 60,
  max_triggers_per_day: 5,
  expire_at: '',
}

function fmt(iso?: string | null): string {
  if (!iso) return '--'
  const d = new Date(iso)
  if (isNaN(d.getTime())) return '--'
  return d.toLocaleString(getCurrentLocale(), { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })
}

function toLocalInput(iso?: string | null): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (isNaN(d.getTime())) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function toIso(value: string): string | null {
  if (!value) return null
  const d = new Date(value)
  return isNaN(d.getTime()) ? null : d.toISOString()
}

interface Props {
  channels: NotifyChannel[]
  stocks: StockItem[]
}

export default function EventAlertsPanel({ channels, stocks }: Props) {
  const { t } = useTranslation('configuration')
  const alertT = (key: string, options?: Record<string, unknown>) =>
    (t as unknown as (translationKey: string, interpolation?: Record<string, unknown>) => string)(
      `priceAlerts.eventsPanel.${key}`,
      options,
    )
  const { toast } = useToast()
  const confirmAction = useConfirm()

  const [loading, setLoading] = useState(true)
  const [rules, setRules] = useState<EventRule[]>([])
  const [recentHits, setRecentHits] = useState<EventHit[]>([])
  const [health, setHealth] = useState<Health | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [form, setForm] = useState<FormState>(DEFAULT_FORM)
  const [saving, setSaving] = useState(false)
  const [hitsOpen, setHitsOpen] = useState(false)
  const [hitRule, setHitRule] = useState<EventRule | null>(null)
  const [hits, setHits] = useState<EventHit[]>([])
  const [retryingId, setRetryingId] = useState<number | null>(null)

  const cnStocks = useMemo(() => stocks.filter(s => s.market === 'CN'), [stocks])

  const load = async () => {
    setLoading(true)
    try {
      const [ruleData, hitData, healthData] = await Promise.all([
        fetchAPI<EventRule[]>('/event-alerts'),
        fetchAPI<EventHit[]>('/event-alerts/hits/recent?limit=20'),
        fetchAPI<Health>('/event-alerts/health'),
      ])
      setRules(ruleData || [])
      setRecentHits(hitData || [])
      setHealth(healthData)
    } catch (e) {
      toast(e instanceof Error ? e.message : alertT('messages.loadFailed'), 'error')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    load()
  }, [])

  const openCreate = () => {
    setEditingId(null)
    setForm({ ...DEFAULT_FORM, symbols: [], event_types: [...DEFAULT_FORM.event_types] })
    setFormOpen(true)
  }

  const openEdit = (rule: EventRule) => {
    setEditingId(rule.id)
    setForm({
      name: rule.name || '',
      enabled: rule.enabled,
      scope: rule.scope,
      symbols: [...(rule.symbols || [])],
      event_types: [...(rule.event_types || [])],
      min_importance: rule.min_importance ?? 1,
      notify_channel_ids: [...(rule.notify_channel_ids || [])],
      cooldown_minutes: rule.cooldown_minutes ?? 60,
      max_triggers_per_day: rule.max_triggers_per_day ?? 5,
      expire_at: toLocalInput(rule.expire_at),
    })
    setFormOpen(true)
  }

  const submit = async () => {
    if (!form.event_types.length) {
      toast(alertT('messages.selectEventType'), 'error')
      return
    }
    if (form.scope === 'symbols' && !form.symbols.length) {
      toast(alertT('messages.selectSymbol'), 'error')
      return
    }
    const payload = {
      name: form.name,
      enabled: form.enabled,
      scope: form.scope,
      symbols: form.scope === 'symbols' ? form.symbols : [],
      event_types: form.event_types,
      min_importance: form.min_importance,
      notify_channel_ids: form.notify_channel_ids,
      cooldown_minutes: form.cooldown_minutes,
      max_triggers_per_day: form.max_triggers_per_day,
      expire_at: toIso(form.expire_at),
    }
    setSaving(true)
    try {
      if (editingId) {
        await fetchAPI(`/event-alerts/${editingId}`, { method: 'PUT', body: JSON.stringify(payload) })
      } else {
        await fetchAPI('/event-alerts', { method: 'POST', body: JSON.stringify(payload) })
      }
      setFormOpen(false)
      await load()
      toast(alertT('messages.saved'), 'success')
    } catch (e) {
      toast(e instanceof Error ? e.message : alertT('messages.saveFailed'), 'error')
    } finally {
      setSaving(false)
    }
  }

  const toggleRule = async (rule: EventRule) => {
    try {
      await fetchAPI(`/event-alerts/${rule.id}/toggle`, {
        method: 'POST',
        body: JSON.stringify({ enabled: !rule.enabled }),
      })
      await load()
    } catch (e) {
      toast(e instanceof Error ? e.message : alertT('messages.toggleFailed'), 'error')
    }
  }

  const removeRule = async (rule: EventRule) => {
    if (!(await confirmAction(alertT('messages.deleteConfirm', { name: rule.name }), { destructive: true }))) return
    try {
      await fetchAPI(`/event-alerts/${rule.id}`, { method: 'DELETE' })
      await load()
      toast(alertT('messages.deleted'), 'success')
    } catch (e) {
      toast(e instanceof Error ? e.message : alertT('messages.deleteFailed'), 'error')
    }
  }

  const openHits = async (rule: EventRule) => {
    setHitRule(rule)
    setHitsOpen(true)
    try {
      const data = await fetchAPI<EventHit[]>(`/event-alerts/${rule.id}/hits?limit=50`)
      setHits(data || [])
    } catch (e) {
      toast(e instanceof Error ? e.message : alertT('messages.hitsFailed'), 'error')
      setHits([])
    }
  }

  const retryDelivery = async (delivery: EventDelivery) => {
    setHitsOpen(false)
    const confirmed = await confirmAction(alertT('messages.retryConfirm'))
    setHitsOpen(true)
    if (!confirmed) return
    setRetryingId(delivery.id)
    try {
      await fetchAPI(`/event-alerts/deliveries/${delivery.id}/retry`, { method: 'POST' })
      if (hitRule) await openHits(hitRule)
      await load()
      toast(alertT('messages.retryQueued'), 'success')
    } catch (e) {
      toast(e instanceof Error ? e.message : alertT('messages.retryFailed'), 'error')
    } finally {
      setRetryingId(null)
    }
  }

  const typeLabel = (type: string) => alertT(`types.${type}`, { defaultValue: type })
  const scopeLabel = (rule: EventRule) =>
    rule.scope === 'all_watchlist'
      ? alertT('scope.allWatchlist')
      : alertT('scope.symbols', { count: rule.symbols.length })

  const toggleArrayValue = <T,>(values: T[], value: T): T[] =>
    values.includes(value) ? values.filter(item => item !== value) : [...values, value]

  const renderHit = (hit: EventHit) => (
    <div key={hit.id} className="rounded border border-border/40 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 flex-wrap min-w-0">
          <span className="text-[11px] px-2 py-0.5 rounded bg-accent/50 text-muted-foreground">{typeLabel(hit.event?.event_type || '')}</span>
          {hit.event && <span className="text-[12px] font-medium">{hit.event.symbol} {hit.event.name}</span>}
          <span className="text-[11px] text-muted-foreground">{fmt(hit.created_at)}</span>
        </div>
        <span className={`text-[11px] ${hit.notify_success ? 'text-emerald-500' : 'text-amber-600 dark:text-amber-400'}`}>
          {hit.notify_success ? alertT('notifySuccess') : alertT('notifyPending', { error: hit.notify_error || '--' })}
        </span>
      </div>
      {hit.event && <>
        <div className="mt-2 text-[13px]">{hit.event.title}</div>
        {hit.event.summary && <div className="mt-1 text-[12px] text-muted-foreground break-words">{hit.event.summary}</div>}
        <div className="mt-1 text-[11px] text-muted-foreground">
          {alertT('dates', { event: hit.event.event_date || '--', notice: hit.event.notice_date || '--' })}
          {hit.event.url && <a className="ml-2 inline-flex items-center gap-1 text-primary" href={hit.event.url} target="_blank" rel="noreferrer">{alertT('sourceLink')}<ExternalLink className="w-3 h-3" /></a>}
        </div>
      </>}
      {(hit.deliveries || []).map(delivery => (
        <div key={delivery.id} className="mt-2 rounded bg-accent/20 p-2 text-xs space-y-1 break-words">
          <p>{alertT('channel', { id: delivery.channel_id ?? '--' })} · {alertT(`deliveryStates.${delivery.status}`, { defaultValue: delivery.status })} · {alertT('attempts', { count: delivery.attempts, max: delivery.max_attempts })}</p>
          <p className="font-mono">{delivery.event_id}</p>
          {delivery.error_code && <p className="text-amber-600 dark:text-amber-400">{alertT(`errors.${delivery.error_code}`, { defaultValue: delivery.error_code })}</p>}
          {delivery.next_attempt_at && <p>{alertT('nextRetry', { time: fmt(delivery.next_attempt_at) })}</p>}
          {delivery.delivered_at && <p>{alertT('acceptedAt', { time: fmt(delivery.delivered_at) })}</p>}
          {['retry', 'failed', 'blocked'].includes(delivery.status) && delivery.channel_id !== null && (
            <Button variant="secondary" size="sm" disabled={retryingId !== null} onClick={() => retryDelivery(delivery)}>{alertT('retry')}</Button>
          )}
        </div>
      ))}
    </div>
  )

  return (
    <div>
      <div className="card p-4 mb-4 flex items-center justify-between gap-2">
        <div className="text-[12px] text-muted-foreground">
          {alertT('ruleCount', { count: rules.length })}{health ? ` · ${alertT('hitCount', { count: health.hit_count })}` : ''}
        </div>
        <div className="flex items-center gap-2">
          <Button variant="secondary" size="sm" className="h-8" onClick={load} disabled={loading}>
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            {alertT('refresh')}
          </Button>
          <Button size="sm" className="h-8" onClick={openCreate}>
            <Plus className="w-3.5 h-3.5" />
            {alertT('create')}
          </Button>
        </div>
      </div>

      <section className="card p-4 mb-4 space-y-2" aria-label={alertT('health.title')}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">{alertT('health.title')}</h2>
          {health?.latest_hit_at && <span className="text-[11px] text-muted-foreground">{alertT('health.latestHit', { time: fmt(health.latest_hit_at) })}</span>}
        </div>
        {health ? (
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs" aria-label={alertT('health.deliveryTitle')}>
            {['pending', 'sending', 'retry', 'failed', 'blocked', 'delivered'].map(status => (
              <span key={status}>{alertT(`deliveryStates.${status}`)}: {health.delivery_counts[status] || 0}</span>
            ))}
          </div>
        ) : <p className="text-xs text-muted-foreground">{alertT('health.unavailable')}</p>}
        <p className="text-xs text-muted-foreground">{alertT('health.boundary')}</p>
      </section>

      {loading ? (
        <div className="flex items-center justify-center py-16"><span className="w-5 h-5 border-2 border-primary/30 border-t-primary rounded-full animate-spin" /></div>
      ) : rules.length === 0 ? (
        <div className="card p-8 text-center">
          <BellRing className="w-6 h-6 mx-auto text-muted-foreground" />
          <div className="mt-2 text-[14px] text-foreground">{alertT('emptyTitle')}</div>
          <div className="mt-1 text-[12px] text-muted-foreground">{alertT('emptyDescription')}</div>
        </div>
      ) : (
        <div className="space-y-3">
          {rules.map(rule => (
            <div key={rule.id} className="card p-4">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-[14px] font-semibold">{rule.name}</span>
                    <span className="text-[11px] px-2 py-0.5 rounded bg-accent/50 text-muted-foreground">{scopeLabel(rule)}</span>
                    <span className={`text-[11px] px-2 py-0.5 rounded ${rule.enabled ? 'bg-emerald-500/15 text-emerald-500' : 'bg-muted text-muted-foreground'}`}>
                      {rule.enabled ? alertT('enabled') : alertT('paused')}
                    </span>
                  </div>
                  <div className="mt-2 text-[12px] text-muted-foreground flex flex-wrap gap-1.5">
                    {(rule.event_types || []).map(type => (
                      <span key={type} className="px-1.5 py-0.5 rounded bg-accent/40">{typeLabel(type)}</span>
                    ))}
                  </div>
                  <div className="mt-1 text-[11px] text-muted-foreground/80">
                    {alertT(`importance.${rule.min_importance}`, { defaultValue: String(rule.min_importance) })} · {alertT('cooldown', { minutes: rule.cooldown_minutes })} · {alertT('dailyLimit', { count: rule.max_triggers_per_day })} · {alertT('lastTrigger', { time: fmt(rule.last_trigger_at) })}
                  </div>
                  {rule.expire_at && <div className="mt-1 text-[11px] text-muted-foreground/80">{alertT('expiresAt', { time: fmt(rule.expire_at) })}</div>}
                </div>
                <div className="hidden md:flex items-center gap-1.5 shrink-0">
                  <Button variant="secondary" size="sm" className="h-8 px-2.5" onClick={() => openHits(rule)} aria-label={alertT('hits.title')}><History className="w-3.5 h-3.5" /></Button>
                  <Button variant="secondary" size="sm" className="h-8 px-2.5" onClick={() => openEdit(rule)}>{alertT('edit')}</Button>
                  <Button variant={rule.enabled ? 'destructive' : 'default'} size="sm" className="h-8 px-2.5" onClick={() => toggleRule(rule)}>{rule.enabled ? alertT('disable') : alertT('enable')}</Button>
                  <Button variant="secondary" size="sm" className="h-8 px-2.5" onClick={() => removeRule(rule)}><Trash2 className="w-3.5 h-3.5" /></Button>
                </div>
              </div>
              <div className="flex md:hidden items-center gap-1.5 mt-3 pt-3 border-t border-border/30">
                <Button variant="secondary" size="sm" className="h-7 px-2 text-[11px]" onClick={() => openHits(rule)} aria-label={alertT('hits.title')}><History className="w-3 h-3" /></Button>
                <Button variant="secondary" size="sm" className="h-7 px-2 text-[11px]" onClick={() => openEdit(rule)}>{alertT('edit')}</Button>
                <div className="flex-1" />
                <Button variant={rule.enabled ? 'destructive' : 'default'} size="sm" className="h-7 px-2 text-[11px]" onClick={() => toggleRule(rule)}>{rule.enabled ? alertT('disable') : alertT('enable')}</Button>
                <Button variant="secondary" size="sm" className="h-7 px-2 text-[11px]" onClick={() => removeRule(rule)}><Trash2 className="w-3 h-3" /></Button>
              </div>
            </div>
          ))}
        </div>
      )}

      <section className="mt-6" aria-label={alertT('recentTitle')}>
        <div className="mb-2 flex items-center gap-2">
          <CalendarClock className="w-4 h-4 text-muted-foreground" />
          <h2 className="text-sm font-semibold">{alertT('recentTitle')}</h2>
        </div>
        {recentHits.length === 0
          ? <div className="card p-6 text-center text-[12px] text-muted-foreground">{alertT('recentEmpty')}</div>
          : <div className="space-y-2">{recentHits.map(renderHit)}</div>}
      </section>

      <Dialog open={formOpen} onOpenChange={setFormOpen}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>{editingId ? alertT('editor.editTitle') : alertT('editor.createTitle')}</DialogTitle>
            <DialogDescription>{alertT('editor.description')}</DialogDescription>
          </DialogHeader>
          <div className="max-h-[70vh] overflow-y-auto scrollbar space-y-4 text-sm">
            <label className="block space-y-1">
              <span className="text-[12px] text-muted-foreground">{alertT('form.name')}</span>
              <input
                className="w-full rounded border border-border bg-background px-3 py-2"
                value={form.name}
                placeholder={alertT('form.namePlaceholder')}
                onChange={e => setForm(prev => ({ ...prev, name: e.target.value }))}
              />
            </label>

            <div className="space-y-1">
              <span className="text-[12px] text-muted-foreground">{alertT('form.scope')}</span>
              <div className="flex flex-wrap gap-3">
                {(['all_watchlist', 'symbols'] as const).map(scope => (
                  <label key={scope} className="flex items-center gap-1.5 text-[13px]">
                    <input
                      type="radio"
                      checked={form.scope === scope}
                      onChange={() => setForm(prev => ({ ...prev, scope }))}
                    />
                    {alertT(`scopeOptions.${scope}`)}
                  </label>
                ))}
              </div>
            </div>

            {form.scope === 'symbols' && (
              <div className="space-y-1">
                <span className="text-[12px] text-muted-foreground">{alertT('form.symbols')}</span>
                {cnStocks.length === 0 ? (
                  <p className="text-[12px] text-muted-foreground">{alertT('form.noSymbols')}</p>
                ) : (
                  <div className="max-h-40 overflow-y-auto scrollbar rounded border border-border/50 p-2 grid grid-cols-1 sm:grid-cols-2 gap-1">
                    {cnStocks.map(stock => (
                      <label key={stock.id} className="flex items-center gap-1.5 text-[12px]">
                        <input
                          type="checkbox"
                          checked={form.symbols.includes(stock.symbol)}
                          onChange={() => setForm(prev => ({ ...prev, symbols: toggleArrayValue(prev.symbols, stock.symbol) }))}
                        />
                        <span>{stock.symbol} {stock.name}</span>
                      </label>
                    ))}
                  </div>
                )}
              </div>
            )}

            <div className="space-y-1">
              <span className="text-[12px] text-muted-foreground">{alertT('form.eventTypes')}</span>
              <div className="flex flex-wrap gap-x-4 gap-y-1">
                {EVENT_TYPES.map(type => (
                  <label key={type} className="flex items-center gap-1.5 text-[12px]">
                    <input
                      type="checkbox"
                      checked={form.event_types.includes(type)}
                      onChange={() => setForm(prev => ({ ...prev, event_types: toggleArrayValue(prev.event_types, type) }))}
                    />
                    {typeLabel(type)}
                  </label>
                ))}
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
              <label className="block space-y-1">
                <span className="text-[12px] text-muted-foreground">{alertT('form.minImportance')}</span>
                <Select
                  value={String(form.min_importance)}
                  onValueChange={value => setForm(prev => ({ ...prev, min_importance: Number(value) }))}
                >
                  <SelectTrigger className="w-full"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {IMPORTANCE_LEVELS.map(level => <SelectItem key={level} value={String(level)}>{alertT(`importance.${level}`)}</SelectItem>)}
                  </SelectContent>
                </Select>
              </label>
              <label className="block space-y-1">
                <span className="text-[12px] text-muted-foreground">{alertT('form.cooldown')}</span>
                <input
                  type="number" min={0}
                  className="w-full rounded border border-border bg-background px-2 py-2"
                  value={form.cooldown_minutes}
                  onChange={e => setForm(prev => ({ ...prev, cooldown_minutes: Number(e.target.value) }))}
                />
              </label>
              <label className="block space-y-1">
                <span className="text-[12px] text-muted-foreground">{alertT('form.dailyLimit')}</span>
                <input
                  type="number" min={0}
                  className="w-full rounded border border-border bg-background px-2 py-2"
                  value={form.max_triggers_per_day}
                  onChange={e => setForm(prev => ({ ...prev, max_triggers_per_day: Number(e.target.value) }))}
                />
              </label>
            </div>
            <p className="text-[11px] text-muted-foreground">{alertT('form.limitHint')}</p>

            <div className="space-y-1">
              <span className="text-[12px] text-muted-foreground">{alertT('form.channels')}</span>
              {channels.length === 0
                ? <p className="text-[12px] text-muted-foreground">{alertT('form.noChannels')}</p>
                : <div className="flex flex-wrap gap-x-4 gap-y-1">
                    {channels.map(channel => (
                      <label key={channel.id} className="flex items-center gap-1.5 text-[12px]">
                        <input
                          type="checkbox"
                          checked={form.notify_channel_ids.includes(channel.id)}
                          onChange={() => setForm(prev => ({ ...prev, notify_channel_ids: toggleArrayValue(prev.notify_channel_ids, channel.id) }))}
                        />
                        {channel.name} ({channel.type}){channel.is_default ? ` · ${alertT('form.default')}` : ''}
                      </label>
                    ))}
                  </div>}
            </div>

            <label className="block space-y-1">
              <span className="text-[12px] text-muted-foreground">{alertT('form.expireAt')}</span>
              <input
                type="datetime-local"
                className="w-full rounded border border-border bg-background px-2 py-2"
                value={form.expire_at}
                onChange={e => setForm(prev => ({ ...prev, expire_at: e.target.value }))}
              />
              <span className="text-[11px] text-muted-foreground">{alertT('form.neverExpire')}</span>
            </label>

            <div className="flex justify-end gap-2 pt-2">
              <Button variant="secondary" onClick={() => setFormOpen(false)}>{alertT('form.cancel')}</Button>
              <Button onClick={submit} disabled={saving}>{saving ? alertT('form.saving') : alertT('form.save')}</Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={hitsOpen} onOpenChange={setHitsOpen}>
        <DialogContent className="max-w-3xl">
          <DialogHeader>
            <DialogTitle>{alertT('hits.title')}</DialogTitle>
            <DialogDescription>{hitRule?.name || '--'}</DialogDescription>
          </DialogHeader>
          <div className="max-h-[60vh] overflow-y-auto scrollbar space-y-2">
            {hits.length === 0
              ? <div className="text-[12px] text-muted-foreground text-center py-6">{alertT('hits.empty')}</div>
              : hits.map(renderHit)}
          </div>
        </DialogContent>
      </Dialog>
    </div>
  )
}
