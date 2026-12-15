import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { HotBoard, HotStock, Market, MarketIndex, Quote, Stock } from '@/desktop/api'

const desktopApi = vi.hoisted(() => ({
  marketIndices: vi.fn(),
  discoveryStocks: vi.fn(),
  discoveryBoards: vi.fn(),
  boardStocks: vi.fn(),
  quotes: vi.fn(),
  searchStocks: vi.fn(),
}))

vi.mock('@/desktop/api', () => ({ desktopApi }))
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }))

import MarketCenter from '@/desktop/pages/MarketCenter'

const tr = (key: string) => key
const markets: Record<string, Market> = {
  CN: { code: 'CN', name: 'A 股', status: 'trading', status_text: '交易中', local_date: '2026-11-12', local_time: '10:30' },
}
const stocks: Stock[] = [{ id: 1, symbol: '600519', name: '贵州茅台', market: 'CN' }]
const quotes: Record<string, Quote> = {
  'CN:600519': { symbol: '600519', market: 'CN', current_price: 1500, change_pct: 1.2 },
}

const indices: MarketIndex[] = [
  { symbol: '000001', name: '上证指数', market: 'CN', current_price: 3300, change_pct: 0.5, change_amount: 16, prev_close: 3284, spark: [3280, 3290, 3300] },
]
const hot: HotStock[] = [
  { symbol: '600519', market: 'CN', name: '贵州茅台', price: 1500, change_pct: 1.2, turnover: 1e9 },
]
const boards: HotBoard[] = [
  { code: 'BK0475', name: '银行', change_pct: 2.1, turnover: 5e8 },
]

const renderPage = (onOpenStock = vi.fn()) => render(<MarketCenter
  stocks={stocks}
  quotes={quotes}
  markets={markets}
  recentStocks={[]}
  unreadCount={0}
  refreshing={false}
  refreshTick={0}
  locale="zh-CN"
  tr={tr}
  onRefresh={vi.fn()}
  onOpenStock={onOpenStock}
  onOpenWatch={vi.fn()}
  onOpenMessages={vi.fn()}
/>)

describe('MarketCenter', () => {
  beforeEach(() => {
    desktopApi.marketIndices.mockResolvedValue(indices)
    desktopApi.discoveryStocks.mockResolvedValue(hot)
    desktopApi.discoveryBoards.mockResolvedValue(boards)
    desktopApi.quotes.mockResolvedValue([{ symbol: '600519', market: 'CN', current_price: 1500, change_pct: 1.2, turnover_rate: 0.8 }])
    desktopApi.boardStocks.mockResolvedValue(hot)
    desktopApi.searchStocks.mockResolvedValue([])
  })

  it('renders real indices, hot stocks and industries from the desktop API', async () => {
    renderPage()
    expect(await screen.findAllByText('上证指数')).not.toHaveLength(0)
    expect(await screen.findAllByText('贵州茅台')).not.toHaveLength(0)
    expect(await screen.findAllByText('银行')).not.toHaveLength(0)
    expect(screen.getAllByText('marketCenter.status.pending').length).toBeGreaterThan(0)
  })

  it('switches to the hot list and marks the data as a ranking rather than popularity', async () => {
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: /marketCenter.views.hot/ }))
    expect(await screen.findByText('marketCenter.hot.note')).toBeTruthy()
    expect(screen.getByText('marketCenter.hot.turnoverRate')).toBeTruthy()
  })

  it('shows an explicit pending view instead of fabricated breadth numbers', async () => {
    renderPage()
    fireEvent.click(screen.getByRole('button', { name: /marketCenter.views.breadth/ }))
    expect(await screen.findByText('marketCenter.pending.breadthTitle')).toBeTruthy()
    expect(screen.getByText('marketCenter.pending.requirementBreadth')).toBeTruthy()
  })

  it('opens a stock detail from a hot row', async () => {
    const onOpenStock = vi.fn()
    renderPage(onOpenStock)
    fireEvent.click(screen.getByRole('button', { name: /marketCenter.views.hot/ }))
    const row = await screen.findByText('贵州茅台')
    fireEvent.click(row.closest('tr')!)
    await waitFor(() => expect(onOpenStock).toHaveBeenCalledWith({ symbol: '600519', market: 'CN', name: '贵州茅台' }))
  })
})
