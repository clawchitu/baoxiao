import { describe, expect, it } from 'vitest'
import type { Attachment } from '@/api/ledger'
import { attachmentSums, cents, manualFromSums } from './amountMode'

const att = (category: Attachment['category'], amount: string | null) => ({ category, amount }) as Attachment
const amt = { amt_transport: '0.00', amt_lodging: '0.00', amt_entertain: '0.00', amt_office: '0.00' }

describe('「自动计算」开关（PR-P）', () => {
  it('服务端已是按票汇总：用它的 amt_*，再加本机没登记的', () => {
    const server = { ...amt, amount_mode: 'attachments' as const, amt_lodging: '285.15', attachments: [att('amt_lodging', '999')] }
    const sums = attachmentSums(server, [{ category: 'amt_lodging', amount: '14.85' }])
    expect(sums).toEqual({ amt_transport: 0, amt_lodging: 30000, amt_entertain: 0, amt_office: 0 })
  })
  it('服务端还是手填（刚打开开关没保存）：按每张票自己加，手填的 amt_* 不算', () => {
    const server = { ...amt, amount_mode: 'manual' as const, amt_entertain: '999', attachments: [att('amt_transport', '780'), att('amt_transport', '777'), att(null, null)] }
    const sums = attachmentSums(server, [{ category: 'amt_office', amount: '' }, { category: 'amt_office', amount: '1.5' }])
    expect(sums).toEqual({ amt_transport: 155700, amt_lodging: 0, amt_entertain: 0, amt_office: 150 })
  })
  it('新记一笔还没存：只有本机的', () => {
    expect(attachmentSums(undefined, [{ category: 'amt_entertain', amount: '12.30' }]).amt_entertain).toBe(1230)
  })
  it('自动 → 手动：四个框填上当前加总的数，0 的留空', () => {
    expect(manualFromSums({ amt_transport: 155700, amt_lodging: 0, amt_entertain: 5, amt_office: 150 })).toEqual({
      amt_transport: '1557.00',
      amt_lodging: '',
      amt_entertain: '0.05',
      amt_office: '1.50',
    })
  })
  it('金额换整数分：填错、空的算 0', () => {
    expect([cents('1557.00'), cents(''), cents(null), cents('1.234')]).toEqual([155700, 0, 0, 0])
  })
})
