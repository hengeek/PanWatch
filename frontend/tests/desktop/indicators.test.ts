import { describe, expect, it } from 'vitest'
import { highLow, macd, sma, toBars, yearToDateReturn, type Bar } from '@/desktop/lib/indicators'

const bar = (date: string, close: number, high = close, low = close, open = close, volume = 100): Bar => ({ date, open, high, low, close, volume })

describe('desktop indicators', () => {
  it('computes a simple moving average with nulls before the window is full', () => {
    expect(sma([1, 2, 3, 4, 5], 3)).toEqual([null, null, 2, 3, 4])
  })

  it('computes standard MACD series from close prices', () => {
    const closes = [10, 11, 12, 11, 13, 14, 13, 15, 16, 15, 17, 18, 19, 18, 20, 21, 20, 22, 23, 22, 24, 25, 24, 26, 27, 26, 28, 29]
    const result = macd(closes)
    expect(result.dif).toHaveLength(closes.length)
    expect(result.dif.slice(0, 25).every(value => value == null)).toBe(true)
    expect(result.dif[25]).toBeTypeOf('number')
    expect(result.hist[27]).toBeTypeOf('number')
  })

  it('returns the high and low of the trailing window', () => {
    const bars = [bar('2026-01-01', 10, 12, 9), bar('2026-01-02', 11, 15, 10), bar('2026-01-03', 12, 13, 11)]
    expect(highLow(bars, 2)).toEqual({ high: 15, low: 10 })
    expect(highLow([], 250)).toBeNull()
  })

  it('computes year-to-date return from the first bar of the latest year', () => {
    const bars = [bar('2025-12-31', 100), bar('2026-01-02', 110), bar('2026-02-01', 121)]
    expect(yearToDateReturn(bars)).toBeCloseTo(10, 6)
    expect(yearToDateReturn([bar('2026-01-02', 110)])).toBeNull()
  })

  it('normalizes K-line payloads, rejects malformed rows and sorts by date', () => {
    const rows = toBars([
      { date: '2026-01-03', open: 3, high: 3, low: 3, close: 3, volume: 30 },
      { date: '2026-01-01', open: 1, high: 1, low: 1, close: 1, volume: 10 },
      { date: '2026-01-02', open: 2, high: 2, low: 2, close: Number.NaN, volume: 20 },
    ])
    expect(rows.map(item => item.date)).toEqual(['2026-01-01', '2026-01-03'])
  })
})
