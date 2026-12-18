import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { fetchAPI } from '@panwatch/api'
import { Button } from '@panwatch/base-ui/components/ui/button'
import { Input } from '@panwatch/base-ui/components/ui/input'
import { Label } from '@panwatch/base-ui/components/ui/label'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@panwatch/base-ui/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@panwatch/base-ui/components/ui/select'
import type { Account, Stock } from './types'

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  stocks: Stock[]
  accounts: Account[]
  onApplied: () => void
  onToast: (message: string, type: 'success' | 'error') => void
  marketBadge: (market: string) => { label: string; style: string }
}

interface BatchPositionRow {
  cost_price: string
  quantity: string
}

export function BatchPositionDialog({ open, onOpenChange, stocks, accounts, onApplied, onToast, marketBadge }: Props) {
  const { t: stockT } = useTranslation('configuration')
  const [accountId, setAccountId] = useState('')
  const [rows, setRows] = useState<Record<number, BatchPositionRow>>({})
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setAccountId(accounts[0] ? String(accounts[0].id) : '')
    setRows(Object.fromEntries(stocks.map(stock => [stock.id, { cost_price: '', quantity: '' }])))
    setSaving(false)
  }, [open, accounts, stocks])

  const updateRow = (stockId: number, field: keyof BatchPositionRow, value: string) => {
    setRows(previous => ({
      ...previous,
      [stockId]: { ...(previous[stockId] || { cost_price: '', quantity: '' }), [field]: value },
    }))
  }

  const submit = async () => {
    if (!accountId || saving) return
    const items = []
    for (const stock of stocks) {
      const row = rows[stock.id] || { cost_price: '', quantity: '' }
      const costPrice = Number(row.cost_price)
      if (!row.cost_price.trim() || !Number.isFinite(costPrice) || costPrice <= 0) {
        onToast(stockT('stocksPage.batch.costRequired', { name: stock.name }), 'error')
        return
      }
      const quantity = Number(row.quantity)
      if (!row.quantity.trim() || !Number.isInteger(quantity) || quantity <= 0) {
        onToast(stockT('stocksPage.batch.quantityRequired', { name: stock.name }), 'error')
        return
      }
      items.push({ stock_id: stock.id, cost_price: costPrice, quantity })
    }

    setSaving(true)
    try {
      const result = await fetchAPI<{ created: number }>('/positions/batch', {
        method: 'POST',
        body: JSON.stringify({ account_id: Number(accountId), items }),
      })
      onToast(stockT('stocksPage.batch.positionsCreated', { count: result.created }), 'success')
      onApplied()
      onOpenChange(false)
    } catch (error) {
      onToast(error instanceof Error ? error.message : stockT('stocksPage.batch.addPositionsFailed'), 'error')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{stockT('stocksPage.batch.addPositionsTitle')}</DialogTitle>
          <DialogDescription>{stockT('stocksPage.batch.addPositionsDescription', { count: stocks.length })}</DialogDescription>
        </DialogHeader>
        <div className="mt-2 space-y-4">
          <div>
            <Label>{stockT('stocksPage.batch.targetAccount')}</Label>
            <Select value={accountId} onValueChange={setAccountId}>
              <SelectTrigger aria-label={stockT('stocksPage.batch.targetAccount')}>
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {accounts.map(account => (
                  <SelectItem key={account.id} value={String(account.id)}>{account.name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          <div className="max-h-[46vh] overflow-y-auto scrollbar rounded-lg border border-border/50">
            <div className="grid grid-cols-[minmax(0,1fr)_88px_76px] gap-2 border-b border-border/40 bg-accent/20 px-3 py-2 text-[10px] font-semibold text-muted-foreground sm:grid-cols-[minmax(0,1fr)_120px_100px]">
              <span>{stockT('stocksPage.batch.stockColumn')}</span>
              <span>{stockT('stocksPage.messages.costPrice')}</span>
              <span>{stockT('stocksPage.messages.quantity')}</span>
            </div>
            <div className="divide-y divide-border/30">
              {stocks.map(stock => {
                const badge = marketBadge(stock.market)
                const row = rows[stock.id] || { cost_price: '', quantity: '' }
                return (
                  <div key={stock.id} className="grid grid-cols-[minmax(0,1fr)_88px_76px] items-center gap-2 px-3 py-2 sm:grid-cols-[minmax(0,1fr)_120px_100px]">
                    <div className="flex min-w-0 items-center gap-1.5">
                      <span className={`shrink-0 rounded px-1 py-0.5 text-[9px] ${badge.style}`}>{badge.label}</span>
                      <span className="shrink-0 font-mono text-[11px] font-semibold text-foreground">{stock.symbol}</span>
                      <span className="truncate text-[12px] text-muted-foreground">{stock.name}</span>
                    </div>
                    <Input
                      inputMode="decimal"
                      value={row.cost_price}
                      onChange={event => updateRow(stock.id, 'cost_price', event.target.value)}
                      placeholder={stockT('stocksPage.messages.costPrice')}
                      aria-label={`${stockT('stocksPage.messages.costPrice')} ${stock.name}`}
                      className="h-8 px-2 text-[12px] font-mono"
                    />
                    <Input
                      inputMode="numeric"
                      value={row.quantity}
                      onChange={event => updateRow(stock.id, 'quantity', event.target.value)}
                      placeholder={stockT('stocksPage.messages.quantity')}
                      aria-label={`${stockT('stocksPage.messages.quantity')} ${stock.name}`}
                      className="h-8 px-2 text-[12px] font-mono"
                    />
                  </div>
                )
              })}
            </div>
          </div>

          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => onOpenChange(false)} disabled={saving}>{stockT('stocksPage.messages.cancel')}</Button>
            <Button onClick={() => void submit()} disabled={saving || !accountId || stocks.length === 0}>
              {saving ? stockT('stocksPage.messages.processing') : stockT('stocksPage.batch.submit')}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
