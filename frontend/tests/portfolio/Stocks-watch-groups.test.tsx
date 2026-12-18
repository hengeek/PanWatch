import { cleanup, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { fetchAPI } from '@panwatch/api'
import StocksPage from '@/pages/Stocks'
import { MarketColorProvider } from '@/hooks/use-market-colors'

vi.mock('@panwatch/api', async importOriginal => ({
  ...await importOriginal<typeof import('@panwatch/api')>(),
  fetchAPI: vi.fn(),
}))
vi.mock('@panwatch/api/klines', () => ({ klinesApi: { summaryBatch: vi.fn().mockResolvedValue({}) } }))

afterEach(() => { cleanup(); vi.clearAllMocks(); localStorage.clear() })

const total = { total_market_value: 0, total_cost: 0, total_pnl: 0, total_pnl_pct: 0, total_daily_pnl: 0, available_funds: 0, total_assets: 0 }

it('shows watch groups in the watchlist and filters by group or ungrouped', async () => {
  const stocks = [
    { id: 1, symbol: '600519', name: '贵州茅台', market: 'CN', agents: [] },
    { id: 2, symbol: '000001', name: '平安银行', market: 'CN', agents: [] },
  ]
  const group = {
    id: 10, name: 'melon', sort_order: 1, version: 1,
    members: [{ stock_id: 1, sort_order: 0, symbol: '600519', name: '贵州茅台', market: 'CN' }],
  }

  vi.mocked(fetchAPI).mockImplementation(async path => {
    if (path === '/stocks') return stocks
    if (path === '/watch-groups') return { items: [group] }
    if (path.startsWith('/portfolio/summary')) return { accounts: [], total }
    if (path === '/quotes/batch') return []
    if (path === '/stocks/markets/status') return []
    if (path.startsWith('/suggestions')) return {}
    if (path === '/price-alerts') return []
    return []
  })

  const user = userEvent.setup()
  render(<MemoryRouter><MarketColorProvider><StocksPage /></MarketColorProvider></MemoryRouter>)

  await user.click(await screen.findByRole('button', { name: /^关注 \d+$/ }))

  expect(await screen.findByRole('button', { name: '全部分组 (2)' })).toBeTruthy()
  expect(screen.getByRole('button', { name: '未分组 (1)' })).toBeTruthy()
  expect(screen.getByRole('button', { name: 'melon (1)' })).toBeTruthy()
  expect(screen.getByText('贵州茅台')).toBeTruthy()
  expect(screen.getByText('平安银行')).toBeTruthy()

  // The row tag and the filter chip share the group name; the row tag is the bare "melon".
  await user.click(screen.getByRole('button', { name: 'melon', exact: true }))
  await waitFor(() => expect(screen.queryByText('平安银行')).toBeNull())
  expect(screen.getByText('贵州茅台')).toBeTruthy()

  await user.click(screen.getByRole('button', { name: '未分组 (1)' }))
  await waitFor(() => expect(screen.queryByText('贵州茅台')).toBeNull())
  expect(screen.getByText('平安银行')).toBeTruthy()
})
