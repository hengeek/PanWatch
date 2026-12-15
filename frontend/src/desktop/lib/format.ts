import type { Market, Quote } from '../api'

export type DesktopTr = (key: string, options?: Record<string, unknown>) => string

export const marketCode = (market: string) => market.toUpperCase()
export const currencyFor = (market: string) => market === 'US' ? 'USD' : market === 'HK' ? 'HKD' : 'CNY'
export const keyFor = (market: string, symbol: string) => `${marketCode(market)}:${symbol}`

export const numberText = (value: number | null | undefined, locale: string, digits = 2) => value == null || !Number.isFinite(value)
  ? '—'
  : new Intl.NumberFormat(locale, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value)

export const signedPercent = (value: number | null | undefined, locale: string) => value == null || !Number.isFinite(value)
  ? '—'
  : `${value > 0 ? '+' : ''}${numberText(value, locale)}%`

export const tone = (value: number | null | undefined) => value == null || value === 0 ? 'flat' : value > 0 ? 'gain' : 'loss'

export const validToday = (quote: Quote | undefined, market: Market | undefined) => !!quote && quote.daily_move_status === 'current' && market?.status === 'trading' && (!quote.quote_date || quote.quote_date === market.local_date)

export const currencyText = (value: number | null | undefined, locale: string, currency = 'CNY') => value == null || !Number.isFinite(value)
  ? '—'
  : new Intl.NumberFormat(locale, { style: 'currency', currency, maximumFractionDigits: 2 }).format(value)

export const compactAmount = (value: number | null | undefined, locale: string) => {
  if (value == null || !Number.isFinite(value)) return '—'
  const abs = Math.abs(value)
  if (locale.toLowerCase().startsWith('zh')) {
    if (abs >= 1e8) return `${numberText(value / 1e8, locale)} 亿`
    if (abs >= 1e4) return `${numberText(value / 1e4, locale)} 万`
    return numberText(value, locale)
  }
  if (abs >= 1e9) return `${numberText(value / 1e9, locale)}B`
  if (abs >= 1e6) return `${numberText(value / 1e6, locale)}M`
  if (abs >= 1e3) return `${numberText(value / 1e3, locale)}K`
  return numberText(value, locale)
}

/** Market caps from the quote API are expressed in local-currency 100M units. */
export const formatYi = (value: number | null | undefined, locale: string, market = 'CN') => value == null || !Number.isFinite(value)
  ? '—'
  : new Intl.NumberFormat(locale, {
    style: 'currency',
    currency: currencyFor(market),
    notation: 'compact',
    maximumFractionDigits: 2,
  }).format(value * 1e8)

/**
 * Tencent reports stock turnover in 万元 while EastMoney reports 元.
 * Normalize to 元 before rendering; unknown sources stay unlabelled rather
 * than silently mixing units.
 */
export const normalizeTurnover = (quote: Quote | null | undefined) => {
  if (quote?.turnover == null || !Number.isFinite(quote.turnover)) return null
  if (quote.source === 'tencent') return quote.turnover * 1e4
  return quote.turnover
}

export const volumeText = (value: number | null | undefined, locale: string, unit = '') => {
  if (value == null || !Number.isFinite(value)) return '—'
  const amount = compactAmount(value, locale)
  return unit ? `${amount} ${unit}` : amount
}

export const timeText = (value: string | null | undefined) => {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? value : date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}
