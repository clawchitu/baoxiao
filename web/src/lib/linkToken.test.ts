import { describe, expect, it } from 'vitest'
import { forgetLinkToken, LINK_TOKEN_KEY, resolveLinkToken } from './linkToken'

function memStore() {
  const m = new Map<string, string>()
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k), m }
}

describe('设置密码链接的令牌', () => {
  it('地址栏有就用并记下；刷新后（地址栏没了）用记下的', () => {
    const s = memStore()
    expect(resolveLinkToken('#abc_DEF-1', s)).toBe('abc_DEF-1')
    expect(s.m.get(LINK_TOKEN_KEY)).toBe('abc_DEF-1')
    expect(resolveLinkToken('', s)).toBe('abc_DEF-1')
  })
  it('用完或失效就删；都没有返回空串', () => {
    const s = memStore()
    resolveLinkToken('#tok', s)
    forgetLinkToken(s)
    expect(resolveLinkToken('', s)).toBe('')
    expect(resolveLinkToken('#<script>', s)).toBe('')
  })
  it('sessionStorage 不可用时照样认地址栏', () => {
    const broken = { getItem: () => { throw new Error('x') }, setItem: () => { throw new Error('x') }, removeItem: () => { throw new Error('x') } }
    expect(resolveLinkToken('#tok', broken)).toBe('tok')
    expect(resolveLinkToken('', broken)).toBe('')
    expect(() => forgetLinkToken(broken)).not.toThrow()
  })
})
