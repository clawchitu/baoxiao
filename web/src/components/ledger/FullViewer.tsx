/**
 * 附件全屏预览（黄总 12/1：刚上传的缩略图点了要能放大确认）。
 * - 所有缩略图共用：刚选、还没保存的（本机文件）和已经存好的（带登录的地址）都走这里。
 * - 在当前页面上盖一层，不跳页：表单里填的内容不丢；iOS 主屏独立窗口里也不会跳到没登录的 Safari。
 * - 图片：双指缩放、双击放大/还原、放大后单指拖动；右上角「关闭」，按 Esc 也能关。
 * - PDF（PR-L）：pdf.js 懒加载（单独的 chunk，只在打开 PDF 时下载），每页画成画布纵向排，多页都能滚着看；
 *   双指或「＋ / －」放大。iOS 上 iframe 只显示第 1 页、不能滚，所以不用 iframe。
 * - OFD：暂不支持预览，只提示。
 * 用 portal 挂到 body 上，不在表单里，里面的按钮不会触发提交。
 */
import { useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent as RPointerEvent } from 'react'
import { createPortal } from 'react-dom'
import { Icon } from '@/components/Icons'
import { currentEnv } from '@/lib/env'
import { MAX_UPLOAD_BYTES } from '@/lib/uploadQueue'
import type { PdfOpened } from '@/lib/pdf'

/** ofd：按类型 application/ofd 或扩展名认出来的 OFD（没扩展名的已存附件也认） */
/** long：我们自己排的长 PDF（发票打印版）：按需取、滚到哪页画哪页，不受 15 MB、20 页的限制 */
export type ViewerSource = { name: string; doc: boolean; ofd?: boolean } & ({ url: string; long?: boolean } | { file: File; unsaved: true })

const MAX_SCALE = 5

export function FullViewer({ source, onClose }: { source: ViewerSource; onClose: () => void }) {
  const ofd = !!source.ofd || /\.ofd$/i.test(source.name)
  const imgUrl = !source.doc ? ('url' in source ? source.url : null) : null
  // 本机还没传的图片：开预览时生成一个临时地址，关掉就释放（PDF 直接读文件内容，不用地址）
  const [localUrl, setLocalUrl] = useState<string | null>(null)
  useEffect(() => {
    // 在同一个 effect 里建、在它的 cleanup 里释放：开发模式 StrictMode 重放 effect 也不会用到已释放的地址
    if (!('file' in source) || source.doc) return
    const u = URL.createObjectURL(source.file)
    // eslint-disable-next-line react-hooks/set-state-in-effect -- 地址要和释放配对，只能在 effect 里建
    setLocalUrl(u)
    return () => URL.revokeObjectURL(u)
  }, [source])

  // Esc 关闭；预览期间页面不跟着滚
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    const prev = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', onKey)
      document.body.style.overflow = prev
    }
  }, [onClose])

  const shownImg = imgUrl ?? localUrl
  return createPortal(
    <div role="dialog" aria-modal="true" aria-label={`预览 ${source.name || '附件'}`} className="fixed inset-0 z-[100] flex flex-col bg-black" data-testid="full-viewer">
      <div className="flex items-center gap-3 px-3 pb-2 pt-[max(env(safe-area-inset-top),10px)] text-white">
        <span className="min-w-0 flex-1 truncate text-[15px]">{source.name || '附件'}</span>
        {'url' in source && !currentEnv().standalone && (
          <a href={source.url} target="_blank" rel="noreferrer" className="flex h-11 items-center rounded-full bg-white/15 px-4 text-[15px] font-bold text-white" data-testid="viewer-download">
            新窗口打开
          </a>
        )}
        <button
          type="button"
          onClick={onClose}
          className="flex h-11 items-center gap-1 rounded-full bg-white/15 px-4 text-[16px] font-bold text-white"
          data-testid="viewer-close"
        >
          <Icon name="x" size={18} />
          关闭
        </button>
      </div>
      <div className="relative min-h-0 flex-1 pb-[env(safe-area-inset-bottom)]">
        {!source.doc ? (
          shownImg ? <ZoomImage src={shownImg} alt={source.name || '附件'} /> : null
        ) : ofd ? (
          <p className="p-6 text-[16px] leading-relaxed text-white/90" data-testid="viewer-ofd">
            OFD 文件暂不支持预览
          </p>
        ) : (
          <PdfView source={source} />
        )}
      </div>
    </div>,
    document.body,
  )
}

type PdfModule = typeof import('@/lib/pdf')
type PdfState = { s: 'loading' } | { s: 'failed'; msg: string } | { s: 'ok'; mod: PdfModule; opened: PdfOpened }

/** PDF：取到文件内容（本机文件直接读；已存好的带登录取回），pdf.js 懒加载后逐页画成画布，纵向排、能滚到最后一页 */
function PdfView({ source }: { source: ViewerSource }) {
  const [st, setSt] = useState<PdfState>({ s: 'loading' })
  useEffect(() => {
    let cancelled = false
    // 关预览时中止：取文件的 fetch、pdf.js 的加载任务（从创建起就能停）和已打开的文档都跟着它释放
    const ctl = new AbortController()
    const fail = (msg: string) => !cancelled && setSt({ s: 'failed', msg })
    const tooBig = '文件太大，不能预览。'
    const open = async (mod: PdfModule, from: Uint8Array | { url: string }) => {
      try {
        const opened = await mod.openPdf(from, ctl.signal)
        if (!cancelled) setSt({ s: 'ok', mod, opened })
      } catch {
        fail('这份 PDF 打不开。')
      }
    }
    void (async () => {
      let from: Uint8Array | { url: string }
      let mod: PdfModule
      try {
        if ('url' in source && source.long) {
          from = { url: new URL(source.url, window.location.href).href }
          mod = await import('@/lib/pdf')
          if (!cancelled) await open(mod, from)
          return
        }
        // 读进内存前先看大小：本机文件还没过上传的 15 MB 检查（PR #16 Codex 必须修）；已存的服务端已封顶，取回后再核一次
        if ('file' in source && source.file.size > MAX_UPLOAD_BYTES) return fail(tooBig)
        const blob =
          'file' in source
            ? source.file
            : await fetch(source.url, { credentials: 'same-origin', signal: ctl.signal }).then((r) => {
                if (!r.ok) throw new Error(String(r.status))
                if (Number(r.headers.get('content-length') ?? 0) > MAX_UPLOAD_BYTES) throw Object.assign(new Error('too big'), { tooBig: true })
                return r.blob()
              })
        if (blob.size > MAX_UPLOAD_BYTES) return fail(tooBig)
        from = new Uint8Array(await blob.arrayBuffer())
        mod = await import('@/lib/pdf')
      } catch (e) {
        return fail((e as { tooBig?: boolean }).tooBig ? tooBig : '没打开，请稍后再试。')
      }
      if (!cancelled) await open(mod, from)
    })()
    return () => {
      cancelled = true
      ctl.abort()
    }
  }, [source])
  if (st.s === 'loading') return <p className="p-6 text-[16px] text-white/80">正在打开…</p>
  if (st.s === 'failed')
    return (
      <p className="p-6 text-[16px] leading-relaxed text-white/90" data-testid="viewer-pdf-failed">
        {st.msg}
        {'url' in source && !currentEnv().standalone && ' 电脑上可以点右上角「新窗口打开」。'}
      </p>
    )
  return <PdfPages mod={st.mod} opened={st.opened} />
}

const PDF_ZOOMS = [1, 1.5, 2, 3, 4]

/**
 * 每页一张画布，宽度适配屏幕，纵向滚动；放大：双指缩放或右下角「＋ / －」。放大后重新按新宽度画（字是清楚的），
 * 横竖都能滚着看。双指缩放只在这个区域里生效，不会把整个页面（连同「关闭」按钮）放大。
 */
function PdfPages({ mod, opened }: { mod: PdfModule; opened: PdfOpened }) {
  const box = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  const [boxW, setBoxW] = useState(0)
  const [zoom, setZoom] = useState(1)
  const anchor = useRef<{ fx: number; fy: number; cx: number; cy: number } | null>(null)
  const zoomRef = useRef(zoom)
  useEffect(() => {
    zoomRef.current = zoom
  }, [zoom])

  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    const measure = () => setBoxW(el.clientWidth)
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  /** 以 (cx, cy)（相对滚动区域左上角）为中心缩放到 z */
  const zoomTo = useCallback((z: number, cx?: number, cy?: number) => {
    const el = box.current
    if (!el) return
    const next = Math.min(PDF_ZOOMS[PDF_ZOOMS.length - 1], Math.max(1, Math.round(z * 100) / 100))
    const x = cx ?? el.clientWidth / 2
    const y = cy ?? el.clientHeight / 2
    anchor.current = { fx: (el.scrollLeft + x) / el.scrollWidth, fy: (el.scrollTop + y) / el.scrollHeight, cx: x, cy: y }
    setZoom(next)
  }, [])
  useLayoutEffect(() => {
    const el = box.current
    const a = anchor.current
    if (!el || !a) return
    anchor.current = null
    el.scrollLeft = a.fx * el.scrollWidth - a.cx
    el.scrollTop = a.fy * el.scrollHeight - a.cy
  }, [zoom])

  // 双指缩放：手势过程中整体 CSS 放大看效果，松手后按新宽度重画
  useEffect(() => {
    const el = box.current
    if (!el) return
    let pinch: { d0: number; z0: number; cx: number; cy: number; f: number } | null = null
    const dist = (t: TouchList) => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY)
    const onStart = (e: TouchEvent) => {
      if (e.touches.length !== 2) return
      const r = el.getBoundingClientRect()
      pinch = {
        d0: dist(e.touches) || 1,
        z0: zoomRef.current,
        cx: (e.touches[0].clientX + e.touches[1].clientX) / 2 - r.left,
        cy: (e.touches[0].clientY + e.touches[1].clientY) / 2 - r.top,
        f: 1,
      }
      if (inner.current) inner.current.style.transformOrigin = `${el.scrollLeft + pinch.cx}px ${el.scrollTop + pinch.cy}px`
    }
    const onMove = (e: TouchEvent) => {
      if (!pinch || e.touches.length !== 2) return
      e.preventDefault()
      const z = Math.min(PDF_ZOOMS[PDF_ZOOMS.length - 1], Math.max(1, (pinch.z0 * dist(e.touches)) / pinch.d0))
      pinch.f = z / pinch.z0
      if (inner.current) inner.current.style.transform = `scale(${pinch.f})`
    }
    const onEnd = (e: TouchEvent) => {
      if (!pinch || e.touches.length >= 2) return
      const p = pinch
      pinch = null
      if (inner.current) inner.current.style.transform = ''
      if (Math.abs(p.f - 1) > 0.02) zoomTo(p.z0 * p.f, p.cx, p.cy)
    }
    const stop = (e: Event) => e.preventDefault() // iOS Safari 的整页缩放手势
    el.addEventListener('touchstart', onStart, { passive: true })
    el.addEventListener('touchmove', onMove, { passive: false })
    el.addEventListener('touchend', onEnd)
    el.addEventListener('touchcancel', onEnd)
    el.addEventListener('gesturestart', stop)
    return () => {
      el.removeEventListener('touchstart', onStart)
      el.removeEventListener('touchmove', onMove)
      el.removeEventListener('touchend', onEnd)
      el.removeEventListener('touchcancel', onEnd)
      el.removeEventListener('gesturestart', stop)
    }
  }, [zoomTo])

  // 电脑上别铺满 1280 宽：一页最宽 900px
  const pageW = Math.floor(Math.min(Math.max(boxW - 24, 0), 900) * zoom)
  return (
    <>
      <div ref={box} className="absolute inset-0 overflow-auto overscroll-contain" data-testid="pdf-scroll" data-zoom={zoom}>
        <div ref={inner} className="flex w-max min-w-full flex-col items-center gap-3 p-3">
          {pageW > 0 &&
            opened.sizes.map((s, i) => <PdfPage key={i} mod={mod} doc={opened.doc} pageNo={i + 1} pages={opened.lazy ? Math.min(mod.LAZY_PAGES, opened.sizes.length) : opened.sizes.length} lazy={opened.lazy} width={pageW} height={Math.round((pageW * s.h) / s.w)} />)}
          {opened.total > opened.sizes.length && (
            <p className="py-2 text-[14px] text-white/80">
              只显示前 {opened.sizes.length} 页（共 {opened.total} 页），其余请在电脑上看。
            </p>
          )}
        </div>
      </div>
      <div className="pointer-events-none absolute bottom-[max(env(safe-area-inset-bottom),12px)] right-3 flex items-center gap-2">
        <span className="rounded-full bg-black/60 px-3 py-1.5 text-[13px] text-white" data-testid="pdf-page-count">
          共 {opened.total} 页
        </span>
        <button
          type="button"
          aria-label="缩小"
          data-testid="pdf-zoom-out"
          disabled={zoom <= 1}
          onClick={() => zoomTo([...PDF_ZOOMS].reverse().find((z) => z < zoom - 0.001) ?? 1)}
          className="pointer-events-auto flex size-11 items-center justify-center rounded-full bg-black/60 text-[22px] font-bold text-white disabled:opacity-40"
        >
          －
        </button>
        <button
          type="button"
          aria-label="放大"
          disabled={zoom >= PDF_ZOOMS[PDF_ZOOMS.length - 1]}
          onClick={() => zoomTo(PDF_ZOOMS.find((z) => z > zoom + 0.001) ?? zoom)}
          className="pointer-events-auto flex size-11 items-center justify-center rounded-full bg-black/60 text-[22px] font-bold text-white disabled:opacity-40"
          data-testid="pdf-zoom-in"
        >
          ＋
        </button>
      </div>
    </>
  )
}

function PdfPage({ mod, doc, pageNo, pages, lazy, width, height }: { mod: PdfModule; doc: PdfOpened['doc']; pageNo: number; pages: number; lazy: boolean; width: number; height: number }) {
  const ref = useRef<HTMLCanvasElement>(null)
  // 记的是哪个宽度画完了：放大后重画期间不算「画好了」
  const [done, setDone] = useState<{ width: number; ok: boolean } | null>(null)
  // lazy：离屏幕上下一屏以内才画，滚远了就放掉
  const [near, setNear] = useState(!lazy)
  useEffect(() => {
    const c = ref.current
    if (!lazy || !c) return
    const io = new IntersectionObserver((es) => setNear(es[es.length - 1].isIntersecting), { root: c.closest('[data-testid="pdf-scroll"]'), rootMargin: '100% 0px' })
    io.observe(c)
    return () => io.disconnect()
  }, [lazy])
  useEffect(() => {
    const c = ref.current
    if (!c || !near) return
    const cancel = mod.renderPage(doc, pageNo, pages, c, width, (ok) => setDone({ width, ok }))
    return () => {
      cancel()
      if (lazy) setDone(null)
    }
  }, [mod, doc, pageNo, pages, width, near, lazy])
  useEffect(() => {
    const c = ref.current
    if (lazy && !near && c?.width) mod.releasePage(doc, pageNo, c)
  }, [mod, doc, pageNo, lazy, near])
  const state = done?.width !== width ? '' : done.ok ? 'ok' : 'failed'
  // 关掉时把画布清空：iOS Safari 不及时回收画布内存
  useEffect(() => {
    const c = ref.current
    return () => {
      if (c) c.width = c.height = 0
    }
  }, [])
  return (
    <div className="relative shrink-0 bg-white" style={{ width, height }}>
      <canvas ref={ref} className="block size-full" aria-label={`第 ${pageNo} 页`} data-testid="pdf-page" data-rendered={state} />
      {state === 'failed' && <p className="absolute inset-0 flex items-center justify-center text-[15px] text-[#4b5563]">这一页画不出来</p>}
    </div>
  )
}

/** 双指缩放 + 双击放大/还原 + 放大后拖动；不依赖浏览器的整页缩放（那样「关闭」按钮会被放大挤出屏幕） */
function ZoomImage({ src, alt }: { src: string; alt: string }) {
  const [t, setT] = useState({ s: 1, x: 0, y: 0 })
  const pts = useRef(new Map<number, { x: number; y: number }>())
  const start = useRef<{ d: number; s: number; x: number; y: number; px: number; py: number } | null>(null)
  const lastTap = useRef(0)
  const moved = useRef(false)
  const [dragging, setDragging] = useState(false)

  const dist = () => {
    const [a, b] = [...pts.current.values()]
    return Math.hypot(a.x - b.x, a.y - b.y)
  }
  const onDown = (e: RPointerEvent) => {
    ;(e.currentTarget as Element).setPointerCapture?.(e.pointerId)
    pts.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    setDragging(true)
    if (pts.current.size === 1) moved.current = false
    else moved.current = true
    if (pts.current.size === 2) start.current = { d: dist(), s: t.s, x: t.x, y: t.y, px: 0, py: 0 }
    else if (pts.current.size === 1) start.current = { d: 0, s: t.s, x: t.x, y: t.y, px: e.clientX, py: e.clientY }
  }
  const onMove = (e: RPointerEvent) => {
    if (!pts.current.has(e.pointerId) || !start.current) return
    pts.current.set(e.pointerId, { x: e.clientX, y: e.clientY })
    const st = start.current
    if (Math.hypot(e.clientX - st.px, e.clientY - st.py) > 8) moved.current = true
    if (pts.current.size === 2 && st.d > 0) {
      const s = Math.min(MAX_SCALE, Math.max(1, (st.s * dist()) / st.d))
      setT((p) => (s === 1 ? { s: 1, x: 0, y: 0 } : { ...p, s }))
    } else if (pts.current.size === 1 && t.s > 1) {
      setT((p) => ({ ...p, x: st.x + e.clientX - st.px, y: st.y + e.clientY - st.py }))
    }
  }
  const onUp = (e: RPointerEvent) => {
    pts.current.delete(e.pointerId)
    start.current = null
    if (pts.current.size === 0) {
      setDragging(false)
      const now = Date.now()
      if (moved.current) lastTap.current = 0
      else if (now - lastTap.current < 300) {
        setT((p) => (p.s > 1 ? { s: 1, x: 0, y: 0 } : { s: 2.5, x: 0, y: 0 }))
        lastTap.current = 0
      } else lastTap.current = now
    } else if (pts.current.size === 1) {
      const [p] = [...pts.current.values()]
      start.current = { d: 0, s: t.s, x: t.x, y: t.y, px: p.x, py: p.y }
    }
  }
  return (
    <div
      className="absolute inset-0 flex touch-none select-none items-center justify-center overflow-hidden"
      onPointerDown={onDown}
      onPointerMove={onMove}
      onPointerUp={onUp}
      onPointerCancel={onUp}
      data-testid="zoom-area"
    >
      <img
        src={src}
        alt={alt}
        draggable={false}
        className="max-h-full max-w-full object-contain"
        style={{ transform: `translate(${t.x}px, ${t.y}px) scale(${t.s})`, transition: dragging ? 'none' : 'transform 0.15s' }}
        data-testid="viewer-img"
        data-scale={t.s}
      />
    </div>
  )
}
