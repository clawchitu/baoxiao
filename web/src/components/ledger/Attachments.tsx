/*
 * 附件（plan.md PR8、L6-11、O5、O7；design.md 第 7 节、第 8 节第 14 条）：
 * - 手机：「拍照」（调后置相机）、「从相册选」（多选）、「选文件（PDF/OFD）」；
 *   电脑：在这一笔的编辑框里拖拽或点选（不做全局拖拽区）。
 * - 默认类型只看文件类型（黄总 12/1 定的，lib/defaultKind.ts）：PDF、OFD 算发票，图片一律先算其他凭证；
 *   每张缩略图下面一个大按钮「这是发票」/「改回其他凭证」。
 * - 先在浏览器里压缩（lib/shrink.ts），再逐个上传、带进度；附件 id 客户端生成，重试不会多一张。
 *   新记一笔时先存记账再传附件；传失败的显示「N 张没传上，点重试」。
 * - 已传的显示缩略图（点进一笔才加载，服务端不做缩略图），PDF 点开在新页里看，OFD 点开是下载。
 * - 按附件汇总金额的记账（PR-N，黄总 12/1）：每张附件一行——缩略图、发票 / 凭证切换、类别下拉、金额框。
 *   发票没金额整行标红「请填金额」（这一笔算待补）；凭证金额可不填（不填不计入）。已传的改了马上 PATCH，服务端重算这笔的金额。
 */
import { useEffect, useRef, useState, type DragEvent, type InputHTMLAttributes, type ReactNode, type Ref } from 'react'
import {
  AMOUNT_FIELDS,
  fileUrl,
  useDeleteAttachment,
  usePatchAttachment,
  type AmountField,
  type Attachment,
  type AttachmentKind,
  type AttachmentPatch,
} from '@/api/ledger'
import { Icon, type IconName } from '@/components/Icons'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { defaultKind, isInvoiceDoc, isOfd } from '@/lib/defaultKind'
import { FullViewer, type ViewerSource } from './FullViewer'
import { OfficePencil } from '@/components/ledger/OfficeLabel'
import { useAmountLabels } from '@/lib/officeLabel'
import { parseAmount } from '@/lib/money'
import { FALLBACK_CATEGORY, amountValue, editable, removable, rowPatch, type PendingFile, type RowSync, type UploadQueue } from '@/lib/uploadQueue'
import { cn } from '@/lib/utils'

const KIND_LABEL: Record<AttachmentKind | 'nav', string> = { invoice: '发票', other: '凭证', nav: '导航截图' }
const DOC_ACCEPT = 'application/pdf,.pdf,application/ofd,.ofd'

export function AttachmentPanel({
  queue,
  attachments,
  entryId,
  onAdded,
  inlineRetry = true,
  disabled = false,
  frozen = false,
  onInvoiceDocs,
  onRemoved,
  priced = false,
  deleteNote,
  notes,
  rows,
}: {
  /** 整个面板只能看（「自动计算」正在切换，PR #20 Codex 第 2 轮）：连发票 / 凭证切换、删附件也不能点 */
  frozen?: boolean
  /** 删除确认框里多加的一句（「自动计算」关着：手填的金额不会跟着变） */
  deleteNote?: string
  /** 已传的那几行登记在这里：页面保存前查有没有填错的金额、等还没存完的改动（PR-N 自审建议 1、2） */
  rows?: RowSync
  /** 按附件汇总金额的记账：每张附件一行，带类别和金额 */
  priced?: boolean
  /** 这张附件（按附件 id）的识别提示 */
  notes?: (attId: string) => ReactNode
  /** 删掉了一张附件（待传的或已传的）：页面把它的识别结果去掉（PR-M Opus 建议 2） */
  onRemoved?: (attId: string) => void
  queue: UploadQueue
  /** 选了 PDF / OFD 电子发票：页面拿去识别、填表（照片不识别） */
  onInvoiceDocs?: (docs: PendingFile[]) => void
  /** 已经传上去的（编辑一笔时） */
  attachments: Attachment[]
  /** 记账已经存过（编辑时）：选了文件马上传；新记一笔时为 undefined，等保存后再传 */
  entryId?: string
  onAdded?: () => void
  /** 页面自己放了「重试上传」按钮（要先存改动）时为 false，这里只报数不放重试 */
  inlineRetry?: boolean
  /** 正在保存或上传：不能再选文件、不能点重试（选了会和保存那一轮并发上传，PR #7 必须修 1） */
  disabled?: boolean
}) {
  const inputs = {
    camera: useRef<HTMLInputElement>(null),
    album: useRef<HTMLInputElement>(null),
    pdf: useRef<HTMLInputElement>(null),
    desk: useRef<HTMLInputElement>(null),
  }
  const [dragging, setDragging] = useState(false)
  const [toDelete, setToDelete] = useState<Attachment | null>(null)
  const setKind = usePatchAttachment()
  const del = useDeleteAttachment()

  const addFiles = (files: FileList | null) => {
    if (disabled || !files || !files.length) return
    const docs = queue.add(files, defaultKind).filter((x) => isInvoiceDoc(x.file))
    if (docs.length) onInvoiceDocs?.(docs)
    onAdded?.()
  }
  // 编辑已存在的一笔：选了就传
  useEffect(() => {
    if (entryId && queue.items.some((x) => x.status === 'waiting')) void queue.run(entryId)
  }, [entryId, queue])

  const failed = queue.items.filter((x) => x.status === 'failed')
  const retryable = failed.filter((x) => !x.fatal)

  // 服务端的附件（含登记了还没传完的 uploading 行）一张一行；本机队列里这张（同一个附件 id）只提供缩略图、进度和「没传上」。
  // 还没登记到服务端（或刚登记、页面还没刷新到）的才单独显示成本机的一行
  const byAtt = new Map(queue.items.map((p) => [p.attId, p]))
  const onServer = new Set(attachments.map((a) => a.id))
  const local = queue.items.filter((p) => !onServer.has(p.attId))
  const removeQueued = (p: PendingFile) =>
    void queue.discard(p.key).then((ok) => {
      if (ok) onRemoved?.(p.attId)
    })
  const thumbOf = (a: Attachment): Omit<ThumbProps, 'busy' | 'onToggle'> => {
    const p = byAtt.get(a.id)
    if (p)
      return {
        onOpen: setViewing,
        name: p.file.name,
        pdf: isInvoiceDoc(p.file),
        ofd: isOfd(p.file),
        src: p.preview,
        kind: a.kind,
        pending: p,
        locked: frozen,
        onRemove: removable(p) ? () => removeQueued(p) : undefined,
      }
    if (a.status === 'uploading')
      // 别的标签页正在传、或上次关掉页面没传完的：没有文件，只能删掉（或在那边传完）
      return { onOpen: setViewing, name: a.orig_name, pdf: isInvoiceDoc(a), ofd: isOfd(a), kind: a.kind, unfinished: true, locked: frozen, onRemove: () => setToDelete(a) }
    return {
      onOpen: setViewing,
      name: a.orig_name,
      pdf: isInvoiceDoc(a),
      ofd: isOfd(a),
      src: isInvoiceDoc(a) ? undefined : fileUrl(a.id),
      href: fileUrl(a.id),
      kind: a.kind,
      locked: frozen,
      onRemove: () => setToDelete(a),
    }
  }

  const onDrop = (ev: DragEvent) => {
    ev.preventDefault()
    setDragging(false)
    addFiles(ev.dataTransfer.files)
  }

  // 预览放在面板这一层：刚选的那张传完后缩略图会换掉，预览不跟着消失（PR #15 Opus 建议 2）
  const [viewing, setViewing] = useState<ViewerSource | null>(null)
  return (
    <div>
      {viewing && <FullViewer source={viewing} onClose={() => setViewing(null)} />}
      <HiddenPicker disabled={disabled} ref={inputs.camera} accept="image/*" capture="environment" testid="pick-camera" onFiles={addFiles} />
      <HiddenPicker disabled={disabled} ref={inputs.album} accept="image/*" multiple testid="pick-album" onFiles={addFiles} />
      <HiddenPicker disabled={disabled} ref={inputs.pdf} accept={DOC_ACCEPT} multiple testid="pick-pdf" onFiles={addFiles} />
      <HiddenPicker disabled={disabled} ref={inputs.desk} accept={`image/*,${DOC_ACCEPT}`} multiple testid="pick-desk" onFiles={addFiles} />

      {/* 手机 */}
      <div className="grid grid-cols-2 gap-2.5 lg:hidden">
        <PickButton disabled={disabled} icon="cam" title="拍照" sub="拍的是发票，拍完点「这是发票」" soft className="col-span-2" onClick={() => inputs.camera.current?.click()} />
        <PickButton disabled={disabled} icon="image" title="从相册选" sub="可多选，先算其他凭证" onClick={() => inputs.album.current?.click()} />
        <PickButton disabled={disabled} icon="file" title="选文件" sub="PDF、OFD 电子发票" onClick={() => inputs.pdf.current?.click()} />
      </div>
      <p className="mt-2 text-[13px] leading-snug text-muted-foreground lg:hidden">只有发票算单据张数。图片先算其他凭证，是发票的点它下面的「这是发票」。</p>

      {/* 电脑：只在这一笔的编辑框里拖拽 */}
      <div className="hidden lg:block">
        <button
          type="button"
          data-testid="drop-zone"
          disabled={disabled}
          onClick={() => inputs.desk.current?.click()}
          onDragOver={(ev) => {
            ev.preventDefault()
            setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={onDrop}
          className={cn(
            'w-full rounded-2xl border-2 border-dashed border-[#9fd3c4] bg-[#f2faf7] p-5 text-center text-primary-dark',
            dragging && 'border-primary bg-accent',
          )}
        >
          <Icon name="dl" size={30} className="mx-auto" />
          <b className="mb-0.5 mt-1.5 block text-base">把发票或凭证拖到这里</b>
          <span className="block text-[13.5px]">或点击选择文件（图片、PDF、OFD）</span>
          <span className="text-[13px] text-muted-foreground">PDF、OFD 算发票；图片先算其他凭证，是发票的点「这是发票」</span>
        </button>
      </div>

      {priced && (attachments.length > 0 || queue.items.length > 0) && (
        <div className="mt-3 space-y-2.5" data-testid="att-rows">
          {attachments.map((a) => (
            <SavedRow key={a.id} att={a} notes={notes?.(a.id)} disabled={disabled || frozen} rows={rows} thumb={thumbOf(a)} />
          ))}
          {local.map((p) => (
            <AmountRow
              key={p.key}
              kind={p.kind}
              category={p.category}
              amount={p.amount}
              parsing={p.status === 'parsing'}
              disabled={disabled || frozen || !editable(p)}
              notes={notes?.(p.attId)}
              onCategory={(category) => queue.setFields(p.key, { category })}
              onAmount={(amount) => queue.setFields(p.key, { amount, amountSource: 'manual' })}
            >
              <Thumb
                onOpen={setViewing}
                name={p.file.name}
                pdf={isInvoiceDoc(p.file)}
                ofd={isOfd(p.file)}
                src={p.preview}
                kind={p.kind}
                pending={p}
                onToggle={editable(p) ? () => queue.setKind(p.key, p.kind === 'invoice' ? 'other' : 'invoice') : undefined}
                locked={frozen}
                onRemove={removable(p) ? () => removeQueued(p) : undefined}
              />
            </AmountRow>
          ))}
        </div>
      )}
      {!priced && (attachments.length > 0 || queue.items.length > 0) && (
        <div className="mt-3 flex flex-wrap gap-2.5" data-testid="thumbs">
          {attachments.map((a) => (
            <Thumb
              key={a.id}
              {...thumbOf(a)}
              busy={setKind.isPending && setKind.variables?.id === a.id}
              onToggle={() => setKind.mutate({ id: a.id, kind: a.kind === 'invoice' ? 'other' : 'invoice' })}
            />
          ))}
          {local.map((p) => (
            <Thumb
              onOpen={setViewing}
              key={p.key}
              name={p.file.name}
              pdf={isInvoiceDoc(p.file)}
              ofd={isOfd(p.file)}
              src={p.preview}
              kind={p.kind}
              pending={p}
              onToggle={editable(p) ? () => queue.setKind(p.key, p.kind === 'invoice' ? 'other' : 'invoice') : undefined}
              locked={frozen}
              onRemove={removable(p) ? () => removeQueued(p) : undefined}
            />
          ))}
        </div>
      )}

      {failed.length > 0 && (
        <div role="alert" className="mt-3 rounded-xl bg-[#fef3c7] px-3 py-2.5 text-[14px] leading-relaxed text-[#78350f]" data-testid="upload-failed">
          {failed.length} 张没传上
          {retryable.length > 0 && entryId && inlineRetry && !disabled && (
            <>
              ，
              <button
                type="button"
                className="font-bold underline"
                onClick={() => {
                  queue.requeueFailed()
                  void queue.run(entryId)
                }}
              >
                点重试
              </button>
            </>
          )}
          {failed.some((x) => x.fatal) && <span className="block">有的传不了（格式不对、太大，或这一笔里已经有这张发票），请删掉。</span>}
        </div>
      )}

      <Dialog open={!!toDelete} onOpenChange={(o) => !o && setToDelete(null)}>
        <DialogContent>
          <DialogTitle>删除这张{toDelete ? KIND_LABEL[toDelete.kind] : ''}？</DialogTitle>
          <DialogDescription data-testid="delete-att-text">删了不能恢复。{deleteNote}</DialogDescription>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost" size="sm">
                取消
              </Button>
            </DialogClose>
            <Button
              variant="destructive"
              size="sm"
              disabled={del.isPending}
              onClick={() =>
                toDelete &&
                del.mutate(toDelete.id, {
                  onSuccess: () => {
                    onRemoved?.(toDelete.id)
                    setToDelete(null)
                  },
                })
              }
            >
              删除
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

/**
 * 车补的导航截图（kind nav，不计单据张数）：一个「加截图」按钮（手机上从相册选，电脑上选文件），缩略图，删除。
 * 新记车补时等保存后再传；编辑时选了就传。
 */
export function NavPanel({
  queue,
  attachments,
  carTripId,
  inlineRetry = true,
  disabled = false,
}: {
  queue: UploadQueue
  attachments: Attachment[]
  carTripId?: string
  /** 页面自己放了「重试上传」按钮（要先存改动）时为 false，这里只报数不放重试 */
  inlineRetry?: boolean
  /** 正在保存或上传：不能再加截图、不能点重试 */
  disabled?: boolean
}) {
  const input = useRef<HTMLInputElement>(null)
  const [toDelete, setToDelete] = useState<Attachment | null>(null)
  const del = useDeleteAttachment()
  useEffect(() => {
    if (carTripId && queue.items.some((x) => x.status === 'waiting')) void queue.run(carTripId)
  }, [carTripId, queue])
  const failed = queue.items.filter((x) => x.status === 'failed')
  const retryable = failed.filter((x) => !x.fatal)
  // 预览放在面板这一层：刚选的那张传完后缩略图会换掉，预览不跟着消失（PR #15 Opus 建议 2）
  const [viewing, setViewing] = useState<ViewerSource | null>(null)
  return (
    <div>
      {viewing && <FullViewer source={viewing} onClose={() => setViewing(null)} />}
      <HiddenPicker ref={input} disabled={disabled} accept="image/*" multiple testid="pick-nav" onFiles={(f) => !disabled && f && f.length && queue.add(f, 'invoice')} />
      <div className="flex flex-wrap items-start gap-2.5" data-testid="nav-thumbs">
        <Button variant="ghost" className="h-[78px] w-[150px] flex-col gap-0.5 text-[15px]" disabled={disabled} onClick={() => input.current?.click()} data-testid="add-nav">
          <Icon name="cam" />
          加截图
        </Button>
        {attachments.map((a) => (
          <Thumb onOpen={setViewing} key={a.id} name={a.orig_name} pdf={false} src={fileUrl(a.id)} href={fileUrl(a.id)} kind="nav" onRemove={() => setToDelete(a)} />
        ))}
        {queue.items.map((p) => (
          <Thumb
              onOpen={setViewing}
            key={p.key}
            name={p.file.name}
            pdf={false}
            src={p.preview}
            kind="nav"
            pending={p}
            onRemove={p.status === 'uploading' ? undefined : () => void queue.discard(p.key)}
          />
        ))}
      </div>
      {failed.length > 0 && (
        <div role="alert" className="mt-3 rounded-xl bg-[#fef3c7] px-3 py-2.5 text-[14px] leading-relaxed text-[#78350f]">
          {failed.length} 张没传上
          {retryable.length > 0 && carTripId && inlineRetry && !disabled && (
            <>
              ，
              <button
                type="button"
                className="font-bold underline"
                onClick={() => {
                  queue.requeueFailed()
                  void queue.run(carTripId)
                }}
              >
                点重试
              </button>
            </>
          )}
          {failed.some((x) => x.fatal) && <span className="block">格式不对或太大的传不了，请删掉换一张。</span>}
        </div>
      )}
      <Dialog open={!!toDelete} onOpenChange={(o) => !o && setToDelete(null)}>
        <DialogContent>
          <DialogTitle>删除这张导航截图？</DialogTitle>
          <DialogDescription>删了不能恢复。</DialogDescription>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost" size="sm">
                取消
              </Button>
            </DialogClose>
            <Button
              variant="destructive"
              size="sm"
              disabled={del.isPending}
              onClick={() => toDelete && del.mutate(toDelete.id, { onSuccess: () => setToDelete(null) })}
            >
              删除
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

/**
 * 已传的那张：类别、发票 / 凭证改了马上存；金额框离开（或回车）时存。
 * - 同一行的 PATCH 排队发（先改类别、再存金额不会到服务端时倒过来），每条只带变了的字段（PR-N Opus 建议 2）；
 *   每条都等刷新回来才算完（这一行锁到新数据到了）。
 * - 服务端的值变了（重算后、别处改的）才跟着换框里的：只改了类别就只换类别；金额框正在输入、或有没存的改动时不动它
 *   （PR-N Opus 必须修 1：之前一刷新就把刚输入的金额清掉）。
 * - 登记到 rows：页面保存前查金额填得对不对、等排队的 PATCH 发完再把没存上的补存一次（存不上就停在页面上）；
 *   离开前看有没有没存的改动。
 */
function SavedRow({
  att,
  notes,
  disabled,
  rows,
  thumb,
}: {
  att: Attachment
  notes?: ReactNode
  disabled: boolean
  rows?: RowSync
  /** 缩略图（发票 / 凭证切换由这一行自己存，和类别、金额走同一条队列，保存时一起等） */
  thumb: Omit<ThumbProps, 'busy' | 'onToggle'>
}) {
  const patch = usePatchAttachment()
  const [amount, setAmount] = useState(att.amount ?? '')
  const [category, setCategory] = useState<AmountField>(att.category ?? FALLBACK_CATEGORY)
  const [focused, setFocused] = useState(false)
  // 排队中 / 在路上的 PATCH 条数：render 用 state，保存和离开时（事件里）读 ref
  const [sendingN, setSendingN] = useState(0)
  const inflight = useRef(0)
  // 点过「这是发票」/「改回其他凭证」想要的类型（没点过 = 跟服务端）：PATCH 没存上时补存、关「自动计算」前等它（PR #20 Codex 第 2 轮）
  const [wantKind, setWantKind] = useState<'invoice' | 'other' | null>(null)
  const [shown, setShown] = useState({ amount: att.amount, category: att.category, kind: att.kind })
  if (shown.amount !== att.amount || shown.category !== att.category || shown.kind !== att.kind) {
    setShown({ amount: att.amount, category: att.category, kind: att.kind })
    // 类型：和类别一样，别处改了、这边没有排队的 PATCH 时跟服务端
    if (shown.kind !== att.kind && sendingN === 0) setWantKind(null)
    // 类别：还有排队的 PATCH 时以本地（最新选的）为准，等它们都发完再跟服务端
    if (shown.category !== att.category && sendingN === 0) setCategory(att.category ?? FALLBACK_CATEGORY)
    // 金额：只在框没在输入、也没有没存的改动（框里的就是上次服务端的、或已经和这次的一样）时跟着换
    const untouched = amount === (shown.amount ?? '') || amountValue(amount) === (att.amount ?? '')
    if (shown.amount !== att.amount && !focused && untouched) setAmount(att.amount ?? '')
  }
  const kind = wantKind ?? (att.kind === 'nav' ? 'other' : att.kind)

  // 最新的框里内容和服务端那份（保存、离开时从页面调，读这里）
  const latest = useRef({ amount, category, att, wantKind })
  useEffect(() => {
    latest.current = { amount, category, att, wantKind }
  })
  const chain = useRef<Promise<unknown>>(Promise.resolve())
  // 没存上的那些字段（后面又存上了同一个字段的去掉）：flush 时一起补，补不上往上报，不吞掉（PR #20 Codex 第 2 轮必须修 3）
  const unsaved = useRef<AttachmentPatch>({})
  const send = (body: AttachmentPatch): Promise<unknown> => {
    inflight.current += 1
    setSendingN((n) => n + 1)
    const p = chain.current.then(
      () => patch.mutateAsync({ id: att.id, ...body }),
      () => patch.mutateAsync({ id: att.id, ...body }),
    )
    chain.current = p
    const done = () => {
      inflight.current -= 1
      setSendingN((n) => n - 1)
    }
    p.then(
      () => {
        const rest = { ...unsaved.current }
        for (const k of Object.keys(body) as (keyof AttachmentPatch)[]) delete rest[k]
        unsaved.current = rest
        done()
      },
      () => {
        unsaved.current = { ...unsaved.current, ...body }
        done()
      },
    )
    return p
  }
  const sendRef = useRef(send)
  useEffect(() => {
    sendRef.current = send
  })
  useEffect(() => {
    if (!rows) return
    rows.set(att.id, {
      invalid: () => !parseAmount(latest.current.amount).ok,
      dirty: () => {
        const { amount: a, category: c, att: server, wantKind: k } = latest.current
        return inflight.current > 0 || Object.keys(unsaved.current).length > 0 || !parseAmount(a).ok || rowPatch(a, c, server, k) !== null
      },
      // 等在路上的 PATCH 都回来；其中没存上的（类型、类别、金额）和框里还没存的一起再存一次，存不上抛错
      flush: async () => {
        while (inflight.current > 0) await chain.current.catch(() => undefined)
        const { amount: a, category: c, att: server, wantKind: k } = latest.current
        if (!parseAmount(a).ok) throw new Error('金额填得不对')
        // 没存上的那几个字段按现在想要的值补（不拿当时那次的旧值），服务端那份可能还没刷新到，所以不看它是不是已经一样
        const body: AttachmentPatch = { ...rowPatch(a, c, server, k) }
        const miss = unsaved.current
        if (miss.kind && !body.kind) body.kind = k ?? miss.kind
        if (miss.category && !body.category) body.category = c
        if (miss.amount !== undefined && body.amount === undefined) {
          body.amount = amountValue(a)
          if (body.amount) body.amount_source = 'manual'
        }
        if (Object.keys(body).length) await sendRef.current(body)
      },
    })
    return () => {
      rows.delete(att.id)
    }
  }, [rows, att.id])

  const toggle = () => {
    const next = kind === 'invoice' ? 'other' : 'invoice'
    setWantKind(next)
    void send({ kind: next }).catch(() => undefined)
  }
  const commit = () => {
    setFocused(false)
    const body = rowPatch(amount, category, att)
    if (body?.amount !== undefined) void send(body).catch(() => undefined)
  }
  return (
    <AmountRow
      kind={kind}
      category={category}
      amount={amount}
      saved={att.amount ?? ''}
      disabled={disabled || sendingN > 0}
      error={patch.isError ? '没存上，请重试' : undefined}
      notes={notes}
      onCategory={(c) => {
        setCategory(c)
        void send({ category: c }).catch(() => undefined)
      }}
      onAmount={setAmount}
      onFocus={() => setFocused(true)}
      onCommit={commit}
    >
      <Thumb {...thumb} kind={att.kind === 'nav' ? 'nav' : kind} busy={sendingN > 0} onToggle={toggle} />
    </AmountRow>
  )
}

/**
 * 一张附件一行：缩略图（含发票 / 凭证切换）、类别下拉、金额框。发票没金额整行红框「请填金额」。
 * saved：已传的那张服务端存下的金额（框里改了还没存时，标红按服务端的算，免得以为已经补上了）。
 */
function AmountRow({
  kind,
  category,
  amount,
  saved,
  parsing,
  disabled,
  error,
  notes,
  onCategory,
  onAmount,
  onFocus,
  onCommit,
  children,
}: {
  kind: AttachmentKind
  category: AmountField
  amount: string
  saved?: string
  parsing?: boolean
  disabled?: boolean
  error?: string
  notes?: ReactNode
  onCategory: (c: AmountField) => void
  onAmount: (v: string) => void
  onFocus?: () => void
  onCommit?: () => void
  children: ReactNode
}) {
  const parsed = parseAmount(amount)
  // 「办公费」按这一笔的结算月显示改过的名字（PR-Q）
  const labels = useAmountLabels()
  const missing = kind === 'invoice' && !parsing && !amountValue(saved ?? amount)
  return (
    <div
      data-testid="att-row"
      data-missing={missing || undefined}
      className={cn('flex gap-3 rounded-xl border border-border bg-card p-2.5', missing && 'border-2 border-[#dc2626] bg-[#fef2f2]')}
    >
      {children}
      <div className="min-w-0 flex-1 space-y-2">
        <div className="flex items-center">
          <select
            aria-label="类别"
            value={category}
            disabled={disabled || parsing}
            onChange={(ev) => onCategory(ev.target.value as AmountField)}
            className="h-11 w-full min-w-0 rounded-lg border border-input bg-card px-2.5 text-[15px] outline-none focus-visible:border-primary"
          >
            {AMOUNT_FIELDS.map((f) => (
              <option key={f} value={f}>
                {labels[f]}
              </option>
            ))}
          </select>
          {/* 选的是「办公费」那一类：旁边也能改名（PR-Q Codex 建议 2）；没有按月的 Provider（车补导航截图）不显示 */}
          {category === 'amt_office' && <OfficePencil disabled={disabled || parsing || undefined} />}
        </div>
        <input
          aria-label="金额"
          inputMode="decimal"
          autoComplete="off"
          value={amount}
          disabled={disabled || parsing}
          placeholder={parsing ? '正在识别…' : kind === 'invoice' ? '请填金额' : '不填不计入'}
          aria-invalid={!parsed.ok}
          onChange={(ev) => onAmount(ev.target.value)}
          onFocus={onFocus}
          onBlur={onCommit}
          onKeyDown={(ev) => {
            // 在表单里：回车别提交整笔，只存这一张
            if (ev.key === 'Enter') {
              ev.preventDefault()
              ;(ev.target as HTMLInputElement).blur()
            }
          }}
          className="h-11 w-full rounded-lg border border-input bg-card px-2.5 text-lg font-bold tabular-nums outline-none placeholder:text-[15px] placeholder:font-medium focus-visible:border-primary"
        />
        {!parsed.ok && <p className="text-[13px] font-semibold text-destructive">金额{parsed.error}</p>}
        {error && <p className="text-[13px] font-semibold text-destructive">{error}</p>}
        {missing && (
          <p className="text-[13.5px] font-bold text-[#b91c1c]" data-testid="att-no-amount">
            这张发票没有金额，请填上（不填这一笔算待补）
          </p>
        )}
        {notes}
      </div>
    </div>
  )
}

function PickButton({
  icon,
  title,
  sub,
  soft,
  disabled,
  className,
  onClick,
}: {
  icon: IconName
  title: string
  sub: string
  soft?: boolean
  disabled?: boolean
  className?: string
  onClick: () => void
}) {
  return (
    <Button variant={soft ? 'soft' : 'ghost'} className={cn('h-16 flex-col gap-0.5 px-2 text-[15px]', className)} disabled={disabled} onClick={onClick}>
      <span className="flex items-center gap-1.5">
        <Icon name={icon} size={20} />
        {title}
      </span>
      <small className="text-xs font-medium text-muted-foreground">{sub}</small>
    </Button>
  )
}

type ThumbProps = {
  /** 只能看：类型切换、删除都不能点 */
  locked?: boolean
  name: string
  pdf: boolean
  ofd?: boolean
  src?: string
  href?: string
  kind: AttachmentKind | 'nav'
  pending?: PendingFile
  /** 服务端登记了、文件还没传上，这台设备上也没有这张（别的标签页在传、或上次没传完） */
  unfinished?: boolean
  busy?: boolean
  onToggle?: () => void
  onRemove?: () => void
  onOpen?: (s: ViewerSource) => void
}

function Thumb({
  name,
  pdf,
  ofd = false,
  src,
  href,
  kind,
  pending,
  unfinished,
  busy,
  locked = false,
  onToggle,
  onRemove,
  onOpen,
}: ThumbProps) {
  const ext = ofd ? 'OFD' : 'PDF'
  // 点缩略图全屏预览：已存好的用带登录的地址，刚选还没存的用本机文件（黄总 12/1）
  const source: ViewerSource | null = href ? { url: href, name, doc: pdf, ofd } : pending ? { file: pending.file, name, doc: pdf, ofd, unsaved: true } : null
  const img = (
    <div className="relative size-[96px] overflow-hidden rounded-xl border border-border bg-gradient-to-br from-[#f5f5f4] to-[#e7e5e4]">
      {src && !pdf ? (
        <img src={src} alt={name || '附件'} loading="lazy" className="size-full object-cover" />
      ) : (
        <span className="flex size-full flex-col items-center justify-center px-1 text-xs font-bold text-[#4b5563]">
          <Icon name="file" size={24} />
          {ext}
          <span className="mt-0.5 line-clamp-2 break-all text-center text-[10.5px] font-medium leading-tight">{name}</span>
        </span>
      )}
      {kind !== 'nav' && (
        <span
          className={cn(
            'absolute left-1 top-1 rounded-md px-1.5 py-0.5 text-[11.5px] font-bold',
            kind === 'invoice' ? 'bg-primary text-primary-foreground' : 'bg-white/90 text-[#4b5563]',
          )}
        >
          {kind === 'invoice' ? '发票' : '其他凭证'}
        </span>
      )}
      {pending && pending.status !== 'failed' && (
        <span className="absolute inset-x-1.5 bottom-1.5 h-1.5 overflow-hidden rounded bg-white/80">
          <span className="block h-full bg-primary transition-[width]" style={{ width: `${Math.round(pending.progress * 100)}%` }} />
        </span>
      )}
      {pending?.status === 'failed' && <span className="absolute inset-0 flex items-center justify-center bg-white/70 text-xs font-bold text-destructive">没传上</span>}
      {unfinished && (
        <span className="absolute inset-0 flex items-center justify-center bg-white/70 text-xs font-bold text-[#b45309]" data-testid="thumb-unfinished">
          没传完
        </span>
      )}
    </div>
  )
  return (
    <div className="relative w-[96px]" data-testid={pending ? 'thumb-pending' : 'thumb'} title={pending?.error}>
      {source && onOpen ? (
        <button type="button" className="block" aria-label={`查看 ${name || '附件'}`} onClick={() => onOpen(source)} data-testid="thumb-open">
          {img}
        </button>
      ) : (
        img
      )}
      {onRemove && (
        <button
          type="button"
          aria-label={`删除 ${name || '附件'}`}
          disabled={locked}
          onClick={onRemove}
          className="absolute -right-2 -top-2 flex size-7 items-center justify-center rounded-full border border-border bg-card text-muted-foreground shadow-xs disabled:opacity-50"
        >
          <Icon name="x" size={14} />
        </button>
      )}
      {kind === 'nav' ? (
        <span data-kind={kind} className="mt-1.5 block w-full rounded-lg bg-[#fef3c7] py-1 text-center text-[12.5px] font-bold text-[#b45309]">
          导航
        </span>
      ) : (
        <button
          type="button"
          disabled={!onToggle || busy || locked}
          onClick={onToggle}
          aria-label={`${KIND_LABEL[kind]}，点一下改成${KIND_LABEL[kind === 'invoice' ? 'other' : 'invoice']}`}
          data-kind={kind}
          className={cn(
            'mt-1.5 block min-h-10 w-full rounded-lg border px-1 py-1.5 text-center text-[13px] font-bold disabled:opacity-60',
            kind === 'other' ? 'border-primary bg-accent text-primary-dark' : 'border-border bg-card text-[#4b5563]',
          )}
        >
          {kind === 'other' ? '这是发票' : '改回其他凭证'}
        </button>
      )}
      {pending?.error && <p className="mt-1 text-[11px] leading-tight text-destructive">{pending.error}</p>}
    </div>
  )
}

function HiddenPicker({
  ref,
  testid,
  onFiles,
  ...props
}: { ref: Ref<HTMLInputElement>; testid: string; onFiles: (f: FileList | null) => void } & InputHTMLAttributes<HTMLInputElement>) {
  return (
    <input
      ref={ref}
      type="file"
      className="hidden"
      data-testid={testid}
      onChange={(ev) => {
        onFiles(ev.target.files)
        ev.target.value = ''
      }}
      {...props}
    />
  )
}

