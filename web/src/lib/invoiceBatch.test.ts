import { afterEach, describe, expect, it, vi } from 'vitest'
import { PARSE_QUEUE_TIMEOUT_MS, parseInvoiceQueued, type InvoiceParse } from '@/api/ledger'
import { ApiError } from '@/api/client'
import { cleanParse, duplicateKeys, inflightTracker, isCancelled, rowInput } from './invoiceBatch'

const ok: InvoiceParse = {
  invoice_no: '22222222222222222222',
  date: '2026-11-24',
  amount: '128.00',
  item: '客运服务费',
  category: 'amt_transport',
  check: 'ok',
  mismatch: [],
  multi: false,
  reason: null,
  duplicate: null,
}
const common = { mode: 'local' as const, trip_id: null, client: '甲公司' }

describe('cleanParse：哪些发票能「全部保存」', () => {
  it('金额日期都认出、没对不上、不是多张、没传过才算', () => {
    expect(cleanParse(ok)).toBe(true)
    expect(cleanParse(null)).toBe(false)
    expect(cleanParse({ ...ok, amount: null })).toBe(false)
    expect(cleanParse({ ...ok, mismatch: ['amount'] })).toBe(false)
    expect(cleanParse({ ...ok, multi: true })).toBe(false)
    expect(cleanParse({ ...ok, duplicate: { entry_id: 'e', date: '2026-11-24', client: null, region: null } })).toBe(false)
  })
})

describe('rowInput：一张发票 = 一笔，金额只进它自己的类别', () => {
  it('只填所选类别，其余留空', () => {
    expect(rowInput({ amount: '128', date: '2026-11-24', category: 'amt_transport' }, common)).toEqual({
      ...common,
      date: '2026-11-24',
      amt_transport: '128.00',
      amt_lodging: '',
      amt_entertain: '',
      amt_office: '',
      description: '',
    })
  })
  it('没填金额、金额不对、没日期都不存', () => {
    expect(rowInput({ amount: '', date: '2026-11-24', category: 'amt_office' }, common)).toBe('请填金额')
    expect(rowInput({ amount: 'abc', date: '2026-11-24', category: 'amt_office' }, common)).toMatch(/^金额/)
    expect(rowInput({ amount: '1', date: '', category: 'amt_office' }, common)).toBe('请选日期')
  })
})

describe('parseInvoiceQueued：一张一张地发', () => {
  afterEach(() => vi.unstubAllGlobals())
  it('前一张没回来不发下一张；前一张失败也接着发', async () => {
    const resolvers: ((r: Response) => void)[] = []
    const fetchMock = vi.fn(() => new Promise<Response>((res) => resolvers.push(res)))
    vi.stubGlobal('fetch', fetchMock)
    const f = (n: string) => Object.assign(new Blob(['%PDF']), { name: n })
    const a = parseInvoiceQueued(f('a.pdf'))
    const b = parseInvoiceQueued(f('b.pdf'))
    await Promise.resolve()
    await Promise.resolve()
    expect(fetchMock).toHaveBeenCalledTimes(1)
    resolvers[0](new Response('', { status: 500 }))
    await expect(a).rejects.toThrow()
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2))
    resolvers[1](new Response(JSON.stringify(ok), { status: 200 }))
    await expect(b).resolves.toEqual(ok)
  })
})

describe('duplicateKeys：同一张发票不记两笔', () => {
  it('列表里同号的、和上面这一笔同号的都算重复，第一张不算', () => {
    const row = (key: string, no: string | null) => ({ key, r: no ? { ...ok, invoice_no: no } : null })
    const rows = [row('a', '1'), row('b', '2'), row('c', '1'), row('d', null), row('e', '9')]
    expect([...duplicateKeys(rows, ['9', null]).entries()]).toEqual([
      ['c', '列表里第 1 张'],
      ['e', '上面这一笔里的发票'],
    ])
    expect(duplicateKeys(rows.slice(0, 2), []).size).toBe(0)
  })
})

describe('parseInvoiceQueued：卡住的请求也有个头', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })
  it('一张一直不回来：超时报错，后面的照样发', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.fn(() => new Promise<Response>(() => {}))
    vi.stubGlobal('fetch', fetchMock)
    const f = (n: string) => Object.assign(new Blob(['%PDF']), { name: n })
    const a = parseInvoiceQueued(f('a.pdf'))
    const b = parseInvoiceQueued(f('b.pdf'))
    const aDone = a.then(
      () => 'ok',
      (e: Error) => e.message,
    )
    await vi.advanceTimersByTimeAsync(PARSE_QUEUE_TIMEOUT_MS + 1)
    expect(await aDone).toBe('识别超时')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    void b.catch(() => undefined)
    await vi.advanceTimersByTimeAsync(PARSE_QUEUE_TIMEOUT_MS + 1)
  })
})

describe('inflightTracker：「不要」等正在跑的保存落定再删', () => {
  it('保存还没回来时，删除要等它（成功、失败都等）', async () => {
    const t = inflightTracker()
    const order: string[] = []
    let finish!: (ok: boolean) => void
    void t.track('a', new Promise<boolean>((res) => (finish = res)).then((ok) => (order.push('create'), ok)))
    const drop = t.settled('a').then(() => order.push('delete'))
    await Promise.resolve()
    expect(order).toEqual([])
    finish(true)
    await drop
    expect(order).toEqual(['create', 'delete'])
    // 失败的也等；没有在跑的不用等
    let fail!: (e: Error) => void
    void t.track('b', new Promise<boolean>((_, rej) => (fail = rej))).catch(() => undefined)
    const drop2 = t.settled('b').then(() => 'deleted')
    fail(new Error('network'))
    expect(await drop2).toBe('deleted')
    expect(await t.settled('none').then(() => 'ok')).toBe('ok')
  })
})

describe('isCancelled：服务端的「已取消」', () => {
  it('只认 409 cancelled', () => {
    expect(isCancelled(new ApiError(409, 'cancelled', '这一笔已取消'))).toBe(true)
    expect(isCancelled(new ApiError(409, 'id_conflict', '记账编号冲突'))).toBe(false)
    expect(isCancelled(new ApiError(0, 'network', '网络不通'))).toBe(false)
    expect(isCancelled(new Error('x'))).toBe(false)
  })
})
