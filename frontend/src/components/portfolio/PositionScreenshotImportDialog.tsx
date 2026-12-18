import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { AlertTriangle, Check, ImagePlus, Search, SkipForward, Sparkles, X } from 'lucide-react'
import { fetchAPI } from '@panwatch/api'
import type { Account, SearchResult, Stock } from './types'
import { Button } from '@panwatch/base-ui/components/ui/button'
import { Input } from '@panwatch/base-ui/components/ui/input'
import { Label } from '@panwatch/base-ui/components/ui/label'
import { Badge } from '@panwatch/base-ui/components/ui/badge'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@panwatch/base-ui/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@panwatch/base-ui/components/ui/select'

interface ImportModel {
  id: number
  name: string
  model: string
  service_name: string
  service_id: number
  is_default: boolean
}

interface ExpectedPosition {
  id: number
  quantity: number
  cost_price: number
  invested_amount: number | null
}

interface CurrentPositionSnapshot extends ExpectedPosition {
  stock_id: number
}

interface ImportValues {
  quantity: number | null
  cost_price: number | null
  invested_amount: number | null
}

interface PreviewRow {
  row_key: string
  market: string | null
  symbol: string
  name: string
  asset_type: 'stock' | 'etf'
  currency: string | null
  currency_derived?: boolean
  resolution_source?: 'code' | 'name' | 'manual' | null
  values: ImportValues
  invested_amount_derived?: boolean
  raw_fields: Record<string, string>
  issues: string[]
  warnings?: string[]
  state: 'new' | 'update' | 'unchanged' | 'needs_review'
  review_confirmed?: boolean
  stock_id: number | null
  will_create_stock: boolean
  expected_position: ExpectedPosition | null
  position_values: ImportValues | null
  changed_fields: string[]
  selected: boolean
  search: string
  searchMarket?: 'CN' | 'HK' | 'US' | 'ALL'
  candidates: SearchResult[]
  editingInstrument?: boolean
}

interface PreviewResponse {
  account_id: number
  model_id: number
  model_name: string
  service_name: string
  missing_existing_count: number
  rows: Omit<PreviewRow, 'selected' | 'search' | 'searchMarket' | 'candidates'>[]
}

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  accounts: Account[]
  onApplied: () => void
  onToast: (message: string, type: 'success' | 'error') => void
}

const currencyForMarket = (market: string | null) => market === 'HK' ? 'HKD' : market === 'US' ? 'USD' : market === 'CN' ? 'CNY' : ''
const calculateInvestedAmount = (quantity: number | null, costPrice: number | null) => {
  if (quantity == null || costPrice == null || !Number.isInteger(quantity) || quantity <= 0 || !Number.isFinite(costPrice) || costPrice <= 0) return null
  const match = String(costPrice).toLowerCase().match(/^([+-]?)(\d+)(?:\.(\d*))?(?:e([+-]?\d+))?$/)
  if (!match) return null
  let digits = `${match[2]}${match[3] || ''}`
  let scale = (match[3] || '').length - Number(match[4] || 0)
  if (scale < 0) {
    digits += '0'.repeat(-scale)
    scale = 0
  }
  try {
    const quantityInteger = BigInt(String(quantity))
    const costInteger = BigInt(`${match[1]}${digits}`)
    const denominator = 10n ** BigInt(scale)
    const cents = (quantityInteger * costInteger * 100n + denominator / 2n) / denominator
    const amount = Number(cents) / 100
    return Number.isFinite(amount) ? amount : null
  } catch {
    return null
  }
}
const identityIssues = new Set([
  '市场无法确认',
  '证券代码无法确认',
  '标的未能唯一匹配，请手动搜索并选择',
  '识别市场与标的目录不一致，已按唯一匹配结果调整，请核对',
  '识别代码与名称匹配结果不一致，请核对',
  '识别名称与证券代码不一致，请核对标的',
])
const hasIdentityIssue = (row: PreviewRow) => row.issues.some(issue => identityIssues.has(issue))
const modelWarnings = (row: PreviewRow) => row.warnings ?? []

const readFileAsBase64 = (file: File) => new Promise<string>((resolve, reject) => {
  const reader = new FileReader()
  reader.onerror = () => reject(new Error('file_read_failed'))
  reader.onload = () => {
    const result = typeof reader.result === 'string' ? reader.result : ''
    resolve(result.split(',', 2)[1] || '')
  }
  reader.readAsDataURL(file)
})

export function PositionScreenshotImportDialog({ open, onOpenChange, accounts, onApplied, onToast }: Props) {
  const { t, i18n } = useTranslation('configuration')
  const tr = (key: string, options?: Record<string, unknown>) => t(`stocksPage.screenshotImport.${key}` as any, options as any)
  const issueKeys: Record<string, string> = {
    '市场无法确认': 'marketUnknown',
    '证券代码无法确认': 'symbolUnknown',
    '标的未能唯一匹配，请手动搜索并选择': 'instrumentUnmatched',
    '识别市场与标的目录不一致，已按唯一匹配结果调整，请核对': 'marketMismatch',
    '识别代码与名称匹配结果不一致，请核对': 'symbolMismatch',
    '识别名称与证券代码不一致，请核对标的': 'nameMismatch',
    '持有数量无法识别': 'quantityUnknown',
    '持有数量不是正整数，当前持仓不支持碎股': 'quantityFractional',
    '截图显示持有数量为 0，请手动处理清仓，不会自动导入': 'quantityZero',
    '每股成本无法识别或不是正数': 'costInvalid',
    '币种无法确认，请核对数值单位': 'currencyUnknown',
    '新增持仓需要持有数量': 'quantityRequired',
    '新增持仓需要每股成本': 'costRequired',
    '截图中存在重复标的行': 'duplicate',
    '模型返回的行格式无效': 'invalidRow',
  }
  const issueText = (issue: string) => {
    const currencyMismatch = issue.match(/^识别币种为 ([A-Z]+)，该市场按 ([A-Z]+) 记账，请核对数值单位$/)
    if (currencyMismatch) return tr('issues.currencyMismatch', { recognized: currencyMismatch[1], expected: currencyMismatch[2] })
    const key = issueKeys[issue]
    return key ? tr(`issues.${key}`) : issue
  }
  const [models, setModels] = useState<ImportModel[]>([])
  const [accountId, setAccountId] = useState<string>('')
  const [modelId, setModelId] = useState<string>('')
  const [file, setFile] = useState<File | null>(null)
  const [previewUrl, setPreviewUrl] = useState('')
  const [rows, setRows] = useState<PreviewRow[]>([])
  const [previewComplete, setPreviewComplete] = useState(false)
  const [previewMeta, setPreviewMeta] = useState<{ model_name: string; service_name: string } | null>(null)
  const [missingExistingCount, setMissingExistingCount] = useState(0)
  const [loadingModels, setLoadingModels] = useState(false)
  const [recognizing, setRecognizing] = useState(false)
  const [applying, setApplying] = useState(false)
  const [refreshingSnapshot, setRefreshingSnapshot] = useState(false)
  const [needsSnapshotRefresh, setNeedsSnapshotRefresh] = useState(false)
  const [error, setError] = useState('')
  const fileInput = useRef<HTMLInputElement>(null)
  const searchTimers = useRef<Record<string, ReturnType<typeof setTimeout>>>({})
  const searchRevisions = useRef<Record<string, number>>({})

  useEffect(() => {
    if (!open) return
    setAccountId(previous => previous || (accounts[0] ? String(accounts[0].id) : ''))
    setLoadingModels(true)
    void fetchAPI<ImportModel[]>('/portfolio/import/models')
      .then(list => {
        setModels(list)
        setModelId(previous => previous || String(list.find(item => item.is_default)?.id ?? list[0]?.id ?? ''))
      })
      .catch(() => setError(tr('modelsFailed')))
      .finally(() => setLoadingModels(false))
  }, [open, accounts, t])

  useEffect(() => {
    if (!file) { setPreviewUrl(''); return }
    const url = URL.createObjectURL(file)
    setPreviewUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [file])

  useEffect(() => () => {
    Object.values(searchTimers.current).forEach(clearTimeout)
  }, [])

  const selectedModel = useMemo(() => models.find(model => String(model.id) === modelId), [models, modelId])
  const currentAccount = useMemo(() => accounts.find(account => String(account.id) === accountId), [accounts, accountId])
  const visibleRows = rows.filter(row => row.state !== 'unchanged')
  const unchangedRowsCount = rows.length - visibleRows.length

  const updateRow = (rowKey: string, update: Partial<PreviewRow>) => {
    setRows(previous => previous.map(row => row.row_key === rowKey ? { ...row, ...update } : row))
  }

  const updateValue = (row: PreviewRow, field: keyof ImportValues, rawValue: string) => {
    const value = rawValue === '' ? null : Number(rawValue)
    const values = { ...row.values, [field]: value }
    let investedAmountDerived = row.invested_amount_derived
    let issues = row.issues
    if (field === 'invested_amount') {
      investedAmountDerived = false
    } else if (field === 'quantity') {
      const validQuantity = value != null && Number.isInteger(value) && value > 0
      if (validQuantity) {
        issues = issues.filter(issue => ![
          '持有数量无法识别',
          '持有数量不是正整数，当前持仓不支持碎股',
          '截图显示持有数量为 0，请手动处理清仓，不会自动导入',
          '新增持仓需要持有数量',
        ].includes(issue))
      }
    } else if (field === 'cost_price') {
      if (value != null && Number.isFinite(value) && value > 0) {
        issues = issues.filter(issue => issue !== '每股成本无法识别或不是正数' && issue !== '新增持仓需要每股成本')
      }
    }
    if ((field === 'quantity' || field === 'cost_price') && (investedAmountDerived || row.values.invested_amount == null)) {
      const hasScreenshotValue = values.quantity != null || values.cost_price != null
      const quantity = values.quantity ?? row.position_values?.quantity ?? null
      const costPrice = values.cost_price ?? row.position_values?.cost_price ?? null
      values.invested_amount = hasScreenshotValue ? calculateInvestedAmount(quantity, costPrice) : null
      investedAmountDerived = hasScreenshotValue && values.invested_amount != null
    }
    const changedFields = (['quantity', 'cost_price', 'invested_amount'] as const).filter(name => {
      const next = values[name]
      const old = row.position_values?.[name]
      return next != null && (old == null || next !== old)
    })
    const warnings = modelWarnings(row)
    const reviewConfirmed = warnings.length ? false : row.review_confirmed
    const state: PreviewRow['state'] = issues.length || (warnings.length > 0 && !reviewConfirmed)
      ? 'needs_review'
      : !row.expected_position ? 'new' : changedFields.length ? 'update' : 'unchanged'
    updateRow(row.row_key, { values, invested_amount_derived: investedAmountDerived, issues, changed_fields: changedFields, review_confirmed: reviewConfirmed, state })
  }

  const chooseFile = (next: File | undefined) => {
    if (!next) return
    setError('')
    setNeedsSnapshotRefresh(false)
    setRows([])
    setPreviewComplete(false)
    setPreviewMeta(null)
    setFile(next)
  }

  const recognize = async () => {
    if (!file || !accountId || !modelId) return
    setRecognizing(true)
    setError('')
    setPreviewComplete(false)
    setNeedsSnapshotRefresh(false)
    try {
      const imageBase64 = await readFileAsBase64(file)
      const response = await fetchAPI<PreviewResponse>(`/portfolio/import/preview?account_id=${accountId}`, {
        method: 'POST',
        timeoutMs: 120_000,
        body: JSON.stringify({
          model_id: Number(modelId),
          image_mime_type: file.type,
          language: i18n.language.toLowerCase().startsWith('en') ? 'en-US' : 'zh-CN',
          image_base64: imageBase64,
        }),
      })
      setPreviewMeta({ model_name: response.model_name, service_name: response.service_name })
      setMissingExistingCount(response.missing_existing_count)
      const previewRows = response.rows.map(row => {
        const identityNeedsReview = row.issues.some(issue => identityIssues.has(issue))
        const searchMarket: PreviewRow['searchMarket'] = row.market
          ? identityNeedsReview ? 'ALL' : row.market as 'CN' | 'HK' | 'US'
          : 'CN'
        const search = !row.market ? row.name || row.symbol : ''
        return {
          ...row,
          warnings: row.warnings ?? [],
          selected: row.state === 'new' || row.state === 'update',
          review_confirmed: false,
          search,
          searchMarket,
          candidates: [],
          editingInstrument: false,
        }
      })
      setRows(previewRows)
      previewRows.filter(row => !row.market && row.search).forEach(row => {
        const revision = (searchRevisions.current[row.row_key] || 0) + 1
        searchRevisions.current[row.row_key] = revision
        void fetchAPI<SearchResult[]>(`/stocks/search?q=${encodeURIComponent(row.search)}&market=CN`)
          .then(candidates => {
            if (searchRevisions.current[row.row_key] === revision) updateRow(row.row_key, { candidates })
          })
          .catch(() => {
            if (searchRevisions.current[row.row_key] === revision) updateRow(row.row_key, { candidates: [] })
          })
      })
      setPreviewComplete(true)
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : tr('recognizeFailed'))
    } finally {
      setRecognizing(false)
    }
  }

  const searchInstrument = (row: PreviewRow, query: string) => {
    updateRow(row.row_key, { search: query })
    const previousTimer = searchTimers.current[row.row_key]
    if (previousTimer) clearTimeout(previousTimer)
    const revision = (searchRevisions.current[row.row_key] || 0) + 1
    searchRevisions.current[row.row_key] = revision
    if (query.trim().length < 1) { updateRow(row.row_key, { candidates: [] }); return }
    searchTimers.current[row.row_key] = setTimeout(() => {
      const searchMarket = row.searchMarket ?? row.market ?? 'CN'
      const marketQuery = searchMarket === 'ALL' ? '' : `&market=${encodeURIComponent(searchMarket)}`
      void fetchAPI<SearchResult[]>(`/stocks/search?q=${encodeURIComponent(query)}${marketQuery}`)
        .then(candidates => {
          if (searchRevisions.current[row.row_key] === revision) updateRow(row.row_key, { candidates })
        })
        .catch(() => {
          if (searchRevisions.current[row.row_key] === revision) updateRow(row.row_key, { candidates: [] })
        })
    }, 250)
  }

  const selectInstrument = async (row: PreviewRow, item: SearchResult) => {
    if (refreshingSnapshot) return
    const pendingSearch = searchTimers.current[row.row_key]
    if (pendingSearch) clearTimeout(pendingSearch)
    searchRevisions.current[row.row_key] = (searchRevisions.current[row.row_key] || 0) + 1
    try {
      const stocks = await fetchAPI<Stock[]>('/stocks')
      const watched = stocks.find(stock => stock.symbol === item.symbol && stock.market === item.market)
      const expected = watched
        ? await fetchAPI<ExpectedPosition | null>(`/portfolio/import/position-snapshot?account_id=${accountId}&stock_id=${watched.id}`)
        : null
      const currencyIssuePattern = /^识别币种为 ([A-Z]+)，该市场按 ([A-Z]+) 记账，请核对数值单位$/
      const issues = row.issues.filter(issue => !identityIssues.has(issue) && !currencyIssuePattern.test(issue))
      const useMarketCurrency = row.currency_derived || !row.currency
      const currency = useMarketCurrency ? currencyForMarket(item.market) || null : row.currency
      const expectedCurrency = currencyForMarket(item.market)
      if (currency && expectedCurrency && currency !== expectedCurrency) {
        issues.push(`识别币种为 ${currency}，该市场按 ${expectedCurrency} 记账，请核对数值单位`)
      }
      const positionValues = expected ? { quantity: expected.quantity, cost_price: expected.cost_price, invested_amount: expected.invested_amount } : null
      const changedFields = (['quantity', 'cost_price', 'invested_amount'] as const).filter(field => {
        const next = row.values[field]
        const old = positionValues?.[field]
        return next != null && (old == null || next !== old)
      })
      updateRow(row.row_key, {
        market: item.market,
        symbol: item.symbol,
        name: item.name,
        asset_type: item.asset_type || 'stock',
        currency,
        currency_derived: useMarketCurrency && currency != null,
        resolution_source: 'manual',
        stock_id: watched?.id ?? null,
        will_create_stock: !watched,
        expected_position: expected,
        position_values: positionValues,
        changed_fields: changedFields,
        selected: true,
        issues,
        review_confirmed: false,
        state: issues.length || modelWarnings(row).length ? 'needs_review' : !expected ? 'new' : changedFields.length ? 'update' : 'unchanged',
        search: `${item.symbol} ${item.name}`,
        searchMarket: item.market as 'CN' | 'HK' | 'US',
        candidates: [],
        editingInstrument: false,
      })
    } catch {
      onToast(tr('searchFailed'), 'error')
    }
  }

  const confirmMarketCurrency = (row: PreviewRow) => {
    const currency = currencyForMarket(row.market)
    if (!currency) return
    const issues = row.issues.filter(issue =>
      issue !== '币种无法确认，请核对数值单位'
      && !/^识别币种为 ([A-Z]+)，该市场按 ([A-Z]+) 记账，请核对数值单位$/.test(issue),
    )
    const state: PreviewRow['state'] = issues.length || modelWarnings(row).length
      ? 'needs_review'
      : !row.expected_position ? 'new' : row.changed_fields.length ? 'update' : 'unchanged'
    updateRow(row.row_key, { currency, currency_derived: true, issues, review_confirmed: false, state })
  }

  const confirmRowReview = (row: PreviewRow) => {
    const state: PreviewRow['state'] = row.issues.length
      ? 'needs_review'
      : !row.expected_position ? 'new' : row.changed_fields.length ? 'update' : 'unchanged'
    updateRow(row.row_key, { review_confirmed: true, state })
  }

  const changeInstrument = (row: PreviewRow, editing: boolean) => {
    const pendingSearch = searchTimers.current[row.row_key]
    if (pendingSearch) clearTimeout(pendingSearch)
    searchRevisions.current[row.row_key] = (searchRevisions.current[row.row_key] || 0) + 1
    updateRow(row.row_key, { editingInstrument: editing, search: '', candidates: [] })
  }

  const canApply = (row: PreviewRow) => {
    if (refreshingSnapshot) return false
    if (row.state === 'unchanged') return false
    if (!row.selected || !row.market || !row.symbol || !row.name) return false
    if (row.issues.length > 0) return false
    if (modelWarnings(row).length > 0 && !row.review_confirmed) return false
    if (row.stock_id == null && !row.will_create_stock && row.expected_position == null) return false
    if (row.values.quantity == null && !row.expected_position) return false
    if (row.values.cost_price == null && !row.expected_position) return false
    if (row.values.quantity != null && (!Number.isInteger(row.values.quantity) || row.values.quantity <= 0)) return false
    if (row.values.cost_price != null && (!Number.isFinite(row.values.cost_price) || row.values.cost_price <= 0)) return false
    if (row.values.invested_amount != null && (!Number.isFinite(row.values.invested_amount) || row.values.invested_amount < 0)) return false
    return true
  }

  const refreshPositionSnapshots = async (targetAccountId = accountId): Promise<boolean> => {
    setRefreshingSnapshot(true)
    try {
      const [stocks, positions] = await Promise.all([
        fetchAPI<Stock[]>('/stocks'),
        fetchAPI<CurrentPositionSnapshot[]>(`/positions?account_id=${targetAccountId}`),
      ])
      const stocksByTicker = new Map(stocks.map(stock => [`${stock.market}:${stock.symbol.toUpperCase()}`, stock]))
      const positionsByStock = new Map(positions.map(position => [position.stock_id, position]))
      const representedStockIds = new Set<number>()
      rows.forEach(row => {
        if (!row.market || !row.symbol) return
        const stock = stocksByTicker.get(`${row.market}:${row.symbol.toUpperCase()}`)
        if (stock) representedStockIds.add(stock.id)
      })
      setRows(previous => previous.map(row => {
        if (!row.market || !row.symbol) return row
        const stock = stocksByTicker.get(`${row.market}:${row.symbol.toUpperCase()}`)
        if (!stock && row.stock_id == null && !row.will_create_stock) return row
        const current = stock ? positionsByStock.get(stock.id) : undefined
        const expected: ExpectedPosition | null = current ? {
          id: current.id,
          quantity: current.quantity,
          cost_price: current.cost_price,
          invested_amount: current.invested_amount,
        } : null
        const positionValues = expected ? {
          quantity: expected.quantity,
          cost_price: expected.cost_price,
          invested_amount: expected.invested_amount,
        } : null
        const changedFields = (['quantity', 'cost_price', 'invested_amount'] as const).filter(field => {
          const next = row.values[field]
          const old = positionValues?.[field]
          return next != null && (old == null || next !== old)
        })
        const reviewConfirmed = false
        const state: PreviewRow['state'] = row.issues.length || modelWarnings(row).length
          ? 'needs_review'
          : !expected ? 'new' : changedFields.length ? 'update' : 'unchanged'
        return {
          ...row,
          stock_id: stock?.id ?? null,
          will_create_stock: !stock && (row.will_create_stock || row.stock_id != null),
          expected_position: expected,
          position_values: positionValues,
          changed_fields: changedFields,
          review_confirmed: reviewConfirmed,
          state,
        }
      }))
      setMissingExistingCount(positions.filter(position => !representedStockIds.has(position.stock_id)).length)
      setNeedsSnapshotRefresh(false)
      setError('')
      onToast(tr('differencesRefreshed'), 'success')
      return true
    } catch {
      setError(tr('snapshotRefreshFailed'))
      return false
    } finally {
      setRefreshingSnapshot(false)
    }
  }

  const changeTargetAccount = (nextAccountId: string) => {
    if (!nextAccountId || nextAccountId === accountId) return
    const previousAccountId = accountId
    setAccountId(nextAccountId)
    if (!previewComplete) return
    setError('')
    void refreshPositionSnapshots(nextAccountId).then(refreshed => {
      if (!refreshed) setAccountId(previousAccountId)
    })
  }

  const apply = async () => {
    const selected = rows.filter(canApply)
    if (!selected.length) return
    setApplying(true)
    setError('')
    try {
      await fetchAPI('/portfolio/import/apply', {
        method: 'POST',
        timeoutMs: 30_000,
        body: JSON.stringify({
          account_id: Number(accountId),
          items: selected.map(row => ({
            market: row.market,
            symbol: row.symbol,
            name: row.name,
            asset_type: row.asset_type,
            stock_id: row.stock_id,
            values: row.values,
            expected_position: row.expected_position,
          })),
        }),
      })
      onToast(tr('applied', { count: selected.length }), 'success')
      onApplied()
      onOpenChange(false)
    } catch (cause) {
      // Keep the reviewed values and let the user refresh only the position snapshots.
      setError(cause instanceof Error ? cause.message : tr('applyFailed'))
      setNeedsSnapshotRefresh(true)
    } finally {
      setApplying(false)
    }
  }

  const close = (next: boolean) => {
    if (recognizing || applying) return
    if (!next) {
      setRows([])
      setFile(null)
      setPreviewComplete(false)
      setPreviewMeta(null)
      setNeedsSnapshotRefresh(false)
      setError('')
    }
    onOpenChange(next)
  }

  const stateLabel = (state: PreviewRow['state']) => tr(`states.${state}`)

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="max-h-[92vh] max-w-6xl overflow-y-auto scrollbar">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Sparkles className="h-4 w-4" />{tr('title')}</DialogTitle>
          <DialogDescription>{tr('description')}</DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 lg:grid-cols-[250px_minmax(0,1fr)]">
          <div className="space-y-4">
            <div>
              <Label>{tr('account')}</Label>
              <Select value={accountId} onValueChange={changeTargetAccount} disabled={recognizing || applying || refreshingSnapshot}>
                <SelectTrigger><SelectValue placeholder={tr('account')} /></SelectTrigger>
                <SelectContent>{accounts.map(account => <SelectItem key={account.id} value={String(account.id)}>{account.name}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            <div>
              <Label>{tr('model')}</Label>
              <Select value={modelId} onValueChange={setModelId} disabled={previewComplete || loadingModels}>
                <SelectTrigger><SelectValue placeholder={tr('chooseModel')} /></SelectTrigger>
                <SelectContent>{models.map(model => <SelectItem key={model.id} value={String(model.id)}>{model.name} · {model.service_name}</SelectItem>)}</SelectContent>
              </Select>
            </div>
            {selectedModel && <p className="rounded-md border border-border/50 bg-muted/30 p-2 text-xs text-muted-foreground">{tr('sentTo', { model: selectedModel.name, service: selectedModel.service_name })}</p>}
            <p className="text-xs text-muted-foreground">{tr('privacy')}</p>

            {!previewComplete && <>
              <input ref={fileInput} type="file" accept="image/png,image/jpeg,image/webp" className="sr-only" onChange={event => { chooseFile(event.target.files?.[0]); event.currentTarget.value = '' }} />
              <button type="button" onClick={() => fileInput.current?.click()} className="flex min-h-36 w-full flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border bg-muted/20 p-4 text-sm text-muted-foreground hover:bg-muted/40">
                <ImagePlus className="h-6 w-6" />
                <span>{file?.name || tr('chooseImage')}</span>
                <span className="text-xs">{tr('imageLimits')}</span>
              </button>
              {file && previewUrl && <img src={previewUrl} alt={tr('imagePreview')} className="max-h-56 w-full rounded-md border border-border/50 object-contain" />}
              <Button className="w-full" onClick={() => void recognize()} disabled={!file || !accountId || !modelId || recognizing || loadingModels}>
                {recognizing ? tr('recognizing') : tr('recognize')}
              </Button>
            </>}

            {previewComplete && previewMeta && <div className="space-y-2 rounded-md border border-border/50 p-3 text-xs">
              <div className="font-medium">{tr('recognizedBy', { model: previewMeta.model_name, service: previewMeta.service_name })}</div>
              <div>{tr('account')}: {currentAccount?.name}</div>
              <div>{tr('unlistedCount', { count: missingExistingCount })}</div>
              <div className="flex gap-2 pt-1">
                <Button variant="outline" size="sm" onClick={() => { setRows([]); setPreviewComplete(false); setPreviewMeta(null); setNeedsSnapshotRefresh(false); setError('') }}>{tr('chooseAnother')}</Button>
              </div>
            </div>}
          </div>

          <div className="min-w-0 space-y-3">
            {previewUrl && previewComplete && <div className="flex items-center gap-2 rounded-md border border-border/50 p-2 text-xs text-muted-foreground"><img src={previewUrl} alt={tr('imagePreview')} className="h-14 w-20 rounded object-cover" />{tr('compareWithScreenshot')}</div>}
            {previewComplete && rows.length === 0 && <div className="rounded-lg border border-border/50 p-6 text-center text-sm text-muted-foreground">{tr('noRows')}</div>}
            {previewComplete && unchangedRowsCount > 0 && <p className="rounded-md border border-border/50 bg-muted/20 px-3 py-2 text-sm text-muted-foreground">{tr('unchangedRowsHidden', { count: unchangedRowsCount })}</p>}
            {visibleRows.map(row => {
              const hasExisting = Boolean(row.expected_position)
              const warnings = modelWarnings(row)
              const valid = canApply(row)
              const canChangeInstrument = Boolean(row.market && row.symbol && !hasIdentityIssue(row))
              const currencyNeedsConfirmation = row.issues.some(issue =>
                issue === '币种无法确认，请核对数值单位'
                || /^识别币种为 ([A-Z]+)，该市场按 ([A-Z]+) 记账，请核对数值单位$/.test(issue),
              )
              return <section key={row.row_key} className={`rounded-lg border p-3 ${row.selected ? 'border-primary/50 bg-primary/[0.03]' : 'border-border/50'}`}>
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-2">
                    <input type="checkbox" checked={row.selected} onChange={event => updateRow(row.row_key, { selected: event.target.checked })} aria-label={tr('includeRow', { symbol: row.symbol || row.row_key })} />
                    {row.market && <Badge variant="outline">{row.market}</Badge>}
                    <span className="truncate font-medium">{row.symbol || tr('unknownInstrument')}</span>
                    <span className="truncate text-sm text-muted-foreground">{row.name}</span>
                    {row.currency && <Badge variant="outline">{row.currency}</Badge>}
                    {canChangeInstrument && !row.editingInstrument && <Button type="button" variant="ghost" size="sm" className="h-7 shrink-0 px-2 text-xs" onClick={() => changeInstrument(row, true)} disabled={refreshingSnapshot}>{tr('changeInstrument')}</Button>}
                  </div>
                  <Badge variant={row.state === 'needs_review' ? 'destructive' : 'secondary'}>{stateLabel(row.state)}</Badge>
                </div>

                {row.resolution_source === 'name' && <p className="mt-2 text-xs text-muted-foreground">{tr('resolvedByName')}</p>}
                {row.currency_derived && row.currency && <p className="mt-1 text-xs text-muted-foreground">{tr('currencyFromMarket', { market: row.market, currency: row.currency })}</p>}

                {((!row.stock_id && !row.will_create_stock && !row.expected_position) || hasIdentityIssue(row) || row.editingInstrument) && <div className="relative mt-3 space-y-2">
                  <div className="flex flex-col gap-2 sm:flex-row">
                    <div className="flex min-w-0 flex-1 items-center gap-2"><Search className="h-4 w-4 shrink-0 text-muted-foreground" /><Input aria-label={tr('searchInstrument')} className="min-w-0 flex-1" autoFocus={row.editingInstrument} value={row.search} onChange={event => void searchInstrument(row, event.target.value)} placeholder={tr('searchInstrument')} disabled={refreshingSnapshot} /></div>
                    <Select value={row.searchMarket ?? row.market ?? 'CN'} onValueChange={value => {
                      const searchMarket = value as PreviewRow['searchMarket']
                      const nextRow = { ...row, searchMarket }
                      updateRow(row.row_key, { searchMarket })
                      if (row.search) searchInstrument(nextRow, row.search)
                    }} disabled={refreshingSnapshot}>
                      <SelectTrigger aria-label={tr('searchMarket')} className="w-full sm:w-36"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="CN">{tr('markets.CN')}</SelectItem>
                        <SelectItem value="HK">{tr('markets.HK')}</SelectItem>
                        <SelectItem value="US">{tr('markets.US')}</SelectItem>
                        <SelectItem value="ALL">{tr('markets.ALL')}</SelectItem>
                      </SelectContent>
                    </Select>
                    {row.editingInstrument && canChangeInstrument && <Button type="button" variant="ghost" size="sm" onClick={() => changeInstrument(row, false)} disabled={refreshingSnapshot}>{tr('cancelInstrumentChange')}</Button>}
                  </div>
                  {row.candidates.length > 0 && <div className="scrollbar absolute z-10 mt-1 max-h-44 w-full overflow-y-auto rounded-md border border-border bg-popover text-popover-foreground shadow-lg">
                    {row.candidates.map(candidate => <button key={`${candidate.market}:${candidate.symbol}`} type="button" className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm hover:bg-accent focus-visible:bg-accent focus-visible:outline-none disabled:pointer-events-none disabled:opacity-50" onClick={() => void selectInstrument(row, candidate)} disabled={refreshingSnapshot}><span className="font-mono">{candidate.symbol}</span><span>{candidate.name}</span><span className="ml-auto text-xs text-muted-foreground">{candidate.market}</span></button>)}
                  </div>}
                </div>}
                {row.will_create_stock && <p className="mt-2 text-xs text-muted-foreground">{tr('willAddToWatchlist')}</p>}

                <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
                  {(['quantity', 'cost_price', 'invested_amount'] as const).map(field => {
                    const oldValue = row.position_values?.[field]
                    const nextValue = row.values[field]
                    return <label key={field} className="min-w-0 space-y-1 text-xs text-muted-foreground">
                      <span className="flex justify-between gap-1"><span>{tr(`fields.${field}`)}</span>{field !== 'quantity' && <span>{row.currency || currencyForMarket(row.market)}</span>}</span>
                      <Input
                        type="number"
                        min={field === 'quantity' ? 1 : field === 'invested_amount' ? 0 : 0.000001}
                        step={field === 'quantity' ? 1 : 'any'}
                        inputMode={field === 'quantity' ? 'numeric' : 'decimal'}
                        value={nextValue ?? ''}
                        placeholder={oldValue == null ? tr('notShown') : String(oldValue)}
                        onChange={event => updateValue(row, field, event.target.value)}
                        aria-label={tr(`fields.${field}`)}
                      />
                      {field === 'invested_amount' && row.invested_amount_derived && <span className="block truncate text-[11px] text-muted-foreground">{tr('investedAmountDerived')}</span>}
                      {hasExisting && <span className="block truncate">{tr('oldValue', { value: oldValue == null ? tr('notShown') : oldValue })} → {nextValue == null ? tr('keepExisting') : nextValue}</span>}
                    </label>
                  })}
                </div>

                {warnings.length > 0 && <div className="mt-2 space-y-2 rounded-md bg-amber-50 p-2 text-xs text-amber-800 dark:bg-amber-950/30 dark:text-amber-200">
                  <div className="space-y-1">{warnings.map((warning, index) => <div key={`${warning}-${index}`} className="flex items-start gap-1"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />{issueText(warning)}</div>)}</div>
                  {row.review_confirmed
                    ? <p>{tr('reviewConfirmed')}</p>
                    : <Button variant="outline" size="sm" onClick={() => confirmRowReview(row)}>{tr('confirmReviewedRow')}</Button>}
                </div>}
                {row.issues.length > 0 && <div className="mt-2 space-y-1 text-xs text-amber-700 dark:text-amber-300">{row.issues.map((issue, index) => <div key={`${issue}-${index}`} className="flex items-start gap-1"><AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />{issueText(issue)}</div>)}</div>}
                {currencyNeedsConfirmation && row.market && <div className="mt-2"><Button variant="outline" size="sm" onClick={() => confirmMarketCurrency(row)}>{tr('confirmMarketCurrency', { currency: currencyForMarket(row.market) })}</Button></div>}
                {Object.keys(row.raw_fields).length > 0 && <details className="mt-2 text-xs text-muted-foreground"><summary className="cursor-pointer">{tr('recognizedFields')}</summary><dl className="mt-1 grid grid-cols-2 gap-1">{Object.entries(row.raw_fields).map(([key, value]) => <div key={key}><dt className="inline">{key}: </dt><dd className="inline">{value}</dd></div>)}</dl></details>}
                {row.selected && !valid && <p className="mt-2 text-xs text-destructive">{warnings.length > 0 && !row.review_confirmed && row.issues.length === 0 ? tr('rowNeedsReview') : tr('rowNeedsCorrection')}</p>}
                <div className="mt-2 flex justify-end"><Button variant="ghost" size="sm" onClick={() => updateRow(row.row_key, { selected: !row.selected })}>{row.selected ? <X className="mr-1 h-3 w-3" /> : <SkipForward className="mr-1 h-3 w-3" />}{row.selected ? tr('skipRow') : tr('includeRowAction')}</Button></div>
              </section>
            })}
            {previewComplete && visibleRows.length > 0 && <div className="sticky bottom-0 flex justify-end gap-2 border-t border-border bg-background/95 py-3 backdrop-blur">
              <Button variant="ghost" onClick={() => close(false)} disabled={applying}>{tr('cancel')}</Button>
              <Button onClick={() => void apply()} disabled={!rows.some(canApply) || applying}>{applying ? tr('applying') : <><Check className="mr-1 h-4 w-4" />{tr('applySelected', { count: rows.filter(canApply).length })}</>}</Button>
            </div>}
          </div>
        </div>
        {error && <div role="alert" className="flex flex-wrap items-center justify-between gap-2 rounded-md bg-destructive/10 p-3 text-sm text-destructive">
          <span>{error}</span>
          {needsSnapshotRefresh && <Button variant="outline" size="sm" onClick={() => void refreshPositionSnapshots()} disabled={refreshingSnapshot || applying}>
            {refreshingSnapshot ? tr('refreshingDifferences') : tr('refreshDifferences')}
          </Button>}
        </div>}
      </DialogContent>
    </Dialog>
  )
}
