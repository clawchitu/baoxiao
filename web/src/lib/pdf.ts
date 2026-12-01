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

/**
 * PDF 里单张图片最多这么多像素（解码前按图片字典的宽高判断）：超了 pdf.js 跳过这张图（只告警），页面其余照画。
 * 默认是不限，一张 Flate 压缩的 12000×12000 纯色图文件很小、解码却要几百 MB（PR #16 Codex 必须修）。
 * 4096×4096 足够扫描件和发票里的二维码、印章。
 */
export const MAX_IMAGE_PIXELS = 4096 * 4096

/**
 * 打开 PDF，先把要显示的每页尺寸（缩放 1 时，单位 pt）都取到：版面一次排好，放大缩小时不跳。
 * signal 一中止（关了预览）就 destroy 加载任务，连 worker 里正在做的解析一起停；打开失败也 destroy。
 */
export async function openPdf(data: Uint8Array, signal: AbortSignal): Promise<PdfOpened> {
  // cMapUrl：没嵌字体的中文 PDF 要用内置 CMap，构建时拷到这里（vite.config.ts 的 pdfjsCmaps）
  const task = getDocument({
    data,
    cMapUrl: '/assets/pdfjs-cmaps/',
    cMapPacked: true,
    maxImageSize: MAX_IMAGE_PIXELS,
    useWasm: false,
    enableXfa: false,
    stopAtErrors: false,
  })
  const destroy = () => void task.destroy()
  signal.addEventListener('abort', destroy, { once: true })
  try {
    if (signal.aborted) throw new Error('aborted')
    const doc = await task.promise
    const n = Math.min(doc.numPages, MAX_PAGES)
    const sizes = []
    for (let i = 1; i <= n; i++) {
      const vp = (await doc.getPage(i)).getViewport({ scale: 1 })
      sizes.push({ w: vp.width, h: vp.height })
    }
    if (!sizes.length) throw new Error('no pages')
    if (signal.aborted) throw new Error('aborted')
    return { doc, sizes, total: doc.numPages }
  } catch (e) {
    signal.removeEventListener('abort', destroy)
    destroy()
    throw e
  }
}

/** 画布像素上限：单张 250 万、单边 8192，所有页加起来 1600 万（约 64 MB）。放大时清晰度封顶，iOS 画布内存不爆 */
const CANVAS_PIXELS_MAX = 2_500_000
const CANVAS_SIDE_MAX = 8192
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
      scale = Math.min(scale, CANVAS_SIDE_MAX / base.width, CANVAS_SIDE_MAX / base.height)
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
