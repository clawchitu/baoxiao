import { afterEach, describe, expect, it, vi } from 'vitest'
import { statesAfterPlanError } from '@/lib/uploadQueue'
import { saveEntry, sameAsInput, sameInputs, sameTrip, type Entry, type EntryInput } from './ledger'

const entry: Entry = {
  id: 'e1',
  mode: 'trip',
  trip_id: 't1',
  trip: null,
  client: null,
  date: '2026-11-30',
  amt_transport: '128.50',
  amt_lodging: '0.00',
  amt_entertain: '0.00',
  amt_office: '0.00',
  total: '128.50',
  pending: false,
  amount_mode: 'manual',
  unpriced_count: 0,
  uploading_count: 0,
  pending_reason: null,
  description: '售后',
  car_trip_id: null,
  invoice_count: 0,
  other_count: 0,
  created_at: '',
  updated_at: '',
}
const input: EntryInput = {
  mode: 'trip',
  trip_id: 't1',
  client: null,
  date: '2026-11-30',
  amt_transport: '128.50',
  amt_lodging: '',
  amt_entertain: '',
  amt_office: '',
  description: ' 售后 ',
}

describe('sameAsInput：重试时 POST 返回的旧记录和现在要存的是否一样', () => {
  it('空框等于 0、摘要去首尾空格后一样', () => {
    expect(sameAsInput(entry, input)).toBe(true)
  })
  it('改了金额、日期、模式都算不一样（要再 PUT 一次）', () => {
    expect(sameAsInput(entry, { ...input, amt_transport: '128.60' })).toBe(false)
    expect(sameAsInput(entry, { ...input, date: '2026-11-29' })).toBe(false)
    expect(sameAsInput(entry, { ...input, mode: 'local', trip_id: null, client: '客户' })).toBe(false)
  })
})

describe('按附件汇总的记账（PR-N）：金额由附件来，比较时不看金额', () => {
  it('POST 返回的那笔已经有附件金额：不算不一样（不用再 PUT）', () => {
    const body = { ...input, amt_transport: '', amount_mode: 'attachments' as const }
    expect(sameAsInput({ ...entry, amount_mode: 'attachments' }, body)).toBe(true)
    expect(sameInputs(body, { ...body, amt_office: '9' })).toBe(true)
    expect(sameAsInput(entry, { ...body, date: '2026-11-29' })).toBe(false)
  })
})

describe('sameInputs：保存后表单又改过没有', () => {
  it('空框和 0.00、摘要首尾空格不算改过', () => {
    expect(sameInputs(input, { ...input, amt_lodging: '', description: '售后' })).toBe(true)
  })
  it('改了金额、客户、日期算改过', () => {
    expect(sameInputs(input, { ...input, amt_office: '99.00' })).toBe(false)
    expect(sameInputs(input, { ...input, date: '2026-11-01' })).toBe(false)
    const local = { ...input, mode: 'local' as const, trip_id: null, client: '甲' }
    expect(sameInputs(local, { ...local, client: ' 甲 ' })).toBe(true)
    expect(sameInputs(local, { ...local, client: '乙' })).toBe(false)
  })
})

describe('「自动计算」开关（PR-P）：切了开关算改过', () => {
  it('手填 ⇄ 按票汇总', () => {
    const auto = { ...input, amount_mode: 'attachments' as const }
    expect(sameInputs(input, auto)).toBe(false)
    expect(sameInputs(input, { ...input, amount_mode: 'manual' })).toBe(true)
    expect(sameAsInput(entry, auto)).toBe(false)
    expect(sameAsInput({ ...entry, amount_mode: 'attachments' }, { ...input, amount_mode: 'manual' })).toBe(false)
  })
})

describe('sameTrip：POST 拿回的是不是这次要存的行程', () => {
  const t = { region: '南京', start_date: '2026-11-10', end_date: '2026-11-10', summary: '设备调试' }
  it('返回日留空等于出发日、地点去空格', () => {
    expect(sameTrip(t, { region: ' 南京 ', start_date: '2026-11-10', end_date: null })).toBe(true)
    expect(sameTrip(t, { region: '南京', start_date: '2026-11-10', end_date: '2026-11-11' })).toBe(false)
  })
  it('摘要（PR-U）：不带不比，带了去空格后要一样', () => {
    expect(sameTrip(t, { region: '南京', start_date: '2026-11-10', end_date: null, summary: ' 设备调试 ' })).toBe(true)
    expect(sameTrip(t, { region: '南京', start_date: '2026-11-10', end_date: null, summary: '' })).toBe(false)
  })
})

describe('saveEntry 带 base_mode（PR #20 Codex 第 2 轮）', () => {
  const calls: { method: string; url: string; body: unknown }[] = []
  const reply = (status: number, data: unknown) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } })
  const stub = (answers: Response[]) => {
    calls.length = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: RequestInit) => {
        calls.push({ method: init.method ?? 'GET', url, body: init.body ? JSON.parse(init.body as string) : undefined })
        return answers.shift()!
      }),
    )
  }
  afterEach(() => vi.unstubAllGlobals())
  const conflict = { error: 'mode_changed', message: '这一笔刚在别处改过，请刷新后再改' }
  const manual = { ...input, amount_mode: 'manual' as const, base_mode: 'attachments' as const }
  const saved = { ...entry, description: '售后' }

  it('409 mode_changed 照常报错，不当成存好了（PR #20 Codex 第 3 轮）；带着的新附件不会被标成已登记', async () => {
    // 服务端 409 时什么都没写；就算库里这一笔恰好和要存的一样，也不能当成功——这次带的附件服务端没登记
    stub([reply(409, conflict), reply(200, saved)])
    const body = { ...manual, planned_attachments: [{ id: 'a1', kind: 'invoice' as const, orig_name: '发票.jpg' }] }
    const err = await saveEntry('e1', true, body).catch((e: unknown) => e)
    expect(err).toMatchObject({ status: 409, code: 'mode_changed' })
    expect(calls.map((c) => c.method)).toEqual(['PUT'])
    expect(calls[0].body).toMatchObject({ amount_mode: 'manual', base_mode: 'attachments', planned_attachments: [{ id: 'a1' }] })
    // 页面按这个错误更新那几张（queue.failPlan）：回到本机、没登记（不是 planned，也不是结果不明）
    expect([...statesAfterPlanError(new Map([['k1', undefined]]), err)]).toEqual([['k1', undefined]])
  })

  it('POST 拿回的是已有的那一笔：按它的模式 PUT', async () => {
    stub([reply(200, { ...saved, amount_mode: 'attachments', description: '旧的' }), reply(200, saved)])
    await saveEntry('e1', false, { ...input, amount_mode: 'manual' })
    expect(calls.map((c) => c.method)).toEqual(['POST', 'PUT'])
    expect(calls[1].body).toMatchObject({ amount_mode: 'manual', base_mode: 'attachments' })
  })
})
