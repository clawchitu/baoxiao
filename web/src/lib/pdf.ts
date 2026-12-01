/**
 * PDF 预览用的 pdf.js（PR-L）：只在打开 PDF 预览时由 FullViewer 动态 import，打成单独的 chunk，首屏不下载。
 * - 用 legacy 版：带兼容补丁，旧一点的 iOS Safari 也能跑。
 * - worker 是同源打包出来的静态文件（/assets/…），CSP 的 script-src 'self'（worker-src 回落到它）就够，不用放宽。
 * - pdf.js 6 已经没有 eval / new Function 的代码路径（以前的 isEvalSupported 选项已删）；wasm 解码关掉
 *   （要 'wasm-unsafe-eval'），JPEG2000 等走纯 JS 兜底。
 */
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy } from 'pdfjs-dist/legacy/build/pdf.mjs'
import workerUrl from 'pdfjs-dist/legacy/build/pdf.worker.min.mjs?url'

GlobalWorkerOptions.workerSrc = workerUrl

export type { PDFDocumentProxy }

/** 最多显示的页数：发票、行程单一般 1–2 页；页数太多的手机内存扛不住 */
export const MAX_PAGES = 20

export type PdfOpened = { doc: PDFDocumentProxy; sizes: { w: number; h: number }[]; total: number }

/** 打开 PDF，先把要显示的每页尺寸（缩放 1 时，单位 pt）都取到：版面一次排好，放大缩小时不跳 */
export async function openPdf(data: Uint8Array): Promise<PdfOpened> {
  // cMapUrl：没嵌字体的中文 PDF 要用内置 CMap，构建时拷到这里（vite.config.ts 的 pdfjsCmaps）
  const doc = await getDocument({ data, cMapUrl: '/assets/pdfjs-cmaps/', cMapPacked: true, useWasm: false, enableXfa: false, stopAtErrors: false }).promise
  try {
    const n = Math.min(doc.numPages, MAX_PAGES)
    const sizes = []
    for (let i = 1; i <= n; i++) {
      const vp = (await doc.getPage(i)).getViewport({ scale: 1 })
      sizes.push({ w: vp.width, h: vp.height })
    }
    if (!sizes.length) throw new Error('no pages')
    return { doc, sizes, total: doc.numPages }
  } catch (e) {
    void doc.loadingTask.destroy()
    throw e
  }
}

/** 画布像素上限：单张 250 万，所有页加起来 1600 万（约 64 MB）。放大时清晰度封顶，iOS 画布内存不爆 */
const CANVAS_PIXELS_MAX = 2_500_000
const CANVAS_PIXELS_TOTAL = 16_000_000

/** 把第 pageNo 页画到 canvas 上，CSS 宽 cssWidth；pages 是一共画几页（分摊像素上限）；返回取消函数 */
export function renderPage(doc: PDFDocumentProxy, pageNo: number, pages: number, canvas: HTMLCanvasElement, cssWidth: number, onDone: (ok: boolean) => void) {
  const maxPixels = Math.min(CANVAS_PIXELS_MAX, CANVAS_PIXELS_TOTAL / Math.max(1, pages))
  let cancelled = false
  let task: { cancel: () => void } | null = null
  void (async () => {
    try {
      const page = await doc.getPage(pageNo)
      if (cancelled) return
      const base = page.getViewport({ scale: 1 })
      let scale = (cssWidth / base.width) * Math.min(window.devicePixelRatio || 1, 2)
      const area = base.width * base.height * scale * scale
      if (area > maxPixels) scale *= Math.sqrt(maxPixels / area)
      const vp = page.getViewport({ scale })
      canvas.width = Math.floor(vp.width)
      canvas.height = Math.floor(vp.height)
      const t = page.render({ canvas, viewport: vp })
      task = t
      await t.promise
      if (!cancelled) onDone(true)
    } catch {
      if (!cancelled) onDone(false)
    }
  })()
  return () => {
    cancelled = true
    task?.cancel()
  }
}
