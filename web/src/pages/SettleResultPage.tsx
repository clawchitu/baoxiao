/*
 * 结果页（plan.md L3、PR11；design.md 第 10 节）：生成之后、或从历史月份点进来，都到这里拿文件。
 * 三条出路：
 * - 下载：普通链接跳转（服务端 Content-Disposition: attachment），不用 Blob；
 * - 分享文件：浏览器能分享文件才显示。分享用的 zip 在页面打开时就预先取好，点按时直接调 navigator.share
 *   （等网络会错过 iOS 要求的「点按之后马上调用」）；太大没预取、没取好或分享失败，退回下载；
 * - 复制下载链接：24 小时免登录链接；复制不了就显示可长按选中的文本框。
 * 另可单独下载报销单.xlsx、车补单.docx。微信里顶部黄条，并把「复制下载链接」和单独下载放到前面；电脑只给下载。
 * iOS 加到主屏的独立窗口：下载在 Safari 里打开，那边没有登录，所以下载按钮链到先建好的免登录链接（PR #8 Opus 建议 2）。
 */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import { errorMessage, isApiError } from '@/api/client'
import { createLink, downloadUrl, fileLabel, usePublicLinks, useSettlement, type SettlementDetail } from '@/api/settle'
import { Icon } from '@/components/Icons'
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
  const singles = s.files.filter((f) => f.file !== 'zip')
  const [hint, setHint] = useState<string | null>(null)
  const onDownload = () => setHint(afterDownloadHint(env))
  const links = usePublicLinks(
    s.id,
    s.files.map((f) => f.file),
    env.standalone,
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
                <ShareButton s={s} env={env} fallbackHref={hrefOf('zip')} />
                <CopyLink s={s} />
              </div>
            )}
            <Singles hrefOf={hrefOf} env={env} files={singles} onDownload={onDownload} />
          </>
        )}
        {env.standalone && (links.isPending || links.isError) && (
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
      <CardHint className="text-center">
        报销包 ＝ 报销单.xlsx{s.has_docx ? ' ＋ 车补报销单.docx' : ''} ＋ 发票/ ＋ 其他凭证/{s.has_docx ? ' ＋ 导航截图/' : ''}。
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

function ShareButton({ s, env, fallbackHref }: { s: SettlementDetail; env: Env; fallbackHref: string | undefined }) {
  const zip = s.files.find((f) => f.file === 'zip')!
  const supported = !env.wechat && canShareFiles()
  // 太大（或大小不明）就不预取：点「分享」时退回下载
  const prefetch = supported && zip.size != null && zip.size <= SHARE_PREFETCH_MAX
  const [st, setSt] = useState<ShareState>({ status: prefetch ? 'loading' : 'none' })
  const [err, setErr] = useState<string | null>(null)
  const url = downloadUrl(s.id, 'zip')
  // 结果页一打开就把 zip 取好：点「分享」时直接调 navigator.share，不等网络
  useEffect(() => {
    if (!prefetch) return
    const ctl = new AbortController()
    fetch(url, { credentials: 'same-origin', signal: ctl.signal })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(String(r.status)))))
      .then((b) => setSt({ status: 'ready', file: new File([b], zip.name, { type: 'application/zip' }) }))
      .catch(() => {
        if (!ctl.signal.aborted) setSt({ status: 'none' })
      })
    return () => ctl.abort()
  }, [prefetch, url, zip.name])
  if (!supported) return null
  // 分享不了就下载；独立窗口里用免登录链接在 Safari 里打开（还没建好就什么都不做，下载按钮那里有提示）
  const fallback = () => {
    if (!fallbackHref) return
    if (env.standalone) window.open(fallbackHref, '_blank', 'noopener')
    else window.location.assign(fallbackHref)
  }
  const onClick = () => {
    setErr(null)
    if (st.status !== 'ready') return fallback()
    navigator.share({ files: [st.file], title: st.file.name }).catch((e: unknown) => {
      if (e instanceof DOMException && e.name === 'AbortError') return // 用户自己取消
      setErr('分享没成功，已改成直接下载')
      fallback()
    })
  }
  return (
    <div>
      <Button variant="ghost" size="sm" block onClick={onClick} data-testid="share">
        <Icon name="share" size={18} />
        {st.status === 'loading' ? '准备分享…' : '分享文件'}
      </Button>
      {err && <p className="mt-1 text-[13px] text-destructive">{err}</p>}
    </div>
  )
}

type CopyState = { status: 'idle' } | { status: 'working' } | { status: 'copied'; url: string } | { status: 'manual'; url: string } | { status: 'error'; message: string }

function CopyLink({ s, primary }: { s: SettlementDetail; primary?: boolean }) {
  const [st, setSt] = useState<CopyState>({ status: 'idle' })
  const box = useRef<HTMLTextAreaElement>(null)
  const onClick = async () => {
    setSt({ status: 'working' })
    // 点按的这一刻就调剪贴板（链接还在路上），iOS 才认；拿不到链接时两边都失败
    const link = createLink(s.id, 'zip')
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
      <Button variant={primary ? 'default' : 'ghost'} size={primary ? 'default' : 'sm'} block onClick={onClick} disabled={st.status === 'working'} data-testid="copy-link">
        <Icon name="link" size={18} />
        {st.status === 'working' ? '正在生成链接…' : st.status === 'copied' ? '已复制，再复制一次' : '复制下载链接'}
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
