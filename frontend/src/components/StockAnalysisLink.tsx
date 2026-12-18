import type { MouseEventHandler, ReactNode } from 'react'
import { Link, useLocation } from 'react-router-dom'
import type { LeftSideBoard, StrategySignalItem } from '@panwatch/api'

interface StockAnalysisLinkProps {
  symbol: string
  market?: string
  name?: string
  source?: 'left-side'
  snapshotId?: string
  board?: LeftSideBoard
  rank?: number
  signalId?: number
  signal?: StrategySignalItem
  hasPosition?: boolean
  assetType?: 'stock' | 'etf'
  className?: string
  title?: string
  children?: ReactNode
  onClick?: MouseEventHandler<HTMLAnchorElement>
}

export default function StockAnalysisLink({
  symbol,
  market = 'CN',
  name,
  source,
  snapshotId,
  board,
  rank,
  signalId,
  signal,
  hasPosition,
  assetType,
  className = 'cursor-pointer text-left hover:text-primary hover:underline underline-offset-2',
  title,
  children,
  onClick,
}: StockAnalysisLinkProps) {
  const location = useLocation()
  const query = new URLSearchParams()
  const fromParams = new URLSearchParams(location.search)
  if (source === 'left-side') {
    fromParams.set('view', 'left-side')
    if (snapshotId) {
      fromParams.set('left_snapshot', snapshotId)
      fromParams.set('left_follow_latest', '0')
    }
    if (board) fromParams.set('left_board', board)
  }
  const fromSearch = fromParams.toString()
  const from = `${location.pathname}${fromSearch ? `?${fromSearch}` : ''}`
  if (from !== '/') query.set('from', from)
  if (name) query.set('name', name)
  if (source) query.set('source', source)
  if (snapshotId) query.set('snapshot', snapshotId)
  if (board) query.set('board', board)
  if (rank != null && Number.isFinite(rank)) query.set('rank', String(rank))
  if (signalId != null && Number.isFinite(signalId)) query.set('signal', String(signalId))
  if (assetType) query.set('assetType', assetType)
  if (hasPosition) query.set('hasPosition', 'true')
  const search = query.toString()

  return (
    <Link
      to={{
        pathname: `/opportunities/stock/${encodeURIComponent(market || 'CN')}/${encodeURIComponent(symbol)}`,
        search: search ? `?${search}` : '',
      }}
      state={{ name, from, signal, hasPosition, assetType }}
      onClick={(event) => { event.stopPropagation(); onClick?.(event) }}
      className={className}
      title={title}
    >
      {children ?? name ?? symbol}
    </Link>
  )
}
