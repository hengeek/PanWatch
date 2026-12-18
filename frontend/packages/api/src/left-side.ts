import { fetchAPI } from './client'

export type LeftSideBoard =
  | 'pe_percentile'
  | 'low_composite'
  | 'low_60'
  | 'low_250'
  | 'low_1000'
  | 'drawdown_10'
  | 'drawdown_30'
  | 'drawdown_90'

export interface LeftSideSnapshot {
  snapshot_id: string
  status: 'queued' | 'running' | 'succeeded' | 'partial' | 'failed' | 'cancelled'
  phase: string
  message: string
  signal_date: string
  universe_total: number
  excluded_st_count: number
  excluded_new_listing_count: number
  excluded_delisted_count: number
  excluded_inactive_catalog_count: number
  universe_filter_source: string
  universe_filter_observed_at: string
  listing_filter_source: string
  min_listing_days: number
  fundamentals_checked: number
  fundamentals_errors: number
  pe_passed: number
  history_checked: number
  history_passed: number
  history_errors: number
  valuation_checked: number
  valuation_errors: number
  pe_percentile_passed: number
  pe_percentile_missing: number
  valuation_coverage: Record<string, unknown>
  consensus_checked: number
  consensus_errors: number
  risk_pending_count: number
  risk_checked_count: number
  risk_verified_count: number
  risk_errors: number
  universe_observed_at: string
  universe_source: string
  universe_age_seconds: number | null
  universe_stale: boolean
  universe_catalogs: Record<string, unknown>
  coverage_status: string
  coverage_expected_total: number | null
  coverage_source: string
  coverage_evidence_url: string
  coverage_evidence: string
  coverage_as_of: string
  coverage_checked_at: string
  coverage_checked_by: string
  lease_expires_at: string
  error_message: string
  parameters: Record<string, unknown>
  created_at: string
  updated_at: string
  finished_at: string
}

export interface LeftSideRankingItem {
  rank: number
  symbol: string
  name: string
  signal_date: string
  signal_close: number
  pe_ttm: number
  low_60: number | null
  low_250: number | null
  low_1000: number | null
  low_composite: number | null
  drawdown_10: number | null
  drawdown_30: number | null
  drawdown_90: number | null
  risk_status: string
  risk_checks: Array<{ key: string; status: string; message: string }>
  risk_checked_at: string
  risk_source: string
  admission_status: string
  pe_observed_at: string
  pe_source: string
  pe_percentile: number | null
  pe_percentile_window: number | null
  pe_percentile_samples: number | null
  pe_percentile_status: string
  pe_history_start: string
  pe_history_observed_at: string
  pe_history_value: number | null
  pe_history_source: string
  forward_pe: number | null
  peg: number | null
  consensus_eps: number | null
  consensus_year: number | null
  analyst_count: number | null
  consensus_source: string
  consensus_observed_at: string
  sample_start: string
  sample_end: string
  data_source: string
}

export interface LeftSideStatusResponse {
  current: LeftSideSnapshot | null
  latest_completed: LeftSideSnapshot | null
}

export interface LeftSideConsensus {
  status: 'ok' | 'unavailable' | 'low_coverage' | 'high_forward_pe'
  fiscal_year: number | null
  eps_avg: number | null
  analyst_count: number | null
  forward_pe: number | null
  peg: number | null
  source: string
  observed_at: string
}

export interface LeftSideReview {
  id: number
  snapshot_id: string
  symbol: string
  name: string
  security_status: string
  security_trading_status: string
  security_effective_at: string
  security_version: string
  security_checked_at: string
  security_valid_until: string
  security_source: string
  security_evidence_url: string
  security_evidence: string
  pe_status: string
  pe_verified_value: number | null
  pe_checked_at: string
  pe_source: string
  pe_evidence_url: string
  pe_evidence: string
  forward_pe: number | null
  peg: number | null
  consensus_eps: number | null
  consensus_year: number | null
  analyst_count: number | null
  consensus_source: string
  consensus_observed_at: string
  consensus: LeftSideConsensus
  financial_status: string
  financial_data: Record<string, unknown>
  financial_source: string
  financial_evidence_url: string
  financial_evidence: string
  quality_score: number | null
  provisional_quality_score: number | null
  provisional_earnings_score: number | null
  provisional_quality_status: string
  provisional_quality_missing: string[]
  financial_missing: string[]
  event_status: string
  event_category: string
  event_checked_at: string
  event_valid_until: string
  event_source: string
  event_evidence_url: string
  event_evidence: string
  review_status: string
  review_note: string
  reviewer_name: string
  version: number
  history?: Array<Record<string, unknown>>
}

export interface LeftSideAutoVerification {
  symbol: string
  signal_date: string
  checked_at: string
  source: string
  evidence_url: string
  patch: Partial<LeftSideReview>
  checks: Array<{ key: string; status: string; message: string }>
}

export interface LeftSideFinancialPrefill {
  symbol: string
  signal_date: string
  financial_status: 'needs_review'
  financial_data: Record<string, unknown>
  financial_source: string
  financial_evidence_url: string
  financial_evidence: string
  missing_fields: string[]
  field_reasons: Record<string, string>
  warnings: string[]
  cross_check: Record<string, unknown>
}

export type LeftSideScoreDimensionKey = 'low_position_score' | 'earnings_score' | 'trend_flow_score' | 'risk_safety_score'

export interface LeftSideScoreDataBasisDimension {
  sources: string[]
  available_fields: string[]
  missing_fields: string[]
  not_provided_fields: string[]
}

export type LeftSideScoreDataBasis = Partial<Record<LeftSideScoreDimensionKey, LeftSideScoreDataBasisDimension>>

export interface LeftSideAICandidateScore extends Record<string, unknown> {
  symbol?: string
  score_data_basis?: LeftSideScoreDataBasis
  score_data_basis_mode?: 'report_time' | 'current_state' | 'unavailable'
}

export interface LeftSideAIReport {
  report_id: string
  snapshot_id: string
  status: string
  report_version: string
  prompt_version: string
  input_fingerprint: string
  input_symbols: string[]
  model_label: string
  report: Record<string, unknown> & { candidate_scores?: LeftSideAICandidateScore[] }
  usage: Record<string, unknown>
  validation_status: string
  validation_errors: string[]
  error_message: string
  created_at: string
  finished_at: string
}

export interface LeftSidePlan {
  id: string
  snapshot_id: string
  report_id: string
  symbol: string
  name: string
  industry: string
  status: string
  entry_low: number
  entry_high: number
  budget: number | null
  quantity: number | null
  take_profit_rate: number
  target_price: number | null
  valid_until: string
  parameters: Record<string, unknown>
  approval_note: string
  version: number
  created_at?: string
  approved_at?: string
}

export interface LeftSideExperimentAccount {
  id: string
  name: string
  status: string
  starting_cash: number
  cash: number
  held_cost: number
  realized_pnl: number
  open_positions: number
  last_simulated_date: string
  starting_cash_editable: boolean
  /** Legacy response field; retained as optional for older servers. */
  starting_cash_locked?: boolean
  config: Record<string, unknown>
  created_at?: string
}

export interface LeftSideNotificationChannel {
  id: number
  name: string
  type: string
  is_default: boolean
}

export interface LeftSideNotificationSettings {
  enabled: boolean
  channel_ids: number[]
  channels: LeftSideNotificationChannel[]
}

export interface LeftSideExperimentPosition {
  id: number
  symbol: string
  name: string
  industry: string
  status: 'open' | 'closed' | string
  quantity: number
  entry_price: number
  entry_fee: number
  take_profit_price: number
  mark_price: number | null
  mark_date: string
  market_value: number | null
  unrealized_pnl: number | null
  holding_days: number
  opened_at: string
  closed_at: string | null
  exit_price: number | null
  exit_fee: number | null
  realized_pnl: number | null
}

export interface LeftSideExperimentTrade {
  id: number
  symbol: string
  side: 'buy' | 'sell' | string
  quantity: number
  price: number
  gross_amount: number
  fees: number
  reason: string
  quote_source: string
  quote_time: string
  created_at: string
}

export interface LeftSideExperimentAccountDetail {
  account: LeftSideExperimentAccount
  valuation: {
    market_value: number | null
    total_equity: number | null
    unrealized_pnl: number | null
    total_pnl: number | null
    valuation_complete: boolean
    as_of: string
    latest_complete_date: string
    missing_symbols: string[]
    max_drawdown_pct: number | null
    drawdown_snapshot_count: number
    drawdown_incomplete_count: number
    drawdown_from: string
    drawdown_as_of: string
  }
  positions: LeftSideExperimentPosition[]
  trades: LeftSideExperimentTrade[]
}

export interface LeftSideExperimentRunResult {
  account: LeftSideExperimentAccount
  trades_created: number
  buys_created: number
  sells_created: number
  take_profit_exits: string[]
  skipped: Array<{ symbol: string; reason: string }>
  processed_from: string
  processed_to: string
  last_simulated_date: string
  replay_complete: boolean
  data_errors: Array<{ symbol: string; reason: string }>
  signal_summary?: {
    scored_candidates: number
    score_qualified_candidates: number
    risk_qualified_candidates: number
    risk_blocked_candidates: number
    before_account_start: number
    not_yet_actionable: number
  }
}

export interface LeftSideBacktestRun {
  run_id: string
  status: string
  snapshot_ids: string[]
  config: Record<string, unknown>
  result: Record<string, unknown>
  error_message: string
  created_at: string
  finished_at: string
}

export interface LeftSideRankingResponse {
  risk_excluded_count?: number
  risk_exclusions?: Array<{ symbol: string; name: string; reasons: string[] }>
  snapshot_id: string
  signal_date?: string
  board: LeftSideBoard
  items: LeftSideRankingItem[]
  total: number
  offset: number
  limit: number
}

export const leftSideApi = {
  status: () => fetchAPI<LeftSideStatusResponse>('/strategy-lab/status'),
  snapshots: (offset = 0, limit = 100) => fetchAPI<{ items: LeftSideSnapshot[]; total: number; offset: number; limit: number }>(`/strategy-lab/snapshots?offset=${offset}&limit=${limit}`),
  refresh: () => fetchAPI<{ snapshot_id: string; status: string; reused: boolean }>('/strategy-lab/rankings/refresh', { method: 'POST' }),
  rankings: (board: LeftSideBoard, snapshotId: string, offset = 0, limit = 30, symbol = '') => {
    const query = new URLSearchParams({ board, offset: String(offset), limit: String(limit) })
    if (snapshotId) query.set('snapshot_id', snapshotId)
    if (symbol) query.set('symbol', symbol)
    return fetchAPI<LeftSideRankingResponse>(`/strategy-lab/rankings?${query.toString()}`)
  },
  cancel: (snapshotId: string) => fetchAPI<{ snapshot_id: string; status: string; cancelled: boolean }>(`/strategy-lab/rankings/${encodeURIComponent(snapshotId)}/cancel`, { method: 'POST' }),
  verifyCoverage: (snapshotId: string, payload: Record<string, unknown>) => fetchAPI<{ snapshot: LeftSideSnapshot; operator_attested: boolean; automatically_fetched_or_verified: boolean }>(`/strategy-lab/snapshots/${encodeURIComponent(snapshotId)}/coverage`, { method: 'PUT', body: JSON.stringify(payload) }),
  review: (snapshotId: string, symbol: string) => fetchAPI<LeftSideReview>(`/strategy-lab/reviews/${encodeURIComponent(snapshotId)}/${encodeURIComponent(symbol)}`),
  autoVerify: (snapshotId: string, symbol: string) => fetchAPI<LeftSideAutoVerification>(`/strategy-lab/reviews/${encodeURIComponent(snapshotId)}/${encodeURIComponent(symbol)}/auto-verification`, { method: 'POST', timeoutMs: 60_000 }),
  fetchFinancialPrefill: (snapshotId: string, symbol: string) => fetchAPI<LeftSideFinancialPrefill>(`/strategy-lab/reviews/${encodeURIComponent(snapshotId)}/${encodeURIComponent(symbol)}/financial-prefill`, { method: 'POST', timeoutMs: 120_000 }),
  updateReview: (snapshotId: string, symbol: string, payload: Record<string, unknown>) => fetchAPI<LeftSideReview>(`/strategy-lab/reviews/${encodeURIComponent(snapshotId)}/${encodeURIComponent(symbol)}`, { method: 'PUT', body: JSON.stringify(payload) }),
  reports: (snapshotId: string) => fetchAPI<{ items: LeftSideAIReport[] }>(`/strategy-lab/reports?snapshot_id=${encodeURIComponent(snapshotId)}`),
  generateReport: (snapshotId: string, symbols: string[]) => fetchAPI<{ report_id: string; status: string; reused: boolean }>(`/strategy-lab/reports/generate?snapshot_id=${encodeURIComponent(snapshotId)}`, { method: 'POST', body: JSON.stringify({ symbols }) }),
  report: (reportId: string) => fetchAPI<LeftSideAIReport>(`/strategy-lab/reports/${encodeURIComponent(reportId)}`),
  plans: (status = '') => fetchAPI<{ items: LeftSidePlan[] }>(`/strategy-lab/plans${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  createPlan: (payload: Record<string, unknown>) => fetchAPI<LeftSidePlan>('/strategy-lab/plans', { method: 'POST', body: JSON.stringify(payload) }),
  approvePlan: (planId: string, payload: Record<string, unknown>) => fetchAPI<LeftSidePlan>(`/strategy-lab/plans/${encodeURIComponent(planId)}/approve`, { method: 'POST', body: JSON.stringify(payload) }),
  cancelPlan: (planId: string, reason = '') => fetchAPI<LeftSidePlan>(`/strategy-lab/plans/${encodeURIComponent(planId)}/cancel`, { method: 'POST', body: JSON.stringify({ reason }) }),
  accounts: () => fetchAPI<{ items: LeftSideExperimentAccount[] }>('/strategy-lab/simulation/accounts'),
  createAccount: (payload: {
    name: string
    starting_cash: number
    commission_rate: number
    minimum_commission: number
    stamp_tax_rate: number
    transfer_fee_rate: number
  }) => fetchAPI<LeftSideExperimentAccount>('/strategy-lab/simulation/accounts', { method: 'POST', body: JSON.stringify(payload) }),
  updateAccountSettings: (accountId: string, payload: {
    starting_cash: number
    commission_rate: number
    minimum_commission: number
    stamp_tax_rate: number
    transfer_fee_rate: number
  }) => fetchAPI<LeftSideExperimentAccount>(`/strategy-lab/simulation/accounts/${encodeURIComponent(accountId)}/settings`, { method: 'PUT', body: JSON.stringify(payload) }),
  setAccountStatus: (accountId: string, status: 'active' | 'paused') => fetchAPI<LeftSideExperimentAccount>(`/strategy-lab/simulation/accounts/${encodeURIComponent(accountId)}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  resetAccount: (accountId: string) => fetchAPI<{ ok: boolean; account: LeftSideExperimentAccount }>(`/strategy-lab/simulation/accounts/${encodeURIComponent(accountId)}/reset`, { method: 'POST', body: JSON.stringify({}) }),
  notificationSettings: (accountId: string) => fetchAPI<LeftSideNotificationSettings>(`/strategy-lab/simulation/accounts/${encodeURIComponent(accountId)}/notifications`),
  updateNotificationSettings: (accountId: string, payload: Pick<LeftSideNotificationSettings, 'enabled' | 'channel_ids'>) => fetchAPI<LeftSideNotificationSettings>(`/strategy-lab/simulation/accounts/${encodeURIComponent(accountId)}/notifications`, { method: 'PUT', body: JSON.stringify(payload) }),
  testNotification: (accountId: string) => fetchAPI<{ ok: boolean }>(`/strategy-lab/simulation/accounts/${encodeURIComponent(accountId)}/notifications/test`, { method: 'POST', body: JSON.stringify({}) }),
  account: (accountId: string) => fetchAPI<LeftSideExperimentAccountDetail>(`/strategy-lab/simulation/accounts/${encodeURIComponent(accountId)}`),
  runAutomaticSimulation: (accountId: string) => fetchAPI<LeftSideExperimentRunResult>(`/strategy-lab/simulation/accounts/${encodeURIComponent(accountId)}/run-auto`, { method: 'POST', body: JSON.stringify({}) }),
  backtestReadiness: (snapshotIds: string[]) => fetchAPI<{ ready: boolean; snapshot_count: number; dates: string[]; issues: string[] }>('/strategy-lab/backtests/readiness', { method: 'POST', body: JSON.stringify({ snapshot_ids: snapshotIds }) }),
  runBacktest: (payload: Record<string, unknown>) => fetchAPI<LeftSideBacktestRun>('/strategy-lab/backtests/run', { method: 'POST', body: JSON.stringify(payload) }),
  backtests: (limit = 20) => fetchAPI<{ items: LeftSideBacktestRun[] }>(`/strategy-lab/backtests?limit=${limit}`),
  backtest: (runId: string) => fetchAPI<LeftSideBacktestRun>(`/strategy-lab/backtests/${encodeURIComponent(runId)}`),
}
