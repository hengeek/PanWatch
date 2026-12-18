import { cleanup, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchAPI } from '@panwatch/api'
import { klinesApi } from '@panwatch/api/klines'
import { ConfirmProvider } from '@panwatch/base-ui/components/ui/confirm-dialog'
import StocksPage from '@/pages/Stocks'
import { MarketColorProvider } from '@/hooks/use-market-colors'

vi.mock('@panwatch/api', async importOriginal => ({
  ...await importOriginal<typeof import('@panwatch/api')>(),
  fetchAPI: vi.fn(),
}))
vi.mock('@panwatch/api/klines', () => ({ klinesApi: { summaryBatch: vi.fn() } }))

afterEach(() => { cleanup(); vi.clearAllMocks(); localStorage.clear() })

const lifecycleTotals = {
  total_market_value: 0,
  total_cost: 0,
  total_pnl: 0,
  total_pnl_pct: 0,
  total_daily_pnl: 0,
  available_funds: 0,
  total_assets: 0,
}

const lifecycleStock = {
  id: 1,
  symbol: '600519',
  name: '贵州茅台',
  market: 'CN',
  agents: [],
}

type LifecyclePosition = {
  id: number
  stock_id: number
  symbol: string
  name: string
  market: string
  cost_price: number
  quantity: number
  invested_amount: number | null
  trading_style: string
}

function mockWatchlistPositionLifecycle(initialWatched: boolean, initialPositions: LifecyclePosition[] = []) {
  const state = { watched: initialWatched, positions: initialPositions }
  vi.mocked(fetchAPI).mockImplementation(async (path, options) => {
    if (path === '/stocks' && (!options?.method || options.method === 'GET')) {
      return [{ ...lifecycleStock, watched: state.watched }]
    }
    if (path.startsWith('/portfolio/summary')) {
      return {
        accounts: [{
          id: 1,
          name: 'Broker',
          available_funds: 0,
          enabled: true,
          total_market_value: 0,
          total_pnl: 0,
          total_pnl_pct: 0,
          total_daily_pnl: 0,
          positions: state.positions.map(position => ({
            ...position,
            asset_type: 'stock',
            current_price: 10,
            change_pct: null,
            market_value: position.quantity * 10,
            pnl: 0,
            pnl_pct: 0,
            daily_pnl: null,
            daily_pnl_pct: null,
            daily_move_status: 'closed',
          })),
        }],
        total: lifecycleTotals,
      }
    }
    if (path === '/positions' && options?.method === 'POST') {
      state.watched = false
      state.positions = [{
        id: 1,
        stock_id: 1,
        symbol: lifecycleStock.symbol,
        name: lifecycleStock.name,
        market: lifecycleStock.market,
        cost_price: 10,
        quantity: 100,
        invested_amount: null,
        trading_style: '',
      }]
      return { id: 1 }
    }
    if (path === '/positions/1' && options?.method === 'DELETE') {
      state.watched = true
      state.positions = []
      return { success: true }
    }
    if (path === '/watch-groups') return { items: [] }
    if (path === '/quotes/batch' || path === '/stocks/markets/status') return []
    if (path.startsWith('/suggestions')) return {}
    if (path === '/price-alerts') return []
    return []
  })
  return state
}

describe('portfolio mutations while K-line summaries are slow', () => {
  it('shows a new account without waiting for or reloading K-lines and quotes', async () => {
    let saved = false
    const account = { id: 1, name: 'New account', available_funds: 0, positions: [] }
    vi.mocked(klinesApi.summaryBatch).mockImplementation(() => new Promise(() => {}))
    vi.mocked(fetchAPI).mockImplementation(async (path, options) => {
      if (path === '/stocks') return [{ id: 1, symbol: '600519', name: 'Stock', market: 'CN', agents: [] }]
      if (path === '/accounts' && options?.method === 'POST') { saved = true; return account }
      if (path.startsWith('/portfolio/summary')) return {
        accounts: saved ? [account] : [],
        total: { total_market_value: 0, total_cost: 0, total_pnl: 0,
          total_pnl_pct: 0, total_daily_pnl: 0, available_funds: 0, total_assets: 0 },
      }
      if (path === '/quotes/batch') return [{ symbol: '600519', market: 'CN', current_price: 10, change_pct: null, daily_move_status: 'closed' }]
      if (path === '/stocks/markets/status') return [{ code: 'CN', status: 'closed', status_text: '休市', is_trading: false, sessions: [], local_time: '12:00' }]
      if (path === '/watch-groups') return { items: [] }
      if (path.startsWith('/suggestions')) return {}
      if (path === '/price-alerts') return []
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    render(<MemoryRouter><MarketColorProvider><StocksPage /></MarketColorProvider></MemoryRouter>)
    await waitFor(() => expect(klinesApi.summaryBatch).toHaveBeenCalledTimes(1))
    const quotesBefore = vi.mocked(fetchAPI).mock.calls.filter(([path]) => path === '/quotes/batch').length
    await user.click(screen.getAllByRole('button', { name: '添加账户' })[0])
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByPlaceholderText('账户名称'), 'New account')
    await user.click(within(dialog).getByRole('button', { name: '创建' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await screen.findByText('New account')
    expect(klinesApi.summaryBatch).toHaveBeenCalledTimes(1)
    expect(vi.mocked(fetchAPI).mock.calls.filter(([path]) => path === '/quotes/batch')).toHaveLength(quotesBefore)
  })

  it('updates holding quantity using the displayed price while summaries remain pending', async () => {
    let quantity = 100
    vi.mocked(klinesApi.summaryBatch).mockImplementation(() => new Promise(() => {}))
    vi.mocked(fetchAPI).mockImplementation(async (path, options) => {
      if (path === '/stocks') return [{ id: 1, symbol: '600519', name: 'Stock', market: 'CN', agents: [] }]
      if (path === '/positions/1' && options?.method === 'PUT') {
        quantity = JSON.parse(String(options.body)).quantity
        return { id: 1 }
      }
      if (path.startsWith('/portfolio/summary')) return {
        accounts: [{ id: 1, name: 'Account', available_funds: 0, positions: [{
          id: 1, stock_id: 1, symbol: '600519', name: 'Stock', market: 'CN',
          cost_price: 8, quantity, invested_amount: null, trading_style: '',
          current_price: null, change_pct: null, daily_move_status: 'closed',
        }] }],
        total: { total_market_value: 0, total_cost: 0, total_pnl: 0,
          total_pnl_pct: 0, total_daily_pnl: 0, available_funds: 0, total_assets: 0 },
      }
      if (path === '/quotes/batch') return [{ symbol: '600519', market: 'CN', current_price: 10, change_pct: null, daily_move_status: 'closed' }]
      if (path === '/stocks/markets/status') return []
      if (path === '/watch-groups') return { items: [] }
      if (path.startsWith('/suggestions')) return {}
      if (path === '/price-alerts') return []
      throw new Error(`Unexpected request: ${path}`)
    })
    const user = userEvent.setup()
    render(<MemoryRouter><MarketColorProvider><StocksPage /></MarketColorProvider></MemoryRouter>)
    await waitFor(() => expect(klinesApi.summaryBatch).toHaveBeenCalledTimes(1))
    const quotesBefore = vi.mocked(fetchAPI).mock.calls.filter(([path]) => path === '/quotes/batch').length
    await user.click(screen.getAllByRole('button', { name: '编辑持仓' })[0])
    const dialog = screen.getByRole('dialog')
    const input = within(dialog).getByPlaceholderText('0')
    await user.clear(input)
    await user.type(input, '250')
    await user.click(within(dialog).getByRole('button', { name: '保存' }))
    await waitFor(() => expect(screen.getAllByText('250').length).toBeGreaterThan(0))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(screen.getAllByText('10.00').length).toBeGreaterThan(0)
    expect(klinesApi.summaryBatch).toHaveBeenCalledTimes(1)
    expect(vi.mocked(fetchAPI).mock.calls.filter(([path]) => path === '/quotes/batch')).toHaveLength(quotesBefore)
  })
})

describe('holding and watchlist lifecycle', () => {
  it('removes a watched stock from the watchlist immediately after adding it to a holding', async () => {
    const state = mockWatchlistPositionLifecycle(true)
    const user = userEvent.setup()
    render(<MemoryRouter><MarketColorProvider><StocksPage /></MarketColorProvider></MemoryRouter>)

    await user.click(await screen.findByRole('button', { name: '关注 1' }))
    await user.click(await screen.findByRole('button', { name: '添加持仓' }))
    const dialog = screen.getByRole('dialog')
    await user.type(within(dialog).getByPlaceholderText('0.00'), '10')
    await user.type(within(dialog).getByPlaceholderText('0'), '100')
    await user.click(within(dialog).getByRole('button', { name: '添加', exact: true }))

    await screen.findByRole('button', { name: '关注 0' })
    expect(state.watched).toBe(false)
    expect(state.positions).toHaveLength(1)
    expect(screen.queryByText(lifecycleStock.name)).toBeNull()
    expect(vi.mocked(fetchAPI).mock.calls.filter(([path]) => path === '/stocks')).toHaveLength(2)
  })

  it('shows a stock in the watchlist immediately after deleting its last holding', async () => {
    const state = mockWatchlistPositionLifecycle(false, [{
      id: 1,
      stock_id: 1,
      symbol: lifecycleStock.symbol,
      name: lifecycleStock.name,
      market: lifecycleStock.market,
      cost_price: 10,
      quantity: 100,
      invested_amount: null,
      trading_style: '',
    }])
    const user = userEvent.setup()
    const { container } = render(
      <MarketColorProvider>
        <ConfirmProvider labels={{ title: '确认', cancel: '取消', confirm: '确认' }}>
          <MemoryRouter><StocksPage /></MemoryRouter>
        </ConfirmProvider>
      </MarketColorProvider>,
    )

    await waitFor(() => expect(screen.getAllByRole('button', { name: '编辑持仓' }).length).toBeGreaterThan(0))
    const positionRow = Array.from(container.querySelectorAll('tr')).find(row => row.textContent?.includes(lifecycleStock.symbol))
    expect(positionRow).toBeTruthy()
    const rowButtons = within(positionRow as HTMLElement).getAllByRole('button')
    await user.click(rowButtons[rowButtons.length - 1])
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: '确认' }))

    await user.click(await screen.findByRole('button', { name: '关注 1' }))
    expect(state.watched).toBe(true)
    expect(state.positions).toHaveLength(0)
    expect(await screen.findByText(lifecycleStock.name)).toBeTruthy()
    expect(vi.mocked(fetchAPI).mock.calls.filter(([path]) => path === '/stocks')).toHaveLength(2)
  })
})

it('reveals portfolio metadata and suggestions while quotes and K-lines are pending', async () => {
  vi.mocked(klinesApi.summaryBatch).mockImplementation(() => new Promise(() => {}))
  vi.mocked(fetchAPI).mockImplementation(async path => {
    if (path === '/stocks') return [{ id: 1, symbol: '601238', name: '广汽集团', market: 'CN', agents: [] }]
    if (path.startsWith('/portfolio/summary')) return {
      accounts: [{ id: 1, name: 'Fast metadata account', available_funds: 0,
        positions: [{ id: 1, stock_id: 1, symbol: '601238', name: '广汽集团', market: 'CN', cost_price: 10, quantity: 100, current_price: null, pnl: null }] }],
      total: { total_market_value: 0, total_cost: 1000, total_pnl: -1000, total_pnl_pct: -100, total_daily_pnl: 0, available_funds: 0, total_assets: 0 },
    }
    if (path === '/quotes/batch') return new Promise(() => {})
    if (path.startsWith('/suggestions')) return { '601238': { id: 1, action: 'watch', action_label: '观望', signal: '快建议', reason: '观察', agent_name: 'premarket_outlook' } }
    return []
  })
  render(<MemoryRouter><MarketColorProvider><StocksPage /></MarketColorProvider></MemoryRouter>)
  expect(await screen.findByText('Fast metadata account')).toBeTruthy()
  expect(screen.getAllByRole('button', { name: '添加账户' })[0]).toBeTruthy()
  expect(document.body.textContent).not.toContain('-100.00%')
  await waitFor(() => expect(klinesApi.summaryBatch).toHaveBeenCalledTimes(1))
  expect(vi.mocked(fetchAPI).mock.calls.some(([path]) => path === '/portfolio/summary?include_quotes=false&refresh_exchange_rates=false')).toBe(true)
})
