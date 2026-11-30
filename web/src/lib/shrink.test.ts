import { describe, expect, it, vi } from 'vitest'
import { IMG_QUALITY, planShrink, shrinkImage, type ShrinkDeps } from './shrink'

describe('planShrink 压缩判断', () => {
  it('长边超过 1600 等比缩到 1600', () => {
    expect(planShrink(4032, 3024, 3_000_000)).toEqual({ width: 1600, height: 1200 })
    expect(planShrink(3024, 4032, 100)).toEqual({ width: 1200, height: 1600 })
  })
  it('不用缩、原本小于等于 400 KB 的不动', () => {
    expect(planShrink(1200, 900, 400 * 1024)).toBeNull()
    expect(planShrink(1600, 1600, 1000)).toBeNull()
  })
  it('不用缩但大于 400 KB 的照样重新编码', () => {
    expect(planShrink(1200, 900, 400 * 1024 + 1)).toEqual({ width: 1200, height: 900 })
  })
  it('尺寸拿不到时原样传', () => {
    expect(planShrink(0, 0, 9_000_000)).toBeNull()
  })
})

function fakeDeps(width: number, height: number, outSize: number) {
  const calls: Record<string, unknown[]> = { fillRect: [], drawImage: [], toBlob: [], canvas: [] }
  const ctx = {
    fillStyle: '',
    fillRect: (...a: unknown[]) => calls.fillRect.push([ctx.fillStyle, ...a]),
    drawImage: (...a: unknown[]) => calls.drawImage.push(a),
  }
  const deps: ShrinkDeps = {
    decode: vi.fn(async () => ({ source: {} as CanvasImageSource, width, height })),
    canvas: (w, h) => {
      calls.canvas.push([w, h])
      return {
        getContext: () => ctx as never,
        toBlob: (cb, type, q) => {
          calls.toBlob.push([type, q])
          cb(new Blob([new Uint8Array(outSize)], { type }))
        },
      }
    },
  }
  return { deps, calls }
}

const file = (size: number, type = 'image/png', name = '发票.png') => new File([new Uint8Array(size)], name, { type })

describe('shrinkImage（假 canvas）', () => {
  it('大图缩到 1600、JPEG 0.82、先铺白底', async () => {
    const { deps, calls } = fakeDeps(4000, 2000, 300_000)
    const out = await shrinkImage(file(5_000_000), deps)
    expect(out.type).toBe('image/jpeg')
    expect(out.name).toBe('发票.jpg')
    expect(out.size).toBe(300_000)
    expect(calls.canvas).toEqual([[1600, 800]])
    expect(calls.fillRect).toEqual([['#fff', 0, 0, 1600, 800]])
    expect(calls.toBlob).toEqual([['image/jpeg', IMG_QUALITY]])
  })
  it('小图不动', async () => {
    const { deps, calls } = fakeDeps(800, 600, 10)
    const f = file(100_000)
    expect(await shrinkImage(f, deps)).toBe(f)
    expect(calls.canvas).toEqual([])
  })
  it('压完更大就用原图', async () => {
    const { deps } = fakeDeps(3000, 3000, 2_000_000)
    const f = file(1_000_000)
    expect(await shrinkImage(f, deps)).toBe(f)
  })
  it('浏览器能解码的 HEIC：再小也转成 JPEG（服务端不收 HEIC）', async () => {
    const { deps, calls } = fakeDeps(800, 600, 200_000)
    const out = await shrinkImage(file(100_000, 'image/heic', 'IMG_0001.HEIC'), deps)
    expect(out.type).toBe('image/jpeg')
    expect(out.name).toBe('IMG_0001.jpg')
    expect(calls.canvas).toEqual([[800, 600]])
  })
  it('PDF、GIF 不碰；解不了的（HEIC）原样传', async () => {
    const { deps } = fakeDeps(3000, 3000, 10)
    const pdf = file(9_000_000, 'application/pdf', 'a.pdf')
    expect(await shrinkImage(pdf, deps)).toBe(pdf)
    const gif = file(9_000_000, 'image/gif', 'a.gif')
    expect(await shrinkImage(gif, deps)).toBe(gif)
    const heic = file(3_000_000, 'image/heic', 'a.heic')
    const failing: ShrinkDeps = { ...deps, decode: async () => Promise.reject(new Error('图片解码失败')) }
    expect(await shrinkImage(heic, failing)).toBe(heic)
  })
})
