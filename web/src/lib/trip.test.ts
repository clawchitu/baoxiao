import { describe, expect, it } from 'vitest'
import { validateTrip } from './trip'

describe('validateTrip 摘要（PR-U）', () => {
  const base = { region: ' 长沙 ', start_date: '2026-12-08', end_date: '', summary: '' }
  it('选填：不填是空字符串，填了去首尾空格', () => {
    expect(validateTrip(base).input).toEqual({ region: '长沙', start_date: '2026-12-08', end_date: '2026-12-08', summary: '' })
    expect(validateTrip({ ...base, summary: ' 设备安装 ' }).input?.summary).toBe('设备安装')
  })
  it('最多 100 个字', () => {
    expect(validateTrip({ ...base, summary: '字'.repeat(100) }).input?.summary).toHaveLength(100)
    const r = validateTrip({ ...base, summary: '字'.repeat(101) })
    expect(r.input).toBeUndefined()
    expect(r.errors.summary).toBe('摘要最多 100 个字')
  })
})
