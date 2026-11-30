import { describe, expect, it } from 'vitest'
import { barHeights, barLabel, isYear, toCents } from './stats'

describe('toCents', () => {
  it('parses server money strings', () => {
    expect(toCents('1234.56')).toBe(123456)
    expect(toCents('0.00')).toBe(0)
    expect(toCents('7')).toBe(700)
    expect(toCents('7.5')).toBe(750)
    expect(toCents('bad')).toBe(0)
  })
})

describe('barLabel', () => {
  it('leaves empty months blank', () => {
    expect(barLabel('0.00')).toBe('')
  })
  it('writes whole yuan under 10k', () => {
    expect(barLabel('0.40')).toBe('<1')
    expect(barLabel('8650.49')).toBe('8650')
    expect(barLabel('8650.50')).toBe('8651')
    expect(barLabel('9999.40')).toBe('9999')
  })
  it('switches to 万 with one decimal, then whole 万', () => {
    expect(barLabel('9999.60')).toBe('1万')
    expect(barLabel('12345.00')).toBe('1.2万')
    expect(barLabel('15000.00')).toBe('1.5万')
    expect(barLabel('99960.00')).toBe('10万')
    expect(barLabel('123456.78')).toBe('12万')
    expect(barLabel('1234567.00')).toBe('123万')
  })
  it('stays short enough for a 27px column', () => {
    for (const v of ['1.00', '9999.00', '10000.00', '56789.00', '99999.99', '999999.00']) expect(barLabel(v).length).toBeLessThanOrEqual(4)
  })
})

describe('barHeights', () => {
  it('scales to the largest month, keeps small months visible, empty months zero', () => {
    expect(barHeights(['0.00', '100.00', '1.00', '50.00'])).toEqual([0, 100, 4, 50])
    expect(barHeights(['0.00', '0.00'])).toEqual([0, 0])
  })
})

describe('isYear', () => {
  it('accepts 2000–2099 only', () => {
    expect(isYear('2026')).toBe(true)
    expect(isYear('1999')).toBe(false)
    expect(isYear('2100')).toBe(false)
    expect(isYear('2026-11')).toBe(false)
    expect(isYear(undefined)).toBe(false)
  })
})
