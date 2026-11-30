import { describe, expect, it } from 'vitest'
import { addMonths, dateRange, dayLabel, daysBetween, isDate, isMonth, monthLabel, shortDate, todayShanghai } from './dates'

describe('日期格式', () => {
  it('上海时区的今天（手机在别的时区也一样）', () => {
    expect(todayShanghai(new Date('2026-11-30T16:30:00Z'))).toBe('2026-12-01')
    expect(todayShanghai(new Date('2026-11-30T15:59:00Z'))).toBe('2026-11-30')
  })
  it('短日期、区间、星期', () => {
    expect(shortDate('2026-11-02')).toBe('11.2')
    expect(dateRange('2026-10-30', '2026-11-02')).toBe('10.30–11.2')
    expect(dateRange('2026-11-05', '2026-11-05')).toBe('11.5')
    expect(dayLabel('2026-11-10')).toBe('11月10日 周二')
    expect(monthLabel('2026-11')).toBe('2026 年 11 月')
  })
  it('月份加减跨年', () => {
    expect(addMonths('2026-12', 1)).toBe('2027-01')
    expect(addMonths('2026-01', -1)).toBe('2025-12')
  })
  it('校验日期', () => {
    expect(isDate('2026-02-29')).toBe(false)
    expect(isDate('2028-02-29')).toBe(true)
    expect(isDate('2026-1-1')).toBe(false)
    expect(isMonth('2026-11')).toBe(true)
    expect(isMonth('9999-12')).toBe(false)
    expect(isMonth('2026-13')).toBe(false)
  })
  it('行程内的每一天', () => {
    expect(daysBetween('2026-11-29', '2026-12-01')).toEqual(['2026-11-29', '2026-11-30', '2026-12-01'])
    expect(daysBetween('2026-11-01', '2026-11-30')).toBeNull()
  })
})
