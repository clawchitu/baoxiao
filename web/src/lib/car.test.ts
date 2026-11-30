import { describe, expect, it } from 'vitest'
import { charCount, parseKm, placeText, WORK_MAX, workContentError } from './car'

describe('parseKm 公里数输入（最多一位小数、> 0，手填的不翻倍）', () => {
  it.each([
    ['279', '279'],
    ['279.0', '279'],
    ['139.6', '139.6'],
    ['0.5', '0.5'],
    ['.5', '0.5'],
    ['12.', '12'],
    ['007', '7'],
    ['２７９', '279'],
    ['１３９．６', '139.6'],
    [' 279 公里 ', '279'],
    ['279km', '279'],
    ['99999.9', '99999.9'],
  ])('%s → %s', (raw, value) => {
    expect(parseKm(raw)).toEqual({ ok: true, value })
  })

  it.each([
    ['', '请填公里数'],
    ['  ', '请填公里数'],
    ['0', '公里数要大于 0'],
    ['0.0', '公里数要大于 0'],
    ['-5', '公里数要大于 0'],
    ['139.65', '公里数最多一位小数'],
    ['1,234', '公里数要填数字'],
    ['abc', '公里数要填数字'],
    ['1e3', '公里数要填数字'],
    ['100000', '公里数太大了'],
  ])('%s → %s', (raw, error) => {
    expect(parseKm(raw)).toEqual({ ok: false, error })
  })

  it('往返开着时手填的数也按填的算，不乘 2', () => {
    // 解析和往返开关无关：填 139.6 就是 139.6
    expect(parseKm('139.6')).toEqual({ ok: true, value: '139.6' })
  })
})

describe('工作内容限 20 字（plan.md L6-2）', () => {
  it('按字数算（和服务端 len 一致），去首尾空格', () => {
    expect(WORK_MAX).toBe(20)
    expect(charCount('  拜访日立  ')).toBe(4)
    expect(charCount('𠮷野家')).toBe(3) // 扩展区汉字算一个字
  })
  it('20 字可以，21 字不行，空的不行', () => {
    expect(workContentError('字'.repeat(20))).toBeUndefined()
    expect(workContentError(` ${'字'.repeat(20)} `)).toBeUndefined()
    expect(workContentError('字'.repeat(21))).toBe('工作内容最多 20 个字（现在 21 个）')
    expect(workContentError('  ')).toBe('请填工作内容')
  })
})

describe('placeText', () => {
  it('地点带往返 / 单程', () => {
    expect(placeText('无锡', '上海', true)).toBe('无锡-上海（往返）')
    expect(placeText('无锡', '上海', false)).toBe('无锡-上海（单程）')
  })
})
