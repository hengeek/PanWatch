import { describe, expect, it } from 'vitest'

import { klineFetchDays } from '@panwatch/biz-ui/components/InteractiveKline'

describe('klineFetchDays', () => {
  it('uses 120 daily bars by default', () => {
    expect(klineFetchDays(undefined, '1d')).toBe(120)
  })

  it('honours custom daily bar counts', () => {
    expect(klineFetchDays('60', '1d')).toBe(60)
    expect(klineFetchDays('120', '1d')).toBe(120)
    expect(klineFetchDays('250', '1d')).toBe(250)
  })

  it('scales weekly and monthly windows from the daily bar count', () => {
    // 默认窗口保持既有行为:周K 180 根、月K 360 根
    expect(klineFetchDays(undefined, '1w')).toBe(180)
    expect(klineFetchDays(undefined, '1m')).toBe(360)
    // 自定义窗口按同一比例放大,避免周/月K 只覆盖日K 对应的那段区间
    expect(klineFetchDays('250', '1w')).toBe(375)
    expect(klineFetchDays('250', '1m')).toBe(750)
    expect(klineFetchDays('60', '1w')).toBe(90)
    expect(klineFetchDays('60', '1m')).toBe(180)
  })

  it('falls back to the default window for invalid values', () => {
    expect(klineFetchDays('0' as never, '1d')).toBe(120)
    expect(klineFetchDays('-10' as never, '1d')).toBe(120)
  })
})
