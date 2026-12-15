import type { KlineBar } from '../api'

export interface Bar {
  date: string
  open: number
  high: number
  low: number
  close: number
  volume: number
}

export interface MacdSeries {
  dif: Array<number | null>
  dea: Array<number | null>
  hist: Array<number | null>
}

export const toBars = (klines: Array<Partial<KlineBar>> | null | undefined): Bar[] => (klines ?? [])
  .filter((item): item is KlineBar => (
    typeof item.date === 'string'
    && [item.open, item.high, item.low, item.close, item.volume].every(value => typeof value === 'number' && Number.isFinite(value))
  ))
  .map(item => ({ date: item.date, open: item.open, high: item.high, low: item.low, close: item.close, volume: item.volume }))
  .sort((a, b) => a.date.localeCompare(b.date))

export const sma = (values: number[], period: number): Array<number | null> => {
  if (period <= 0) return values.map(() => null)
  const out: Array<number | null> = []
  let sum = 0
  for (let index = 0; index < values.length; index += 1) {
    sum += values[index]
    if (index >= period) sum -= values[index - period]
    out.push(index >= period - 1 ? sum / period : null)
  }
  return out
}

export const ema = (values: number[], period: number): number[] => {
  if (!values.length || period <= 0) return []
  const alpha = 2 / (period + 1)
  const out = [values[0]]
  for (let index = 1; index < values.length; index += 1) {
    out.push(values[index] * alpha + out[index - 1] * (1 - alpha))
  }
  return out
}

export const macd = (closes: number[], fast = 12, slow = 26, signal = 9): MacdSeries => {
  if (!closes.length) return { dif: [], dea: [], hist: [] }
  const fastLine = ema(closes, fast)
  const slowLine = ema(closes, slow)
  const dif = closes.map((_, index) => index >= slow - 1 ? fastLine[index] - slowLine[index] : null)
  const defined = dif.filter((value): value is number => value != null)
  const deaDefined = ema(defined, signal)
  let seen = 0
  const dea = dif.map(value => value == null ? null : deaDefined[seen++])
  const hist = dif.map((value, index) => value == null || dea[index] == null ? null : 2 * (value - dea[index]!))
  return { dif, dea, hist }
}

export const highLow = (bars: Bar[], days = 250): { high: number; low: number } | null => {
  const window = bars.slice(-Math.max(1, days))
  if (!window.length) return null
  return {
    high: Math.max(...window.map(bar => bar.high)),
    low: Math.min(...window.map(bar => bar.low)),
  }
}

export const yearToDateReturn = (bars: Bar[]): number | null => {
  if (bars.length < 2) return null
  const latestYear = bars[bars.length - 1].date.slice(0, 4)
  const firstOfYear = bars.find(bar => bar.date.startsWith(latestYear))
  if (!firstOfYear || firstOfYear.close <= 0) return null
  return (bars[bars.length - 1].close / firstOfYear.close - 1) * 100
}
