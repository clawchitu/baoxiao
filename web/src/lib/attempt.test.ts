import { describe, expect, it } from 'vitest'
import { attemptFor, freshAttempt } from './attempt'

describe('生成存档的 id', () => {
  let n = 0
  const newId = () => `id-${++n}`

  it('第一次提交用初始 id；失败后备注没变再点，还是同一个 id（服务端判重，不会多出一版）', () => {
    const a0 = freshAttempt(newId)
    const a1 = attemptFor(a0, '备注甲', newId)
    expect(a1).toEqual({ id: a0.id, remark: '备注甲' })
    expect(attemptFor(a1, '备注甲', newId)).toEqual(a1)
  })

  it('出错后改了备注再点：换新 id，不会拿回旧备注的那版', () => {
    const a1 = attemptFor(freshAttempt(newId), '备注甲', newId)
    const a2 = attemptFor(a1, '备注乙', newId)
    expect(a2.id).not.toBe(a1.id)
    expect(a2.remark).toBe('备注乙')
    // 再改回去也是新 id（上一个 id 记的是「备注乙」）
    const a3 = attemptFor(a2, '备注甲', newId)
    expect(a3.id).not.toBe(a2.id)
    expect(a3.id).not.toBe(a1.id)
  })

  it('空备注也算一种备注', () => {
    const a1 = attemptFor(freshAttempt(newId), '', newId)
    expect(attemptFor(a1, '', newId).id).toBe(a1.id)
    expect(attemptFor(a1, '加了备注', newId).id).not.toBe(a1.id)
  })
})
