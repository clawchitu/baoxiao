/**
 * 附件全屏预览（黄总 12/1：刚上传的缩略图点了要能放大确认）。
 * - 所有缩略图共用：刚选、还没保存的（本机文件）和已经存好的（带登录的地址）都走这里。
 * - 在当前页面上盖一层，不跳页：表单里填的内容不丢；iOS 主屏独立窗口里也不会跳到没登录的 Safari。
 * - 图片：双指缩放、双击放大/还原、放大后单指拖动；右上角「关闭」，按 Esc 也能关。
 * - PDF：取回来转成 blob 嵌进来（服务端禁止被嵌入页面，blob 不受影响）；OFD 手机上没有阅读器，只提示。
 * 用 portal 挂到 body 上，不在表单里，里面的按钮不会触发提交。
 */
import { useEffect, useRef, useState, type PointerEvent as RPointerEvent } from 'react'
import { createPortal } from 'react-dom'
import { Icon } from '@/components/Icons'
import { currentEnv } from '@/lib/env'

export type ViewerSource = { name: string; doc: boolean } & ({ url: string } | { file: File; unsaved: true })

const MAX_SCALE = 5

export function FullViewer({ source, onClose }: { source: ViewerSource; onClose: () => void }) {
  const ofd = /\.ofd$/i.test(source.name)
  const [docUrl, setDocUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const imgUrl = !source.doc ? ('url' in source ? source.url : null) : null
  // 本机还没传的文件（图片或 PDF）：开预览时生成一个临时地址，关掉就释放
  const [localUrl, setLocalUrl] = useState<string | null>(null)
  useEffect(() => {
    // 在同一个 effect 里建、在它的 cleanup 里释放：开发模式 StrictMode 重放 effect 也不会用到已释放的地址
    if (!('file' in source) || ofd) return
    const u = URL.createObjectURL(source.file)
    // eslint-disable-next-line react-hooks/set-state-in-effect -- 地址要和释放配对，只能在 effect 里建
    setLocalUrl(u)
    return () => URL.revokeObjectURL(u)
  }, [source, ofd])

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

  // 已存好的 PDF：带登录取回来转成 blob 地址
  useEffect(() => {
    if (!source.doc || ofd || !('url' in source)) return
    let url: string | null = null
    let cancelled = false
    const ctl = new AbortController()
    const done = (b: Blob) => {
      if (cancelled) return
      url = URL.createObjectURL(b)
      setDocUrl(url)
    }
    fetch(source.url, { credentials: 'same-origin', signal: ctl.signal })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status)))))
      .then(done)
      .catch(() => !cancelled && setFailed(true))
    return () => {
      cancelled = true
      ctl.abort()
      if (url) URL.revokeObjectURL(url)
    }
  }, [source, ofd])

  const shownImg = imgUrl ?? localUrl
  const shownDoc = 'file' in source ? localUrl : docUrl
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
          <p className="p-6 text-[16px] leading-relaxed text-white/90">
            {'file' in source ? 'OFD 发票在这里看不了；保存后会一起存好，结算时打包。' : 'OFD 发票在这里看不了，已经存好了，结算时会一起打包；电脑上可以点「新窗口打开」下载。'}
          </p>
        ) : failed ? (
          <p className="p-6 text-[16px] text-white/90">没打开，请稍后再试。</p>
        ) : shownDoc ? (
          <iframe src={shownDoc} title={source.name || 'PDF'} className="size-full bg-white" />
        ) : (
          <p className="p-6 text-[16px] text-white/80">正在打开…</p>
        )}
      </div>
    </div>,
    document.body,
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
