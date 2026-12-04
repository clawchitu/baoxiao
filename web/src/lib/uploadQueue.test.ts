import { describe, expect, it } from 'vitest'
import { ApiError } from '@/api/client'
import { plannedOf, rowPatch, serialRunner, uploadAmount, uploadFailure } from './uploadQueue'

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
