/*
 * 附件上传队列：待传的文件、逐个压缩上传、失败重试（plan.md L6-11）。附件 id 客户端生成，重试复用，不会多一张。
 */
import { useCallback, useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { errorMessage, isApiError } from '@/api/client'
import {
  deleteAttachment,
  invalidateLedger,
  newId,
  setAttachmentKind,
  uploadAttachment,
  type Attachment,
  type AttachmentKind,
  type AttachmentOwner,
} from '@/api/ledger'
import { shrinkImage } from '@/lib/shrink'

export const MAX_UPLOAD_BYTES = 15 * 1024 * 1024

export interface PendingFile {
  key: string
  /** 附件 id：重试时复用 */
  attId: string
  file: File
  /** 压缩后的文件（压一次就留着，重试不再压） */
  prepared?: File
  kind: AttachmentKind
  status: 'waiting' | 'uploading' | 'failed'
  progress: number
  error?: string
  /** 换成别的格式也传不了（类型不对、太大），重试没用 */
  fatal?: boolean
  preview?: string
}

/** 服务端返回的附件类型和用户最后选的不一样（上次其实存上了、之后又切过类型）时，改成用户选的 */
export async function ensureKind(
  att: Pick<Attachment, 'id' | 'kind'>,
  wanted: AttachmentKind,
  patchKind: (id: string, kind: AttachmentKind) => Promise<unknown> = setAttachmentKind,
): Promise<void> {
  if (att.kind !== wanted) await patchKind(att.id, wanted)
}

/**
 * 同一时间只跑一轮上传。另一轮正在跑时，后来的调用先等它跑完，再把这期间新排进来的也传掉，
 * 最后返回真实的失败张数（不能在别人还在传的时候就回「0 张失败」，调用方会据此提示「已保存」并离开）。
 */
export function serialRunner<A>(drain: (arg: A) => Promise<void>, hasWaiting: () => boolean, failedCount: () => number) {
  let inflight: Promise<void> | null = null
  return async function run(arg: A): Promise<number> {
    for (;;) {
      while (inflight) await inflight.catch(() => undefined)
      if (!hasWaiting()) return failedCount()
      // 检查和占位之间没有 await：同时醒来的另一个调用会看到这一轮，接着等
      const p = drain(arg)
      inflight = p
      try {
        await p
      } finally {
        if (inflight === p) inflight = null
      }
    }
  }
}

/** 待传的文件和上传动作。run(ownerId) 逐个传，返回还没传上的张数。owner：传到记账（默认）还是车补（导航截图，没有类型可切）。
 *  列表以 ref 为准（异步上传过程中随时读到最新的），每次改动同步一份到 state 触发重绘。 */
export function useUploadQueue(owner: AttachmentOwner = 'entry') {
  const qc = useQueryClient()
  const ref = useRef<PendingFile[]>([])
  const [items, setItems] = useState<PendingFile[]>([])

  const update = useCallback((fn: (xs: PendingFile[]) => PendingFile[]) => {
    ref.current = fn(ref.current)
    setItems(ref.current)
  }, [])

  useEffect(
    () => () => {
      for (const it of ref.current) if (it.preview) URL.revokeObjectURL(it.preview)
    },
    [],
  )

  const patch = useCallback(
    (key: string, p: Partial<PendingFile>) => update((xs) => xs.map((x) => (x.key === key ? { ...x, ...p } : x))),
    [update],
  )

  const add = useCallback(
    (files: FileList | File[], kind: AttachmentKind | ((f: File) => AttachmentKind)): PendingFile[] => {
      const added = Array.from(files).map<PendingFile>((file) => ({
        key: newId(),
        attId: newId(),
        file,
        kind: typeof kind === 'function' ? kind(file) : kind,
        status: 'waiting',
        progress: 0,
        preview: /^image\//.test(file.type) ? URL.createObjectURL(file) : undefined,
      }))
      if (added.length) update((xs) => [...xs, ...added])
      return added
    },
    [update],
  )

  const remove = useCallback(
    (key: string) =>
      update((xs) => {
        const it = xs.find((x) => x.key === key)
        if (it?.preview) URL.revokeObjectURL(it.preview)
        return xs.filter((x) => x.key !== key)
      }),
    [update],
  )

  const setKind = useCallback((key: string, kind: AttachmentKind) => patch(key, { kind }), [patch])

  /**
   * 去掉一张待传的。没传上的那张可能其实已经存到服务端了（响应丢了）：先按它的附件 id 删一次（404 也算删掉），
   * 删成功才从列表里拿掉；网络不通删不掉就留着并提示，免得用户以为去掉了、实际还计在单据张数里。
   */
  const discard = useCallback(
    async (key: string): Promise<boolean> => {
      const it = ref.current.find((x) => x.key === key)
      if (!it || it.status === 'uploading') return false
      if (it.status === 'failed' && !it.fatal) {
        patch(key, { error: '正在删除…' })
        try {
          await deleteAttachment(it.attId)
          invalidateLedger(qc)
        } catch (e) {
          patch(key, { error: `删不掉：${errorMessage(e)}` })
          return false
        }
      }
      remove(key)
      return true
    },
    [patch, remove, qc],
  )

  /** 逐个传当前还在等的（传的过程中又选了新文件，也一起传掉）；失败的挂着，等用户点重试 */
  const drain = useCallback(
    async (ownerId: string): Promise<void> => {
      for (let next = ref.current.find((x) => x.status === 'waiting'); next; next = ref.current.find((x) => x.status === 'waiting')) {
        const key = next.key
        patch(key, { status: 'uploading', progress: 0, error: undefined })
        try {
          const prepared = next.prepared ?? (await shrinkImage(next.file))
          patch(key, { prepared })
          if (prepared.size > MAX_UPLOAD_BYTES) throw Object.assign(new Error('文件太大了，单个不能超过 15 MB'), { fatal: true })
          const att = await uploadAttachment(ownerId, prepared, {
            id: next.attId,
            kind: ref.current.find((x) => x.key === key)?.kind ?? next.kind,
            name: prepared.name || next.file.name,
            owner,
            onProgress: (r) => patch(key, { progress: r }),
          })
          // 核对服务端实际存下的类型：上次其实存上了、之后用户又切过类型时，以用户最后选的为准
          if (owner === 'entry') await ensureKind(att, ref.current.find((x) => x.key === key)?.kind ?? next.kind)
          remove(key)
          invalidateLedger(qc)
        } catch (e) {
          const fatal = (e as { fatal?: boolean }).fatal === true || isApiError(e, 415) || isApiError(e, 413)
          const message = isApiError(e, 415)
            ? '这个格式传不了（只收 JPEG、PNG、WebP、PDF、OFD；HEIC 请先转成 JPEG）'
            : e instanceof Error && !isApiError(e)
              ? e.message
              : errorMessage(e)
          patch(key, { status: 'failed', error: message, fatal, progress: 0 })
        }
      }
    },
    [patch, remove, qc, owner],
  )

  /** 传完所有在等的，返回还没传上的张数。已经有一轮在跑时等它跑完再接着传（serialRunner）。drain 不会变，只建一次 */
  const hasWaiting = useCallback(() => ref.current.some((x) => x.status === 'waiting'), [])
  const countFailed = useCallback(() => ref.current.filter((x) => x.status === 'failed').length, [])
  const runner = useRef<((ownerId: string) => Promise<number>) | null>(null)
  const run = useCallback(
    (ownerId: string) => {
      runner.current ??= serialRunner(drain, hasWaiting, countFailed)
      return runner.current(ownerId)
    },
    [drain, hasWaiting, countFailed],
  )

  /** 把失败的（能重试的）重新排进去 */
  const requeueFailed = useCallback(
    () => update((xs) => xs.map((x) => (x.status === 'failed' && !x.fatal ? { ...x, status: 'waiting', error: undefined } : x))),
    [update],
  )

  return { items, add, remove, discard, setKind, run, requeueFailed }
}

export type UploadQueue = ReturnType<typeof useUploadQueue>
