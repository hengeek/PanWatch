import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import KLineChart from '@/desktop/components/KLineChart'
import type { Bar } from '@/desktop/lib/indicators'

const tr = (key: string) => key

const bars: Bar[] = [
  { date: '2026-01-02', open: 10, high: 12, low: 9, close: 11, volume: 1000 },
  { date: '2026-01-05', open: 11, high: 13, low: 10, close: 10, volume: 1200 },
  { date: '2026-01-06', open: 10, high: 11, low: 8, close: 9, volume: 900 },
  { date: '2026-01-07', open: 9, high: 10, low: 7, close: 8, volume: 1100 },
]

describe('KLineChart', () => {
  it('renders an empty state without enough bars', () => {
    render(<KLineChart bars={[]} locale="zh-CN" tr={tr}/>)
    expect(screen.getByText('stockDetail.chart.empty')).toBeTruthy()
  })

  it('renders candles, moving averages and the MACD section for real bars', () => {
    const { container } = render(<KLineChart bars={bars} locale="zh-CN" tr={tr}/>)
    expect(screen.getByRole('img', { name: 'stockDetail.chart.aria' })).toBeTruthy()
    expect(container.querySelectorAll('.kline-up, .kline-down')).toHaveLength(bars.length)
    expect(container.querySelectorAll('.kline-ma.ma5')).toHaveLength(1)
    expect(container.querySelectorAll('.kline-ma.ma10')).toHaveLength(1)
    expect(container.querySelectorAll('.kline-ma.ma20')).toHaveLength(1)
    expect(container.querySelectorAll('.macd-dif, .macd-dea')).toHaveLength(2)
    expect(screen.getByText('stockDetail.chart.ma5', { exact: false })).toBeTruthy()
  })
})
