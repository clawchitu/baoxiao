import { describe, expect, it } from 'vitest'
import { ICP_TEXT, ICP_URL } from './Icp'

describe('备案号', () => {
  it('网站号和工信部链接', () => {
    expect(ICP_TEXT).toBe('苏ICP备2026094233号-1')
    expect(ICP_URL).toBe('https://beian.miit.gov.cn/')
  })
})
