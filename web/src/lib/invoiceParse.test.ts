import { describe, expect, it } from 'vitest'
import { duplicateInEntry, monthDay, reasonText } from './invoiceParse'

describe('duplicateInEntry：同一笔里同号的发票', () => {
  it('号码相同算重复；读不出号码的不算', () => {
    expect(duplicateInEntry('123', [null, '123'])).toBe(true)
    expect(duplicateInEntry('123', ['456'])).toBe(false)
    expect(duplicateInEntry(null, [null])).toBe(false)
  })
})

describe('reasonText / monthDay', () => {
  it('没读全的原因、日期简写', () => {
    expect(reasonText({ reason: 'pages' } as never)).toContain('20 页')
    expect(reasonText(null)).toBeNull()
    expect(reasonText({ reason: 'rail_fee' } as never)).toBe('这是退票/改签手续费，请按票上的手续费填写')
    expect(monthDay('2026-11-04')).toBe('11月4日')
  })
})
