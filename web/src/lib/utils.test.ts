import { describe, expect, it } from 'vitest'
import { cn } from './utils'

describe('cn', () => {
  it('后写的工具类覆盖先写的', () => {
    expect(cn('px-2 text-sm', undefined, 'px-4')).toBe('text-sm px-4')
  })
})
