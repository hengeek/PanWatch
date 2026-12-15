import { useMemo } from 'react'
import { macd, sma, type Bar } from '../lib/indicators'
import { numberText, type DesktopTr } from '../lib/format'

interface Props {
  bars: Bar[]
  locale: string
  tr: DesktopTr
}

const WIDTH = 900
const HEIGHT = 360
const LEFT = 46
const RIGHT = 56
const TOP = 20
const PRICE_BOTTOM = 218
const VOLUME_TOP = 232
const VOLUME_BOTTOM = 278
const MACD_TOP = 292
const MACD_BOTTOM = 350

const linePath = (values: Array<number | null>, xAt: (index: number) => number, yAt: (value: number) => number) => {
  let path = ''
  let open = false
  values.forEach((value, index) => {
    if (value == null || !Number.isFinite(value)) { open = false; return }
    path += `${open ? 'L' : 'M'}${xAt(index).toFixed(2)},${yAt(value).toFixed(2)}`
    open = true
  })
  return path
}

export default function KLineChart({ bars, locale, tr }: Props) {
  const model = useMemo(() => {
    if (bars.length < 2) return null
    const closes = bars.map(bar => bar.close)
    const ma5 = sma(closes, 5)
    const ma10 = sma(closes, 10)
    const ma20 = sma(closes, 20)
    const indicators = macd(closes)
    const priceValues = bars.flatMap(bar => [bar.high, bar.low]).concat(
      [ma5, ma10, ma20].flatMap(series => series.filter((value): value is number => value != null)),
    )
    const rawMin = Math.min(...priceValues)
    const rawMax = Math.max(...priceValues)
    const pad = Math.max((rawMax - rawMin) * 0.04, rawMax * 0.002, 0.01)
    const min = rawMin - pad
    const max = rawMax + pad
    const plotWidth = WIDTH - LEFT - RIGHT
    const step = plotWidth / bars.length
    const candleWidth = Math.max(1.2, Math.min(8, step * 0.62))
    const xAt = (index: number) => LEFT + step * (index + 0.5)
    const yAt = (value: number) => TOP + (PRICE_BOTTOM - TOP) * (1 - (value - min) / (max - min || 1))
    const volumeMax = Math.max(...bars.map(bar => bar.volume), 1)
    const volumeY = (value: number) => VOLUME_BOTTOM - (VOLUME_BOTTOM - VOLUME_TOP) * (value / volumeMax)
    const macdValues = indicators.dif.concat(indicators.dea, indicators.hist).filter((value): value is number => value != null)
    const macdMax = Math.max(...macdValues.map(value => Math.abs(value)), 0.01)
    const macdY = (value: number) => (MACD_TOP + MACD_BOTTOM) / 2 - (MACD_BOTTOM - MACD_TOP) / 2 * (value / macdMax)
    const priceTicks = Array.from({ length: 5 }, (_, index) => min + (max - min) * index / 4)
    const dateTicks = Array.from(new Set(Array.from({ length: 5 }, (_, index) => Math.round(index * (bars.length - 1) / 4))))
    return { ma5, ma10, ma20, ...indicators, xAt, yAt, candleWidth, volumeY, macdY, priceTicks, dateTicks }
  }, [bars])

  if (!model) {
    return <div className="kline-empty">{tr('stockDetail.chart.empty')}</div>
  }

  const latestMa = (series: Array<number | null>) => {
    for (let index = series.length - 1; index >= 0; index -= 1) {
      if (series[index] != null) return numberText(series[index], locale)
    }
    return '—'
  }

  return <div className="kline-chart">
    <div className="kline-legend">
      <span><i className="ma5" />{tr('stockDetail.chart.ma5')} {latestMa(model.ma5)}</span>
      <span><i className="ma10" />{tr('stockDetail.chart.ma10')} {latestMa(model.ma10)}</span>
      <span><i className="ma20" />{tr('stockDetail.chart.ma20')} {latestMa(model.ma20)}</span>
    </div>
    <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} preserveAspectRatio="none" role="img" aria-label={tr('stockDetail.chart.aria')}>
      {model.priceTicks.map(value => <g key={`price-${value}`}>
        <line className="kline-grid" x1={LEFT} x2={WIDTH - RIGHT} y1={model.yAt(value)} y2={model.yAt(value)} />
        <text className="kline-axis" x={LEFT - 7} y={model.yAt(value) + 3} textAnchor="end">{numberText(value, locale)}</text>
      </g>)}
      <line className="kline-axis-line" x1={LEFT} x2={WIDTH - RIGHT} y1={PRICE_BOTTOM} y2={PRICE_BOTTOM} />
      <line className="kline-axis-line" x1={LEFT} x2={WIDTH - RIGHT} y1={VOLUME_BOTTOM} y2={VOLUME_BOTTOM} />
      <text className="kline-section-label" x={LEFT} y={VOLUME_TOP - 4}>{tr('stockDetail.chart.volume')}</text>
      <text className="kline-section-label" x={LEFT} y={MACD_TOP - 5}>{tr('stockDetail.chart.macd')}</text>
      {bars.map((bar, index) => {
        const x = model.xAt(index)
        const up = bar.close >= bar.open
        const bodyTop = model.yAt(Math.max(bar.open, bar.close))
        const bodyBottom = model.yAt(Math.min(bar.open, bar.close))
        return <g key={bar.date} className={up ? 'kline-up' : 'kline-down'}>
          <line x1={x} x2={x} y1={model.yAt(bar.high)} y2={model.yAt(bar.low)} />
          <rect x={x - model.candleWidth / 2} y={bodyTop} width={model.candleWidth} height={Math.max(1, bodyBottom - bodyTop)} />
          <rect className="kline-volume" x={x - model.candleWidth / 2} y={model.volumeY(bar.volume)} width={model.candleWidth} height={VOLUME_BOTTOM - model.volumeY(bar.volume)} />
        </g>
      })}
      <path className="kline-ma ma5" d={linePath(model.ma5, model.xAt, model.yAt)} />
      <path className="kline-ma ma10" d={linePath(model.ma10, model.xAt, model.yAt)} />
      <path className="kline-ma ma20" d={linePath(model.ma20, model.xAt, model.yAt)} />
      <line className="kline-zero" x1={LEFT} x2={WIDTH - RIGHT} y1={(MACD_TOP + MACD_BOTTOM) / 2} y2={(MACD_TOP + MACD_BOTTOM) / 2} />
      {model.hist.map((value, index) => {
        if (value == null) return null
        const y = model.macdY(value)
        const zero = (MACD_TOP + MACD_BOTTOM) / 2
        return <rect key={`h-${index}`} className={value >= 0 ? 'macd-up' : 'macd-down'} x={model.xAt(index) - model.candleWidth / 2} y={Math.min(y, zero)} width={model.candleWidth} height={Math.max(0.8, Math.abs(y - zero))} />
      })}
      <path className="macd-dif" d={linePath(model.dif, model.xAt, model.macdY)} />
      <path className="macd-dea" d={linePath(model.dea, model.xAt, model.macdY)} />
      {model.dateTicks.map(index => <text key={`date-${index}`} className="kline-axis" x={model.xAt(index)} y={HEIGHT - 2} textAnchor="middle">{bars[index]?.date.slice(5)}</text>)}
    </svg>
  </div>
}
