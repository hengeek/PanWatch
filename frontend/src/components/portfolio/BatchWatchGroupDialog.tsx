import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { fetchAPI } from '@panwatch/api'
import type { WatchGroup } from '@panwatch/api/watch-groups'
import { Button } from '@panwatch/base-ui/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@panwatch/base-ui/components/ui/dialog'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@panwatch/base-ui/components/ui/select'
import type { Stock } from './types'

interface Props {
  open: boolean
  onOpenChange: (open: boolean) => void
  stocks: Stock[]
  groups: WatchGroup[]
  onApplied: () => void
  onToast: (message: string, type: 'success' | 'error') => void
  onManageGroups: () => void
}

export function BatchWatchGroupDialog({ open, onOpenChange, stocks, groups, onApplied, onToast, onManageGroups }: Props) {
  const { t: stockT } = useTranslation('configuration')
  const [groupId, setGroupId] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    if (!open) return
    setGroupId(groups[0] ? String(groups[0].id) : '')
    setSaving(false)
  }, [open, groups])

  const group = groups.find(item => String(item.id) === groupId)

  const submit = async () => {
    if (!group || saving) return
    setSaving(true)
    try {
      const result = await fetchAPI<{ added: number }>(`/watch-groups/${group.id}/members/add`, {
        method: 'POST',
        body: JSON.stringify({ stock_ids: stocks.map(stock => stock.id), version: group.version }),
      })
      onToast(stockT('stocksPage.batch.groupAdded', { count: result.added }), 'success')
      onApplied()
      onOpenChange(false)
    } catch (error) {
      onToast(error instanceof Error ? error.message : stockT('stocksPage.batch.addToGroupFailed'), 'error')
    } finally {
      setSaving(false)
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle>{stockT('stocksPage.batch.addToGroupTitle')}</DialogTitle>
          <DialogDescription>{stockT('stocksPage.batch.addToGroupDescription', { count: stocks.length })}</DialogDescription>
        </DialogHeader>
        <div className="mt-2 space-y-4">
          {groups.length === 0 ? (
            <div className="rounded-lg border border-border/40 bg-accent/20 p-3 text-[12px] text-muted-foreground">
              <p>{stockT('stocksPage.batch.noGroups')}</p>
              <Button
                variant="secondary"
                size="sm"
                className="mt-2 h-7 px-2 text-[11px]"
                onClick={() => { onOpenChange(false); onManageGroups() }}
              >
                {stockT('stocksPage.batch.manageGroups')}
              </Button>
            </div>
          ) : (
            <div>
              <Select value={groupId} onValueChange={setGroupId}>
                <SelectTrigger aria-label={stockT('stocksPage.batch.chooseGroup')}>
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {groups.map(item => (
                    <SelectItem key={item.id} value={String(item.id)}>{item.name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          )}

          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={() => onOpenChange(false)} disabled={saving}>{stockT('stocksPage.messages.cancel')}</Button>
            <Button onClick={() => void submit()} disabled={saving || !group}>
              {saving ? stockT('stocksPage.messages.processing') : stockT('stocksPage.batch.addToGroupConfirm')}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
