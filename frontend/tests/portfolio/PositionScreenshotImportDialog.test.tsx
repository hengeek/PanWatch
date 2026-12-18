import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { fetchAPI } from '@panwatch/api'
import { PositionScreenshotImportDialog } from '@/components/portfolio/PositionScreenshotImportDialog'

vi.mock('@panwatch/api', async importOriginal => ({
  ...await importOriginal<typeof import('@panwatch/api')>(),
  fetchAPI: vi.fn(),
}))

const originalCreateObjectURL = URL.createObjectURL
const originalRevokeObjectURL = URL.revokeObjectURL

beforeEach(() => {
  Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: vi.fn(() => 'blob:preview') })
  Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: vi.fn() })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
  if (originalCreateObjectURL) Object.defineProperty(URL, 'createObjectURL', { configurable: true, value: originalCreateObjectURL })
  else Reflect.deleteProperty(URL, 'createObjectURL')
  if (originalRevokeObjectURL) Object.defineProperty(URL, 'revokeObjectURL', { configurable: true, value: originalRevokeObjectURL })
  else Reflect.deleteProperty(URL, 'revokeObjectURL')
})

type PreviewRow = {
  row_key: string
  market: string | null
  symbol: string
  name: string
  asset_type: 'stock' | 'etf'
  currency: string | null
  currency_derived?: boolean
  resolution_source?: 'code' | 'name' | 'manual' | null
  values: { quantity: number | null; cost_price: number | null; invested_amount: number | null }
  invested_amount_derived?: boolean
  raw_fields: Record<string, string>
  issues: string[]
  warnings: string[]
  state: 'new' | 'update' | 'unchanged' | 'needs_review'
  review_confirmed?: boolean
  stock_id: number | null
  will_create_stock: boolean
  expected_position: { id: number; quantity: number; cost_price: number; invested_amount: number | null } | null
  position_values: { quantity: number | null; cost_price: number | null; invested_amount: number | null } | null
  changed_fields: string[]
}

const model = { id: 7, name: 'Vision model', model: 'vision', service_name: 'Mock vision', service_id: 3, is_default: true }
const account = { id: 1, name: 'Broker', available_funds: 0, enabled: true }

const makeRow = (overrides: Partial<PreviewRow> = {}): PreviewRow => ({
  row_key: '0',
  market: 'CN',
  symbol: '600519',
  name: '贵州茅台',
  asset_type: 'stock',
  currency: 'CNY',
  currency_derived: true,
  resolution_source: 'name',
  values: { quantity: 1800, cost_price: 19.609, invested_amount: 35296.2 },
  invested_amount_derived: true,
  raw_fields: {},
  issues: [],
  warnings: [],
  state: 'new',
  stock_id: null,
  will_create_stock: true,
  expected_position: null,
  position_values: null,
  changed_fields: ['quantity', 'cost_price', 'invested_amount'],
  ...overrides,
})

const setApiResponses = (row: PreviewRow, candidates: Array<{ symbol: string; name: string; market: string }> = []) => {
  vi.mocked(fetchAPI).mockImplementation(async path => {
    if (path === '/portfolio/import/models') return [model]
    if (path.startsWith('/portfolio/import/preview')) {
      return {
        account_id: account.id,
        model_id: model.id,
        model_name: model.name,
        service_name: model.service_name,
        missing_existing_count: 0,
        rows: [row],
      }
    }
    if (path === '/stocks') return []
    if (path.startsWith('/stocks/search')) {
      const market = new URLSearchParams(path.split('?')[1] || '').get('market')
      return candidates.filter(candidate => !market || candidate.market === market)
    }
    if (path.startsWith('/portfolio/import/position-snapshot')) return null
    if (path === '/portfolio/import/apply') return { success: true, applied: 1 }
    throw new Error(`Unexpected request: ${path}`)
  })
}

const openPreview = async (row: PreviewRow, candidates?: Array<{ symbol: string; name: string; market: string }>) => {
  setApiResponses(row, candidates)
  const user = userEvent.setup()
  const view = render(
    <PositionScreenshotImportDialog
      open
      onOpenChange={vi.fn()}
      accounts={[account]}
      onApplied={vi.fn()}
      onToast={vi.fn()}
    />,
  )
  await waitFor(() => expect(fetchAPI).toHaveBeenCalledWith('/portfolio/import/models'))
  const fileInput = document.body.querySelector('input[type="file"]') as HTMLInputElement
  fireEvent.change(fileInput, { target: { files: [new File(['test image'], 'positions.png', { type: 'image/png' })] } })
  await user.click(screen.getByRole('button', { name: '识别持仓' }))
  await screen.findByText('识别模型：Vision model · Mock vision')
  return { user, view }
}

describe('position screenshot import preview', () => {
  it('shows resolved instrument metadata and recalculates the estimated amount with half-up rounding', async () => {
    const { user } = await openPreview(makeRow())

    expect(screen.getByText('CN', { exact: true })).toBeTruthy()
    expect(screen.getByText('600519', { exact: true })).toBeTruthy()
    expect(screen.getAllByText('CNY').length).toBeGreaterThan(1)
    expect(screen.getByText('证券代码和市场由证券名称与标的目录唯一匹配。')).toBeTruthy()

    const quantity = screen.getByRole('spinbutton', { name: '持有数量' }) as HTMLInputElement
    const cost = screen.getByRole('spinbutton', { name: '每股成本' }) as HTMLInputElement
    const amount = screen.getByRole('spinbutton', { name: '投入金额' }) as HTMLInputElement
    expect(Number(amount.value)).toBe(35296.2)

    await user.clear(quantity)
    await user.type(quantity, '3')
    await waitFor(() => expect(Number(amount.value)).toBe(58.83))

    await user.clear(cost)
    await user.type(cost, '1.005')
    await waitFor(() => expect(Number(amount.value)).toBe(3.02))
    expect(screen.getByText('投入金额按 持有数量 × 每股成本 自动计算。')).toBeTruthy()
  })

  it('keeps an explicitly recognized invested amount when quantity changes', async () => {
    const row = makeRow({
      values: { quantity: 1800, cost_price: 19.609, invested_amount: 35400 },
      invested_amount_derived: false,
    })
    const { user } = await openPreview(row)
    const quantity = screen.getByRole('spinbutton', { name: '持有数量' }) as HTMLInputElement
    const amount = screen.getByRole('spinbutton', { name: '投入金额' }) as HTMLInputElement

    await user.clear(quantity)
    await user.type(quantity, '1900')

    expect(Number(amount.value)).toBe(35400)
  })

  it('requires explicit row confirmation for AI review notes and resets it after edits', async () => {
    const note = '未显示股票代码、市场、币种；未直接显示成本金额；市值不是成本金额；数量取持仓，不取可用'
    const row = makeRow({ state: 'needs_review', warnings: [note] })
    const { user } = await openPreview(row)
    const include = screen.getByRole('checkbox', { name: '导入 600519' })
    await user.click(include)

    const applyButton = screen.getByRole('button', { name: '更新 0 行' }) as HTMLButtonElement
    expect(applyButton.disabled).toBe(true)
    expect(screen.getByText(note)).toBeTruthy()

    await user.click(screen.getByRole('button', { name: '我已核对本行，确认继续' }))
    expect((screen.getByRole('button', { name: '更新 1 行' }) as HTMLButtonElement).disabled).toBe(false)

    const quantity = screen.getByRole('spinbutton', { name: '持有数量' }) as HTMLInputElement
    await user.clear(quantity)
    await user.type(quantity, '1900')
    expect((screen.getByRole('button', { name: '更新 0 行' }) as HTMLButtonElement).disabled).toBe(true)

    await user.click(screen.getByRole('button', { name: '我已核对本行，确认继续' }))
    expect((screen.getByRole('button', { name: '更新 1 行' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('allows a user to confirm the market currency before applying a row', async () => {
    const expectedPosition = { id: 9, quantity: 100, cost_price: 10, invested_amount: 1000 }
    const row = makeRow({
      currency: 'USD',
      currency_derived: false,
      values: { quantity: 100, cost_price: 10, invested_amount: 1000 },
      invested_amount_derived: false,
      state: 'needs_review',
      stock_id: 4,
      will_create_stock: false,
      expected_position: expectedPosition,
      position_values: { quantity: 100, cost_price: 10, invested_amount: 1000 },
      changed_fields: [],
      issues: ['识别币种为 USD，该市场按 CNY 记账，请核对数值单位'],
    })
    const { user } = await openPreview(row)
    const include = screen.getByRole('checkbox', { name: '导入 600519' })
    await user.click(include)
    expect((screen.getByRole('button', { name: '更新 0 行' }) as HTMLButtonElement).disabled).toBe(true)

    await user.click(screen.getByRole('button', { name: '确认数值单位为 CNY（不换算）' }))

    expect(screen.queryByText(/识别币种为 USD/)).toBeNull()
    expect((screen.getByRole('button', { name: '更新 1 行' }) as HTMLButtonElement).disabled).toBe(false)
  })

  it('defaults unresolved instruments to China market search and lets the user switch markets', async () => {
    const row = makeRow({
      market: null,
      symbol: '',
      name: '腾讯控股',
      currency: null,
      currency_derived: false,
      values: { quantity: 100, cost_price: 300, invested_amount: 30000 },
      invested_amount_derived: false,
      state: 'needs_review',
      stock_id: null,
      will_create_stock: false,
      changed_fields: ['quantity', 'cost_price', 'invested_amount'],
      issues: ['市场无法确认', '证券代码无法确认'],
    })
    const { user } = await openPreview(row, [{ symbol: '00700', name: '腾讯控股', market: 'HK' }])
    const marketSelect = screen.getByRole('combobox', { name: '搜索市场' })
    expect(marketSelect.textContent).toContain('中国市场')
    expect(vi.mocked(fetchAPI).mock.calls.some(([path]) => path === `/stocks/search?q=${encodeURIComponent('腾讯控股')}&market=CN`)).toBe(true)

    await user.click(marketSelect)
    await user.click(screen.getByRole('option', { name: '香港市场' }))
    const candidate = await screen.findByRole('button', { name: /00700.*腾讯控股/ })

    expect(vi.mocked(fetchAPI).mock.calls.some(([path]) => path === `/stocks/search?q=${encodeURIComponent('腾讯控股')}&market=HK`)).toBe(true)
    await user.click(candidate)

    expect(screen.queryByText('市场无法确认')).toBeNull()
    expect(screen.queryByText('证券代码无法确认')).toBeNull()
    expect(screen.getByText('00700', { exact: true })).toBeTruthy()
    expect(screen.getAllByText('HKD', { exact: true }).length).toBeGreaterThan(1)
  })
})
