import { describe, expect, it } from 'vitest'
import { formatYi, normalizeTurnover, signedPercent, tone, volumeText } from '@/desktop/lib/format'

describe('desktop formatting', () => {
  it('normalizes Tencent turnover from 万元 to 元 and leaves other sources untouched', () => {
    expect(normalizeTurnover({ turnover: 328000, source: 'tencent' } as never)).toBe(3280000000)
    expect(normalizeTurnover({ turnover: 3280000000, source: 'eastmoney' } as never)).toBe(3280000000)
    expect(normalizeTurnover({ turnover: null, source: null } as never)).toBeNull()
  })

  it('formats market caps as localized compact currency', () => {
    expect(formatYi(19200, 'zh-CN', 'CN')).toContain('万亿')
    expect(formatYi(19200, 'en-US', 'US')).toContain('T')
    expect(formatYi(null, 'zh-CN')).toBe('—')
  })

  it('keeps volume units out of the shared formatter and renders signs consistently', () => {
    expect(volumeText(21400, 'zh-CN', '手')).toBe('2.14 万 手')
    expect(volumeText(undefined, 'zh-CN', '手')).toBe('—')
    expect(signedPercent(1.234, 'zh-CN')).toBe('+1.23%')
    expect(signedPercent(-0.5, 'zh-CN')).toBe('-0.50%')
    expect(tone(0)).toBe('flat')
    expect(tone(1)).toBe('gain')
    expect(tone(-1)).toBe('loss')
  })
})
