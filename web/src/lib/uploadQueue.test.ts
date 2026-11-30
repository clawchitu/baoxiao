import { describe, expect, it, vi } from 'vitest'
import { ensureKind, serialRunner } from './uploadQueue'

describe('ensureKind：上传后核对附件类型', () => {
  it('服务端存的是发票、用户最后选的是凭证：补一次 PATCH', async () => {
    const patch = vi.fn(async () => undefined)
    await ensureKind({ id: 'a1', kind: 'invoice' }, 'other', patch)
    expect(patch).toHaveBeenCalledWith('a1', 'other')
  })
  it('一样就不发请求', async () => {
    const patch = vi.fn(async () => undefined)
    await ensureKind({ id: 'a1', kind: 'other' }, 'other', patch)
    expect(patch).not.toHaveBeenCalled()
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
