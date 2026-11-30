/*
 * 浏览器里压缩图片（照原版 reference/v13/mobile/index.html 的 shrinkImage；design.md 第 7 节）：
 * 长边超过 1600 等比缩小，JPEG 质量 0.82，透明底转白；原本小于 400 KB 且不用缩的不动；压完反而更大的用原图。
 * 不是图片（PDF）、GIF/SVG 原样传。服务端不收的图片格式（HEIC 等）浏览器能解码就一律转成 JPEG（不管大小）；
 * 解不了就原样传，服务端按文件头拒绝时再提示。
 */

export const IMG_MAX_SIDE = 1600
export const IMG_QUALITY = 0.82
export const KEEP_BELOW_BYTES = 400 * 1024

/** 只算要不要缩、缩成多大（纯函数，Vitest 测它）。返回 null = 原样传 */
export function planShrink(width: number, height: number, size: number): { width: number; height: number } | null {
  if (!width || !height) return null
  const scale = Math.min(1, IMG_MAX_SIDE / Math.max(width, height))
  if (scale >= 1 && size <= KEEP_BELOW_BYTES) return null
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) }
}

/** 服务端认的图片格式；别的（HEIC、AVIF、BMP…）能解码就必须转成 JPEG */
export function serverAccepts(type: string): boolean {
  return /^image\/(jpeg|png|webp)$/i.test(type)
}

export function shouldTryShrink(type: string): boolean {
  return /^image\//.test(type) && !/gif|svg/i.test(type)
}

export interface ShrinkDeps {
  /** 解码成可以画到 canvas 上的东西，给出像素尺寸 */
  decode: (file: Blob) => Promise<{ source: CanvasImageSource; width: number; height: number; close?: () => void }>
  /** 新建画布 */
  canvas: (w: number, h: number) => {
    getContext: (id: '2d') => Pick<CanvasRenderingContext2D, 'fillStyle' | 'fillRect' | 'drawImage'> | null
    toBlob: (cb: (b: Blob | null) => void, type: string, quality: number) => void
  }
}

function browserDeps(): ShrinkDeps {
  return {
    decode: (file) =>
      new Promise((resolve, reject) => {
        const url = URL.createObjectURL(file)
        const img = new Image()
        img.onload = () => resolve({ source: img, width: img.naturalWidth || img.width, height: img.naturalHeight || img.height, close: () => URL.revokeObjectURL(url) })
        img.onerror = () => {
          URL.revokeObjectURL(url)
          reject(new Error('图片解码失败'))
        }
        img.src = url
      }),
    canvas: (w, h) => {
      const cv = document.createElement('canvas')
      cv.width = w
      cv.height = h
      return cv
    },
  }
}

export async function shrinkImage(file: File, deps: ShrinkDeps = browserDeps()): Promise<File> {
  if (!shouldTryShrink(file.type || '')) return file
  let decoded: Awaited<ReturnType<ShrinkDeps['decode']>> | null = null
  try {
    decoded = await deps.decode(file)
    const mustConvert = !serverAccepts(file.type)
    const plan = planShrink(decoded.width, decoded.height, file.size) ?? (mustConvert && decoded.width && decoded.height ? planShrink(decoded.width, decoded.height, Infinity) : null)
    if (!plan) return file
    const cv = deps.canvas(plan.width, plan.height)
    const cx = cv.getContext('2d')
    if (!cx) return file
    cx.fillStyle = '#fff' // 透明底转白，避免发票变黑块
    cx.fillRect(0, 0, plan.width, plan.height)
    cx.drawImage(decoded.source, 0, 0, plan.width, plan.height)
    const out = await new Promise<Blob | null>((res) => cv.toBlob(res, 'image/jpeg', IMG_QUALITY))
    if (!out || (!mustConvert && out.size >= file.size)) return file
    const base = (file.name || 'invoice').replace(/\.[^.]+$/, '')
    return new File([out], `${base}.jpg`, { type: 'image/jpeg' })
  } catch {
    return file
  } finally {
    decoded?.close?.()
  }
}
