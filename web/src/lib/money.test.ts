import { describe, expect, it } from 'vitest'
import { centsToString, formatCell, formatMoney, formatShort, parseAmount } from './money'

describe('parseAmount 金额输入解析', () => {
  it.each([
    ['450', '450.00', 45000],
    ['450.5', '450.50', 45050],
    ['0.05', '0.05', 5],
    ['.5', '0.50', 50],
    ['12.', '12.00', 1200],
    ['1,234.5', '1234.50', 123450],
    ['12,345,678', '12345678.00', 1234567800],
    ['０.５', '0.50', 50],
    ['１２３．４', '123.40', 12340],
    ['  ¥ 86 ', '86.00', 8600],
    ['007', '7.00', 700],
  ])('%s → %s', (raw, value, cents) => {
    expect(parseAmount(raw)).toEqual({ ok: true, value, cents })
  })

  it('空串、只有空格算 0（不记）', () => {
    expect(parseAmount('')).toEqual({ ok: true, value: '', cents: 0 })
    expect(parseAmount('   ')).toEqual({ ok: true, value: '', cents: 0 })
  })

  it.each([
    ['-5', '不能是负数'],
    ['−5', '不能是负数'],
    ['1.005', '最多两位小数'],
    ['0.001', '最多两位小数'],
    ['abc', '请填数字'],
    ['1e3', '请填数字'],
    ['1,23.4', '请填数字'],
    ['1.2.3', '请填数字'],
    ['123456789', '金额太大了'],
  ])('%s 报错：%s', (raw, error) => {
    expect(parseAmount(raw)).toEqual({ ok: false, error })
  })

  it('加总用整数分，没有浮点误差', () => {
    const sum = ['0.1', '0.2', '0.3'].map((s) => (parseAmount(s) as { cents: number }).cents).reduce((a, b) => a + b, 0)
    expect(centsToString(sum)).toBe('0.60')
    expect(centsToString(0)).toBe('0.00')
    expect(centsToString(123456)).toBe('1234.56')
  })
})

describe('formatMoney 金额显示', () => {
  it.each([
    ['1234.5', '¥1,234.50'],
    ['1234.50', '¥1,234.50'],
    ['0', '¥0.00'],
    ['5266', '¥5,266.00'],
    ['1000000.01', '¥1,000,000.01'],
    ['-3', '-¥3.00'],
    ['', '¥0.00'],
  ])('%s → %s', (v, out) => {
    expect(formatMoney(v)).toBe(out)
  })
  it('不带 ¥、表格里 0 写 -、短格式', () => {
    expect(formatMoney('680', { symbol: false })).toBe('680.00')
    expect(formatCell('0.00')).toBe('-')
    expect(formatCell('360')).toBe('360.00')
    expect(formatShort('4546.00')).toBe('4,546')
    expect(formatShort('420.55')).toBe('420.55')
  })
})
