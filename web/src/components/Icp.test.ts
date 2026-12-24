import { describe, expect, it } from 'vitest'
import { ICP_TEXT, ICP_URL, PSB_TEXT, PSB_URL } from './Icp'

describe('备案号', () => {
  it('网站号和工信部链接', () => {
    expect(ICP_TEXT).toBe('苏ICP备2026094233号-1')
    expect(ICP_URL).toBe('https://beian.miit.gov.cn/')
  })
  it('公安备案号和公安备案网链接，链接里的数字和号码一致', () => {
    expect(PSB_TEXT).toBe('苏公网安备32028102004259号')
    expect(PSB_URL).toBe(`https://beian.mps.gov.cn/#/query/webSearch?code=${PSB_TEXT.replace(/\D/g, '')}`)
  })
})
