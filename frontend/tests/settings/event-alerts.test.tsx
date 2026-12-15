import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import '@/i18n'
import { ConfirmProvider } from '@panwatch/base-ui/components/ui/confirm-dialog'
import EventAlertsPanel from '@/components/price-alerts/EventAlertsPanel'
import { fetchAPI } from '@panwatch/api'

vi.mock('@panwatch/api', () => ({ fetchAPI: vi.fn() }))

const rule = {
  id: 7,
  name: '自选股公司事件',
  enabled: true,
  scope: 'all_watchlist',
  symbols: [],
  event_types: ['earnings_forecast', 'holder_trade'],
  min_importance: 1,
  notify_channel_ids: [],
  cooldown_minutes: 60,
  max_triggers_per_day: 5,
  expire_at: null,
  last_trigger_at: null,
  trigger_count_today: 0,
  created_at: '2026-11-01T10:00:00+00:00',
  updated_at: '2026-11-01T10:00:00+00:00',
}

const hit = {
  id: 3,
  rule_id: 7,
  event_id: 11,
  created_at: '2026-11-10T10:30:00+00:00',
  trigger_snapshot: {},
  notify_success: false,
  notify_error: 'channel_missing',
  event: {
    id: 11,
    source: 'eastmoney',
    external_id: 'earnings:1',
    event_type: 'earnings_forecast',
    symbol: '600519',
    name: '贵州茅台',
    title: '贵州茅台 业绩预告：预增',
    summary: '预计同比增加',
    event_date: '2026-09-30',
    notice_date: '2026-11-10',
    importance: 2,
    url: 'https://data.eastmoney.com/yjyg/',
  },
  deliveries: [
    {
      id: 5,
      event_id: 'event-alert:3:unconfigured:abc',
      channel_id: null,
      status: 'blocked',
      attempts: 0,
      max_attempts: 5,
      next_attempt_at: null,
      delivered_at: null,
      error_code: 'channel_missing',
    },
  ],
}

function mockResponses() {
  vi.mocked(fetchAPI).mockImplementation(async (path, options) => {
    if (path === '/event-alerts' && !options?.method) return structuredClone([rule])
    if (path.startsWith('/event-alerts/hits/recent')) return structuredClone([hit])
    if (path === '/event-alerts/health') {
      return { rule_count: 1, hit_count: 1, delivery_counts: { blocked: 1 }, latest_hit_at: hit.created_at }
    }
    return {}
  })
}

function renderPanel() {
  render(
    <ConfirmProvider labels={{ title: '', cancel: '取消', confirm: '确认' }}>
      <EventAlertsPanel
        channels={[]}
        stocks={[{ id: 1, symbol: '600519', name: '贵州茅台', market: 'CN' }]}
      />
    </ConfirmProvider>,
  )
}

beforeEach(() => {
  vi.mocked(fetchAPI).mockReset()
  mockResponses()
})
afterEach(cleanup)

describe('event alerts panel', () => {
  it('lists rules, health and recent hits with delivery status', async () => {
    renderPanel()

    expect(await screen.findByText('自选股公司事件')).toBeTruthy()
    expect(screen.getByText('全部自选股')).toBeTruthy()
    expect(screen.getAllByText('业绩预告').length).toBeGreaterThan(0)
    expect(screen.getByText('最近事件命中')).toBeTruthy()
    expect(await screen.findByText('贵州茅台 业绩预告：预增')).toBeTruthy()
    expect(screen.getAllByText(/渠道不可用/).length).toBeGreaterThan(0)
    expect(screen.getAllByText(/未配置启用的通知渠道/).length).toBeGreaterThan(0)
  })

  it('creates a rule with the selected scope, types and limits', async () => {
    renderPanel()
    await screen.findByText('自选股公司事件')

    fireEvent.click(screen.getByRole('button', { name: '新建事件提醒' }))
    fireEvent.change(screen.getByLabelText('规则名称'), { target: { value: '指定股票事件' } })
    fireEvent.click(screen.getByLabelText('机构调研'))
    fireEvent.click(screen.getByLabelText('指定股票'))
    fireEvent.click(screen.getByLabelText('600519 贵州茅台'))
    fireEvent.click(screen.getByRole('button', { name: '保存规则' }))

    await waitFor(() => {
      const call = vi.mocked(fetchAPI).mock.calls.find(([path, options]) => path === '/event-alerts' && options?.method === 'POST')
      expect(call).toBeTruthy()
      const body = JSON.parse(String(call![1]?.body))
      expect(body.name).toBe('指定股票事件')
      expect(body.scope).toBe('symbols')
      expect(body.symbols).toEqual(['600519'])
      expect(body.event_types).toContain('holder_trade')
      expect(body.event_types).toContain('institution_survey')
      expect(body.cooldown_minutes).toBe(60)
      expect(body.max_triggers_per_day).toBe(5)
    })
  })
})
