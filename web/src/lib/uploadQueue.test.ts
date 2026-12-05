import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import { deleteOnServer, editable, needsPlan, plannedOf, planItems, removable, rowPatch, serialRunner, stateAfterPlanError, statesAfterPlanError, uploadable, uploadAmount, uploadFailure, type PendingFile } from './uploadQueue'

const want = { kind: 'invoice' as const, category: 'amt_transport' as const, amount: '780', amountSource: 'parsed' as const }

describe('plannedOf：保存时登记的附件（PR-N Codex 第 2 轮：类别、金额从此只在服务端那一行上，传完不再比对补 PATCH）', () => {
  const file = new File(['x'], '机票.pdf', { type: 'application/pdf' })
  it('按附件汇总：带类型、文件名、类别、金额和来源', () => {
    expect(plannedOf({ attId: 'a1', file, ...want }, true)).toEqual({ id: 'a1', kind: 'invoice', orig_name: '机票.pdf', category: 'amt_transport', amount: '780.00', amount_source: 'parsed' })
  })
  it('没金额（或填错）不带金额；手填的记账不带类别和金额', () => {
    expect(plannedOf({ attId: 'a1', file, ...want, amount: '12.345' }, true)).toEqual({ id: 'a1', kind: 'invoice', orig_name: '机票.pdf', category: 'amt_transport' })
    expect(plannedOf({ attId: 'a1', file, ...want }, false)).toEqual({ id: 'a1', kind: 'invoice', orig_name: '机票.pdf' })
  })
  it('上传参数：金额空、0、填错都不带金额', () => {
    expect(uploadAmount(want)).toEqual({ category: 'amt_transport', amount: '780.00', amountSource: 'parsed' })
    for (const amount of ['', '0', 'abc', '-1']) expect(uploadAmount({ ...want, amount }).amount).toBe('')
    expect(uploadAmount({ ...want, amountSource: null }).amountSource).toBe('manual')
  })
})

describe('serialRunner：一轮上传正在跑时，后来的 run 等它跑完再接着传，返回真实的失败张数（PR #7 两路必须修 1）', () => {
  function setup() {
    type Item = { status: 'waiting' | 'uploading' | 'failed' | 'done'; fail: boolean }
    const items: Item[] = []
    const gates: (() => void)[] = []
    const drain = async () => {
      for (let it = items.find((x) => x.status === 'waiting'); it; it = items.find((x) => x.status === 'waiting')) {
        it.status = 'uploading'
        await new Promise<void>((r) => gates.push(r))
        it.status = it.fail ? 'failed' : 'done'
      }
    }
    const run = serialRunner(
      drain,
      () => items.some((x) => x.status === 'waiting'),
      () => items.filter((x) => x.status === 'failed').length,
    )
    const tick = () => new Promise((r) => setTimeout(r, 0))
    return { items, gates, run, tick }
  }

  it('第一轮还在传 A 时又加了 B 并调 run：等 A、B 都传完才返回，B 失败就返回 1', async () => {
    const { items, gates, run, tick } = setup()
    items.push({ status: 'waiting', fail: false })
    const first = run('c1')
    await tick()
    items.push({ status: 'waiting', fail: true })
    let secondDone = false
    const second = run('c1').then((n) => {
      secondDone = true
      return n
    })
    await tick()
    expect(secondDone).toBe(false) // 旧写法这里已经返回 0
    gates.shift()!() // A 传完；第一轮接着传 B
    await tick()
    expect(secondDone).toBe(false)
    gates.shift()!() // B 失败
    expect(await first).toBe(1)
    expect(await second).toBe(1)
  })

  it('没有在等的就直接返回当前失败张数', async () => {
    const { items, run } = setup()
    items.push({ status: 'failed', fail: true })
    expect(await run('c1')).toBe(1)
  })

  it('一轮跑完后再加的，下一次 run 照常传', async () => {
    const { items, gates, run, tick } = setup()
    items.push({ status: 'waiting', fail: false })
    const a = run('c1')
    await tick()
    gates.shift()!()
    expect(await a).toBe(0)
    items.push({ status: 'waiting', fail: true })
    const b = run('c1')
    await tick()
    gates.shift()!()
    expect(await b).toBe(1)
  })
})

describe('rowPatch：已传的那张框里改过的，保存前补存（PR-N 自审建议 1、2）', () => {
  const att = { amount: '285.15', category: 'amt_lodging' as const }
  it('一样就不发', () => {
    expect(rowPatch('285.15', 'amt_lodging', att)).toBeNull()
  })
  it('只改了金额：只发金额和来源 manual（不带类别，免得拿旧类别把刚改的类别改回去，Opus 建议 2）；清空只发金额', () => {
    expect(rowPatch('300', 'amt_lodging', att)).toEqual({ amount: '300.00', amount_source: 'manual' })
    expect(rowPatch('', 'amt_lodging', att)).toEqual({ amount: '' })
  })
  it('服务端这张还没类别、要记金额：类别一起带上（有金额就得有类别）', () => {
    expect(rowPatch('20', 'amt_office', { amount: null, category: null })).toEqual({ amount: '20.00', amount_source: 'manual', category: 'amt_office' })
  })
  it('只改了类别', () => {
    expect(rowPatch('285.15', 'amt_office', att)).toEqual({ category: 'amt_office' })
  })
  it('金额填得不对（12.345）不发，由页面拦住', () => {
    expect(rowPatch('12.345', 'amt_lodging', att)).toBeNull()
  })
  it('点过的发票 / 凭证类型没存上也补（PR #20 Codex 第 2 轮）', () => {
    const a = { amount: '285.15', category: 'amt_lodging' as const, kind: 'invoice' as const }
    expect(rowPatch('285.15', 'amt_lodging', a, 'other')).toEqual({ kind: 'other' })
    expect(rowPatch('285.15', 'amt_lodging', a, 'invoice')).toBeNull()
    expect(rowPatch('285.15', 'amt_lodging', a, null)).toBeNull()
    expect(rowPatch('300', 'amt_lodging', a, 'other')).toEqual({ kind: 'other', amount: '300.00', amount_source: 'manual' })
  })
})

describe('uploadFailure：哪些没传上是重试也没用的', () => {
  it('同一笔里重复的发票、已经删掉的那张：fatal，提示删掉', () => {
    const dup = uploadFailure(new ApiError(409, 'duplicate_invoice', '这张发票这一笔里已经有了，不用再传'))
    expect(dup).toEqual({ fatal: true, error: '这张发票这一笔里已经有了，不用再传，请删掉这张' })
    expect(uploadFailure(new ApiError(409, 'cancelled', '这张已经删掉了')).fatal).toBe(true)
  })
  it('别的 409、网络错误可以重试', () => {
    expect(uploadFailure(new ApiError(409, 'id_conflict', '冲突')).fatal).toBe(false)
    expect(uploadFailure(new Error('网络断了'))).toEqual({ fatal: false, error: '网络断了' })
  })
  it('格式不对、太大：fatal', () => {
    expect(uploadFailure(new ApiError(415, 'unsupported', 'x')).fatal).toBe(true)
    expect(uploadFailure(new ApiError(413, 'too_large', 'x')).fatal).toBe(true)
  })
})

describe('登记请求在路上时（PR-N Codex 第 3 轮）：这几行不能改、不能删，落定后再说', () => {
  const file = new File(['x'], '票.pdf', { type: 'application/pdf' })
  const item = (key: string): PendingFile => ({
    key,
    attId: `att-${key}`,
    file,
    kind: 'invoice',
    status: 'waiting',
    category: 'amt_transport',
    amount: '100',
    amountSource: 'manual',
    progress: 0,
  })
  /** 模拟队列：update 改数组 */
  function queueOf(xs: PendingFile[]) {
    const q = { xs }
    return { q, update: (fn: (xs: PendingFile[]) => PendingFile[]) => (q.xs = fn(q.xs)) }
  }
  function deferred() {
    let resolve!: () => void
    let reject!: (e: unknown) => void
    const promise = new Promise<void>((res, rej) => ((resolve = res), (reject = rej)))
    return { promise, resolve, reject }
  }

  it('请求发出后、回来前：不能改（必须修 1）、不能删（必须修 2）、不会再发一次、也不开始传；成了才算登记，改走服务端那一行', async () => {
    const { q, update } = queueOf([item('a'), item('b')])
    const d = deferred()
    const sent: unknown[] = []
    const done = planItems([q.xs[0]], true, (items) => (sent.push(items), d.promise), update)
    const a = () => q.xs.find((x) => x.key === 'a')!
    expect(a().planState).toBe('planning')
    expect([editable(a()), removable(a()), needsPlan(a()), uploadable(a())]).toEqual([false, false, false, false])
    expect(sent).toEqual([[{ id: 'att-a', kind: 'invoice', orig_name: '票.pdf', category: 'amt_transport', amount: '100.00', amount_source: 'manual' }]])
    // 没在登记的那张照常
    expect([editable(q.xs[1]), removable(q.xs[1])]).toEqual([true, true])
    d.resolve()
    expect(await done).toBe(true)
    expect(a().planState).toBe('planned')
    // 登记了：本机不改（改走那一行的 PATCH），能删（按附件 id 在服务端删），能传
    expect([editable(a()), removable(a()), deleteOnServer(a()), uploadable(a())]).toEqual([false, true, true, true])
  })

  it('明确被拒（4xx）：服务端没登记，解锁、照旧是本机的，重试会重新登记', async () => {
    const { q, update } = queueOf([item('a')])
    const ok = await planItems(q.xs, true, () => Promise.reject(new ApiError(422, 'invalid', '金额太大了')), update)
    expect(ok).toBe(false)
    expect([q.xs[0].planState, q.xs[0].status, editable(q.xs[0]), deleteOnServer({ ...q.xs[0], fatal: true })]).toEqual([undefined, 'failed', true, false])
    expect(needsPlan(q.xs[0])).toBe(true)
  })

  it('没收到明确答复（断网、5xx）：服务端可能已经登记了——仍锁着不让改，删要按 id 在服务端删，下次登记再带上', async () => {
    for (const err of [new Error('网络断了'), new ApiError(502, 'server', '服务器出错')]) {
      const { q, update } = queueOf([item('a')])
      expect(await planItems(q.xs, true, () => Promise.reject(err), update)).toBe(false)
      const a = q.xs[0]
      expect([a.planState, a.status, editable(a), removable(a), deleteOnServer({ ...a, fatal: true }), needsPlan(a)]).toEqual(['unknown', 'failed', false, true, true, true])
    }
    expect(stateAfterPlanError(new ApiError(409, 'id_conflict', 'x'), undefined)).toBeUndefined()
  })

  // PR-N Codex 第 4 轮：4xx 只说明「这一次」没提交；之前那次结果不明的请求可能已经登记上了（再登记同一个 id 是空操作），
  // 所以之前就是 unknown 的行不能因为后面一次 4xx（比如超过 50 张的 422）回到本机可改——改了也到不了服务端
  const err422 = () => new ApiError(422, 'invalid', '一次最多登记 50 张')
  const net = () => new Error('网络断了')
  /** 本机删除被拦：只能按附件 id 在服务端删（deleteOnServer），不论这一张是不是 fatal */
  const localDeleteBlocked = (a: PendingFile) => deleteOnServer(a) && deleteOnServer({ ...a, fatal: true })

  it('结果不明的行 + 下一次 422：仍是 unknown——不能改、不能只在本机删（按 id 在服务端删），下次登记再带上', async () => {
    const { q, update } = queueOf([item('a')])
    expect(await planItems(q.xs, true, () => Promise.reject(net()), update)).toBe(false)
    expect(q.xs[0].planState).toBe('unknown')
    // 重试：又登记一次，这次被明确拒了
    const retry = q.xs.filter((x) => needsPlan(x)).map((x) => ({ ...x, status: 'waiting' as const }))
    expect(await planItems(retry, true, () => Promise.reject(err422()), update)).toBe(false)
    const a = q.xs[0]
    expect([a.planState, a.status, editable(a), localDeleteBlocked(a), needsPlan(a)]).toEqual(['unknown', 'failed', false, true, true])
  })

  it('从没发出过的行 + 422：服务端没登记，回到本机可改、可在本机删', async () => {
    const { q, update } = queueOf([item('a')])
    expect(await planItems(q.xs, true, () => Promise.reject(err422()), update)).toBe(false)
    const a = q.xs[0]
    expect([a.planState, a.status, editable(a), removable(a), deleteOnServer({ ...a, fatal: true }), needsPlan(a)]).toEqual([undefined, 'failed', true, true, false, true])
  })

  it('同一次请求里两种行混在一起 + 422：之前结果不明的仍是 unknown，从没发出过的回到本机', async () => {
    const { q, update } = queueOf([{ ...item('old'), planState: 'unknown' }, item('new')])
    expect(await planItems(q.xs, true, () => Promise.reject(err422()), update)).toBe(false)
    const [old, fresh] = q.xs
    expect([old.planState, editable(old), localDeleteBlocked(old)]).toEqual(['unknown', false, true])
    expect([fresh.planState, editable(fresh), deleteOnServer({ ...fresh, fatal: true })]).toEqual([undefined, true, false])
    // 保存记账时随记账一起登记（EntryPage 的 failPlan）用的是同一个口径
    const after = statesAfterPlanError(new Map([['old', 'unknown'], ['new', undefined]]), err422())
    expect([...after]).toEqual([['old', 'unknown'], ['new', undefined]])
    // 没收到明确答复：两种都算 unknown
    expect([...statesAfterPlanError(new Map([['old', 'unknown'], ['new', undefined]]), net())]).toEqual([['old', 'unknown'], ['new', 'unknown']])
  })
})
