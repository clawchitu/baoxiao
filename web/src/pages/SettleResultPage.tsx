/*
 * 结果页（plan.md L3、PR11；design.md 第 10 节）：生成之后、或从历史月份点进来，都到这里拿文件。
 * 三条出路：
 * - 下载：普通链接跳转（服务端 Content-Disposition: attachment），不用 Blob；
 * - 分享文件：浏览器能分享文件才显示。分享用的 zip 在页面打开时就预先取好，点按时直接调 navigator.share
 *   （等网络会错过 iOS 要求的「点按之后马上调用」）；太大没预取、没取好或分享失败，退回下载；
 * - 复制下载链接：24 小时免登录链接；复制不了就显示可长按选中的文本框。
 * 另可单独下载报销单.xlsx、车补单.docx。微信里顶部黄条，并把「复制下载链接」和单独下载放到前面；电脑只给下载。
 * iOS 加到主屏的独立窗口（PR-S，模拟器实测）：链接下载只会弹出一个空白的内置浏览器页，什么都存不下来。
 * 所以独立窗口里能分享文件时，zip 和每个单独文件的按钮都改成「保存」：页面打开就把文件取好，点了直接弹分享面板
 * （「存储到“文件”」或发微信）；文件没取好或太大时提示用「复制下载链接」到 Safari 里下。
 * 不能分享文件的老系统才退回免登录链接在新窗口打开（PR #8 Opus 建议 2）。
 * 分享时不带 title：带了 iOS「存储到文件」会多存一个 text.txt。
 */
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { errorMessage, isApiError } from '@/api/client'
import { createLink, downloadUrl, fileLabel, usePublicLinks, useSettlement, type SettlementDetail } from '@/api/settle'
import { Icon } from '@/components/Icons'
import { FullViewer } from '@/components/ledger/FullViewer'
import { ArchiveTag, WechatBar } from '@/components/settle/Bits'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { copyFromPromise } from '@/lib/clipboard'
import { monthLabel } from '@/lib/dates'
import { afterDownloadHint, canShareFiles, currentEnv, SHARE_PREFETCH_MAX, type Env } from '@/lib/env'
import { formatDateTime } from '@/lib/format'
import { formatMoney } from '@/lib/money'
import { cn } from '@/lib/utils'

export function SettleResultPage() {
  const { id = '' } = useParams()
  const q = useSettlement(id)
  if (q.isPending) return <Loading />
  if (q.isError)
    return (
      <>
        <PageHeader title="报销包" back="/settle/history" />
        {isApiError(q.error, 404) ? <Card className="text-center text-base">没有找到这一版存档。</Card> : <ErrorCard error={q.error} onRetry={() => q.refetch()} />}
      </>
    )
  return <Result s={q.data} />
}

function sizeText(n: number | null): string {
  if (n == null) return ''
  return n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`
}

/** 下载地址：一般是带登录的地址；独立窗口里是免登录链接，还没建好时是 undefined（按钮先不能点） */
type HrefOf = (file: string) => string | undefined

function Result({ s }: { s: SettlementDetail }) {
  const env = currentEnv()
  const zip = s.files.find((f) => f.file === 'zip')!
  const print = s.files.find((f) => f.file === 'pdf')
  const singles = s.files.filter((f) => f.file !== 'zip' && f.file !== 'pdf')
  const [hint, setHint] = useState<string | null>(null)
  const onDownload = () => setHint(afterDownloadHint(env))
  // 独立窗口里能分享文件：所有按钮都走分享（见文件头）；手机浏览器里只有「分享文件」用预取的 zip
  const shareFiles = !env.wechat && canShareFiles()
  const saveMode = env.standalone && shareFiles
  const pre = usePrefetch(s, saveMode ? 'all' : env.platform !== 'desktop' && shareFiles ? 'zip' : 'none')
  const links = usePublicLinks(
    s.id,
    s.files.map((f) => f.file),
    env.standalone && !saveMode,
  )
  const hrefOf: HrefOf = (file) => (env.standalone ? links.data?.[file] : downloadUrl(s.id, file))
  const t = s.totals
  return (
    <>
      <PageHeader title={`${monthLabel(s.month)} 报销包`} back={`/settle/${s.month}`} />
      <WechatBar env={env} />
      <Card className="mt-3 mb-3" data-testid="result-summary">
        <div className="flex items-start justify-between gap-3">
          <div>
            <b className="text-[17px]">第 {s.version} 版</b>
            <span className="block text-[14px] text-muted-foreground">{formatDateTime(s.created_at)} 生成</span>
          </div>
          <div className="text-right">
            <b className="text-[22px] tabular-nums">{formatMoney(s.total)}</b>
            <ArchiveTag changed={s.changed} />
          </div>
        </div>
        <p className="mt-2 text-[14.5px] leading-relaxed text-muted-foreground">
          {s.row_count ? `报销单 ${s.row_count} 行${s.sheet_count > 1 ? `（${s.sheet_count} 张）` : ''} · 发票 ${s.invoice_count} 张` : '没有主报销单'}
          {s.has_docx ? ` · 车补 ${t.km_total} 公里 ${formatMoney(t.car_amount)}（${s.car_rate} 元/公里）` : ''}
        </p>
        {s.changed && (
          <p className="mt-2 rounded-lg bg-[#fffbeb] px-3 py-2 text-[14.5px] text-[#92400e]">
            存档之后这个月的数据有改动。这里下载的是当时生成的那份；要按现在的数据出一份，回
            <Link to={`/settle/${s.month}`} className="font-semibold text-primary">
              结算页
            </Link>
            重新生成。
          </p>
        )}
      </Card>

      <Card className="mb-3">
        {env.wechat ? (
          <>
            <CopyLink s={s} primary />
            <Singles hrefOf={hrefOf} env={env} files={singles} primary onDownload={onDownload} />
            <DlLink href={hrefOf('zip')} env={env} onClick={onDownload} className={btn('ghost', 'mt-2.5')} testId="download-zip">
              <Icon name="dl" size={18} />
              下载报销包 zip（{sizeText(zip.size)}）
            </DlLink>
          </>
        ) : saveMode ? (
          <>
            <SaveButton state={pre.zip} kind="primary" testId="download-zip" onSaved={() => setHint(SAVED_HINT)}>
              <Icon name="dl" size={20} />
              保存报销包 zip
            </SaveButton>
            <CardHint className="mt-1.5 text-center">
              {zip.name}
              {zip.size != null ? ` · ${sizeText(zip.size)}` : ''}
            </CardHint>
            <p className="mt-2 rounded-lg bg-muted px-3 py-2 text-[14.5px] leading-relaxed text-muted-foreground" data-testid="save-how">
              点了会弹出分享面板：选「存储到“文件”」存到手机，或者直接发给微信好友、「文件传输助手」。
            </p>
            {hint && (
              <p role="status" className="mt-2 rounded-lg bg-accent px-3 py-2 text-[14.5px] text-primary-dark" data-testid="download-hint">
                {hint}
              </p>
            )}
            <div className="mt-3">
              <CopyLink s={s} />
            </div>
            {singles.length > 0 && (
              <div className="mt-3">
                <p className="mb-1.5 text-[14px] text-muted-foreground">也能只保存单个文件：</p>
                <div className="grid gap-2 sm:grid-cols-2">
                  {singles.map((f) => (
                    <SaveButton key={f.file} state={pre[f.file]} kind="ghost" testId={`download-${f.file}`} onSaved={() => setHint(SAVED_HINT)}>
                      <Icon name="file" size={18} />
                      {fileLabel(f)}
                    </SaveButton>
                  ))}
                </div>
              </div>
            )}
          </>
        ) : (
          <>
            <DlLink href={hrefOf('zip')} env={env} onClick={onDownload} className={btn('primary')} testId="download-zip">
              <Icon name="dl" size={20} />
              下载报销包 zip
            </DlLink>
            <CardHint className="mt-1.5 text-center">
              {zip.name}
              {zip.size != null ? ` · ${sizeText(zip.size)}` : ''}
            </CardHint>
            {hint && (
              <p role="status" className="mt-2 rounded-lg bg-accent px-3 py-2 text-[14.5px] text-primary-dark" data-testid="download-hint">
                {hint}
              </p>
            )}
            {env.platform !== 'desktop' && (
              <div className="mt-3 grid grid-cols-2 gap-2.5">
                {shareFiles && <ShareButton state={pre.zip} env={env} fallbackHref={hrefOf('zip')} />}
                <CopyLink s={s} />
              </div>
            )}
            <Singles hrefOf={hrefOf} env={env} files={singles} onDownload={onDownload} />
          </>
        )}
        {env.standalone && !saveMode && (links.isPending || links.isError) && (
          <p role="status" className="mt-2 text-[14.5px] text-muted-foreground" data-testid="links-status">
            {links.isPending ? '正在准备下载链接…' : (
              <>
                下载链接没建好：{errorMessage(links.error)}{' '}
                <button type="button" className="font-semibold text-primary" onClick={() => links.refetch()}>
                  重试
                </button>
              </>
            )}
          </p>
        )}
        {env.wechat && hint && (
          <p role="status" className="mt-2 text-[14.5px] text-muted-foreground">
            {hint}
          </p>
        )}
      </Card>
      <PrintCard s={s}>
        {print &&
          (saveMode ? (
            <SaveButton state={pre.pdf} kind="ghost" testId="download-pdf" copy={COPY_PDF} onSaved={() => setHint(SAVED_HINT)}>
              <Icon name="dl" size={18} />
              保存 PDF
            </SaveButton>
          ) : (
            <DlLink href={hrefOf('pdf')} env={env} onClick={onDownload} className={btn('ghost')} testId="download-pdf">
              <Icon name="dl" size={18} />
              下载 PDF
            </DlLink>
          ))}
        {print && saveMode && (
          <div className="col-span-2">
            <CopyLink s={s} file="pdf" label={COPY_PDF} testId="copy-link-pdf" />
          </div>
        )}
      </PrintCard>
      <CardHint className="text-center">
        报销包 ＝ 报销单.xlsx{s.has_docx ? ' ＋ 车补报销单.docx' : ''}{print ? ' ＋ 发票打印版.pdf' : ''} ＋ 发票/ ＋ 其他凭证/{s.has_docx ? ' ＋ 导航截图/' : ''}。
        <br />
        已存进
        <Link to="/settle/history" className="font-semibold text-primary">
          「历史月份」
        </Link>
        ，以后随时能再下载这一份（和现在下的一字不差）。
      </CardHint>
    </>
  )
}

/**
 * 发票打印版（PR-Y，黄总 12/29「后面能直接帮排版成这样吗」）：发票一页四张、截图另起页，排好的 PDF。
 * 在页面里直接预览（pdf.js，主屏独立窗口也能看），也能单独存。没排进来的逐个写明是哪一笔，不悄悄漏掉。
 * 以前的存档没有这个文件，整块不显示。
 */
function PrintCard({ s, children }: { s: SettlementDetail; children: ReactNode }) {
  const [open, setOpen] = useState(false)
  const close = useCallback(() => setOpen(false), [])
  const file = s.files.find((f) => f.file === 'pdf')
  const p = s.totals.print
  const source = useMemo(() => (file ? { name: file.name, doc: true, url: downloadUrl(s.id, 'pdf'), long: true } : null), [file, s.id])
  if (!p) return null
  return (
    <Card className="mb-3" data-testid="print-card">
      <b className="text-[17px]">发票打印版</b>
      {source && open && <FullViewer source={source} onClose={close} />}
      {file ? (
        <>
          <p className="mt-1 text-[14.5px] leading-relaxed text-muted-foreground">
            A4 横向排好，发票一页四张，截图另外排在后面，共 {p.pages} 页{file.size != null ? ` · ${sizeText(file.size)}` : ''}。
          </p>
          <div className="mt-2.5 grid grid-cols-2 items-start gap-2.5">
            <button type="button" className={btn('soft')} onClick={() => setOpen(true)} data-testid="print-preview">
              <Icon name="file" size={18} />
              预览
            </button>
            {children}
          </div>
        </>
      ) : (
        <p role="alert" className="mt-1.5 rounded-lg bg-[#fffbeb] px-3 py-2 text-[14.5px] text-[#92400e]" data-testid="print-failed">
          这次没排出来{p.reason ? `：${p.reason}` : ''}。可以再生成一次试试。原件都在报销包的「发票」「其他凭证」「导航截图」文件夹里，也可以单独打印。
        </p>
      )}
      {!!p.unchecked && <p className="mt-2 text-[14.5px] text-[#92400e]">页数太多，有 {p.unchecked} 页没检查是不是放正了，打印前翻一遍。</p>}
      {!!p.skipped?.length && (
        <div className="mt-2.5 rounded-lg bg-[#fffbeb] px-3 py-2 text-[14.5px] leading-relaxed text-[#92400e]" data-testid="print-skipped">
          这 {p.skipped.length} 个没排进来，请从报销包里单独打印：
          <ul className="mt-1 list-disc pl-5">
            {p.skipped.map((x) => (
              <li key={x.name} className="break-words">
                {x.label}：{x.reason}
                <span className="block break-all text-[13px] opacity-80">{x.name}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  )
}

/**
 * 下载按钮。iOS 加到主屏的独立窗口里下载不稳定（design.md 第 10 节）：在 Safari 里打开，链到免登录链接；
 * 链接还没建好时不能点（没有 href）。
 */
function DlLink({ href, env, onClick, className, testId, children }: { href: string | undefined; env: Env; onClick: () => void; className: string; testId: string; children: ReactNode }) {
  return (
    <a
      href={href}
      onClick={onClick}
      {...(env.standalone ? { target: '_blank', rel: 'noopener' } : {})}
      aria-disabled={href ? undefined : true}
      className={cn(className, !href && 'pointer-events-none opacity-60')}
      data-testid={testId}
    >
      {children}
    </a>
  )
}

function btn(kind: 'primary' | 'ghost' | 'soft', extra?: string) {
  return cn(
    'flex w-full select-none items-center justify-center gap-2 font-semibold',
    kind === 'primary' && 'h-14 rounded-[10px] bg-primary text-lg text-white hover:bg-primary-dark lg:h-11 lg:rounded-lg lg:text-base',
    kind === 'ghost' && 'h-11 rounded-lg border border-border bg-card text-base shadow-xs hover:bg-muted',
    kind === 'soft' && 'h-11 rounded-lg bg-accent text-base text-primary-dark hover:bg-accent/80',
    extra,
  )
}

function Singles({ hrefOf, env, files, primary, onDownload }: { hrefOf: HrefOf; env: Env; files: SettlementDetail['files']; primary?: boolean; onDownload: () => void }) {
  if (!files.length) return null
  return (
    <div className={cn('mt-3', primary && 'mt-2.5')}>
      {!primary && <p className="mb-1.5 text-[14px] text-muted-foreground">也能只下单个文件：</p>}
      <div className="grid gap-2 sm:grid-cols-2">
        {files.map((f) => (
          <DlLink key={f.file} href={hrefOf(f.file)} env={env} onClick={onDownload} className={btn(primary ? 'soft' : 'ghost')} testId={`download-${f.file}`}>
            <Icon name="file" size={18} />
            {primary ? '单独下载' : ''}
            {fileLabel(f)}
          </DlLink>
        ))}
      </div>
    </div>
  )
}

type ShareState = { status: 'loading' } | { status: 'ready'; file: File } | { status: 'none' }

/** 存到「文件」或发出去以后的提示（独立窗口） */
const SAVED_HINT = '好了。存到「文件」的，打开「文件」App 就能看到；zip 在「文件」里点一下就能解压。'
const notReady = (copy: string) => `这个文件没取到。请点「${copy}」，粘贴到 Safari 里打开下载。`

const TYPES: Record<string, string> = {
  zip: 'application/zip',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  pdf: 'application/pdf',
}

/**
 * 页面一打开就把要分享的文件取好（点按之后马上调 navigator.share，iOS 才认）。
 * which：'all' 独立窗口里每个文件都取；'zip' 只取 zip（手机浏览器的「分享文件」）；'none' 不取。
 * 太大（或大小不明）的不取，直接算没取好。
 */
function usePrefetch(s: SettlementDetail, which: 'all' | 'zip' | 'none'): Record<string, ShareState> {
  const files = which === 'all' ? s.files : which === 'zip' ? s.files.filter((f) => f.file === 'zip') : []
  const key = `${s.id}|${files.map((f) => `${f.file}:${f.size}`).join(',')}`
  const initial = (): Record<string, ShareState> =>
    Object.fromEntries(files.map((f) => [f.file, f.size != null && f.size <= SHARE_PREFETCH_MAX ? { status: 'loading' } : { status: 'none' }]))
  const [st, setSt] = useState<{ key: string; files: Record<string, ShareState> }>(() => ({ key, files: initial() }))
  useEffect(() => {
    const ctl = new AbortController()
    for (const f of files) {
      if (f.size == null || f.size > SHARE_PREFETCH_MAX) continue
      const ext = f.file.startsWith('xlsx') ? 'xlsx' : f.file
      fetch(downloadUrl(s.id, f.file), { credentials: 'same-origin', signal: ctl.signal })
        .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status)))))
        .then((b) => {
          if (ctl.signal.aborted) return
          const file = new File([b], f.name, { type: TYPES[ext] ?? (b.type || 'application/octet-stream') })
          setSt((p) => ({ key, files: { ...(p.key === key ? p.files : initial()), [f.file]: { status: 'ready', file } } }))
        })
        .catch(() => {
          if (!ctl.signal.aborted) setSt((p) => ({ key, files: { ...(p.key === key ? p.files : initial()), [f.file]: { status: 'none' } } }))
        })
    }
    return () => ctl.abort()
    // key 已经包含了 s.id 和文件列表
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key])
  return st.key === key ? st.files : initial()
}

/** 分享一个预取好的文件；不带 title（iOS「存储到文件」会把 title 多存成一个 text.txt） */
function shareFile(file: File): Promise<void> {
  if (typeof navigator.canShare === 'function' && !navigator.canShare({ files: [file] })) return Promise.reject(new Error('cannot share'))
  return navigator.share({ files: [file] })
}

/** 独立窗口里的「保存」按钮：点了弹分享面板；没取好就说怎么办，不去开下载链接（那边是空白页） */
function SaveButton({ state, kind, testId, onSaved, copy = '复制下载链接', children }: { state: ShareState | undefined; kind: 'primary' | 'ghost'; testId: string; onSaved: () => void; copy?: string; children: ReactNode }) {
  const [err, setErr] = useState<string | null>(null)
  // 分享面板开着时不让再点：iOS 会拒绝第二次 share（InvalidStateError），别把这个当失败报出来
  const [sharing, setSharing] = useState(false)
  const loading = state?.status === 'loading'
  const onClick = () => {
    setErr(null)
    if (!state || state.status === 'none') return setErr(notReady(copy))
    if (state.status !== 'ready' || sharing) return
    setSharing(true)
    shareFile(state.file)
      .then(onSaved, (e: unknown) => {
        if (e instanceof DOMException && (e.name === 'AbortError' || e.name === 'InvalidStateError')) return // 用户自己取消 / 面板已经开着
        setErr(notReady(copy).replace('这个文件没取到', '没能打开分享'))
      })
      .finally(() => setSharing(false))
  }
  return (
    <div>
      <button type="button" onClick={onClick} disabled={loading || sharing} aria-busy={loading || undefined} className={cn(btn(kind), loading && 'opacity-60')} data-testid={testId}>
        {children}
        {loading ? '（准备中…）' : ''}
      </button>
      {err && (
        <p role="alert" className="mt-1 text-[13.5px] text-destructive">
          {err}
        </p>
      )}
    </div>
  )
}

function ShareButton({ state, env, fallbackHref }: { state: ShareState | undefined; env: Env; fallbackHref: string | undefined }) {
  const [err, setErr] = useState<string | null>(null)
  // 分享不了就下载；独立窗口里用免登录链接在新窗口打开（还没建好就什么都不做，下载按钮那里有提示）
  const fallback = () => {
    if (!fallbackHref) return
    if (env.standalone) window.open(fallbackHref, '_blank', 'noopener')
    else window.location.assign(fallbackHref)
  }
  const onClick = () => {
    setErr(null)
    if (state?.status !== 'ready') return fallback()
    shareFile(state.file).catch((e: unknown) => {
      if (e instanceof DOMException && e.name === 'AbortError') return // 用户自己取消
      setErr('分享没成功，已改成直接下载')
      fallback()
    })
  }
  return (
    <div>
      <Button variant="ghost" size="sm" block onClick={onClick} data-testid="share">
        <Icon name="share" size={18} />
        {state?.status === 'loading' ? '准备分享…' : '分享文件'}
      </Button>
      {err && <p className="mt-1 text-[13px] text-destructive">{err}</p>}
    </div>
  )
}

type CopyState = { status: 'idle' } | { status: 'working' } | { status: 'copied'; url: string } | { status: 'manual'; url: string } | { status: 'error'; message: string }

const COPY_PDF = '复制 PDF 链接'

function CopyLink({ s, primary, file = 'zip', label = '复制下载链接', testId = 'copy-link' }: { s: SettlementDetail; primary?: boolean; file?: string; label?: string; testId?: string }) {
  const [st, setSt] = useState<CopyState>({ status: 'idle' })
  const box = useRef<HTMLTextAreaElement>(null)
  const onClick = async () => {
    setSt({ status: 'working' })
    // 点按的这一刻就调剪贴板（链接还在路上），iOS 才认；拿不到链接时两边都失败
    const link = createLink(s.id, file)
    const linkUrl = link.then((l) => l.url)
    linkUrl.catch(() => {})
    const ok = await copyFromPromise(linkUrl)
    try {
      const l = await link
      setSt(ok ? { status: 'copied', url: l.url } : { status: 'manual', url: l.url })
    } catch (e) {
      setSt({ status: 'error', message: errorMessage(e) })
    }
  }
  useEffect(() => {
    if (st.status === 'manual') box.current?.select()
  }, [st.status])
  return (
    <div className={cn(primary && 'mb-1')}>
      <Button variant={primary ? 'default' : 'ghost'} size={primary ? 'default' : 'sm'} block onClick={onClick} disabled={st.status === 'working'} data-testid={testId}>
        <Icon name="link" size={18} />
        {st.status === 'working' ? '正在生成链接…' : st.status === 'copied' ? '已复制，再复制一次' : label}
      </Button>
      {st.status === 'copied' && (
        <p role="status" className="mt-1.5 text-[13.5px] text-primary-dark" data-testid="copied">
          已复制。24 小时内有效，不用登录；可以粘贴到「文件传输助手」，在电脑上点开下载。
        </p>
      )}
      {st.status === 'manual' && (
        <div className="mt-2">
          <p className="mb-1 text-[13.5px] text-[#92400e]">没能自动复制，请长按下面的链接全选复制（24 小时内有效）：</p>
          <textarea ref={box} readOnly value={st.url} rows={3} data-testid="link-box" className="w-full rounded-lg border border-border bg-muted px-3 py-2 text-[14px]" onFocus={(e) => e.currentTarget.select()} />
        </div>
      )}
      {st.status === 'error' && (
        <p role="alert" className="mt-1.5 text-[13.5px] text-destructive">
          {st.message}
        </p>
      )}
    </div>
  )
}
