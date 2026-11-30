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

/** 待传的文件和上传动作。run(ownerId) 逐个传，返回还没传上的张数。owner：传到记账（默认）还是车补（导航截图，没有类型可切）。
 *  列表以 ref 为准（异步上传过程中随时读到最新的），每次改动同步一份到 state 触发重绘。 */
export function useUploadQueue(owner: AttachmentOwner = 'entry') {
  const qc = useQueryClient()
  const ref = useRef<PendingFile[]>([])
  const [items, setItems] = useState<PendingFile[]>([])
  const running = useRef(false)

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
    (files: FileList | File[], kind: AttachmentKind) => {
      const list = Array.from(files)
      if (!list.length) return
      update((xs) => [
        ...xs,
        ...list.map<PendingFile>((file) => ({
          key: newId(),
          attId: newId(),
          file,
          kind,
          status: 'waiting',
          progress: 0,
          preview: /^image\//.test(file.type) ? URL.createObjectURL(file) : undefined,
        })),
      ])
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
    async (key: string) => {
      const it = ref.current.find((x) => x.key === key)
      if (!it || it.status === 'uploading') return
      if (it.status === 'failed' && !it.fatal) {
        patch(key, { error: '正在删除…' })
        try {
          await deleteAttachment(it.attId)
          invalidateLedger(qc)
        } catch (e) {
          patch(key, { error: `删不掉：${errorMessage(e)}` })
          return
        }
      }
      remove(key)
    },
    [patch, remove, qc],
  )

  const failedCount = () => ref.current.filter((x) => x.status === 'failed').length

  const run = useCallback(
    async (entryId: string): Promise<number> => {
      if (running.current) return failedCount()
      running.current = true
      try {
        // 逐个传当前还在等的（传的过程中又选了新文件，也一起传掉）；失败的挂着，等用户点重试
        for (let next = ref.current.find((x) => x.status === 'waiting'); next; next = ref.current.find((x) => x.status === 'waiting')) {
          const key = next.key
          patch(key, { status: 'uploading', progress: 0, error: undefined })
          try {
            const prepared = next.prepared ?? (await shrinkImage(next.file))
            patch(key, { prepared })
            if (prepared.size > MAX_UPLOAD_BYTES) throw Object.assign(new Error('文件太大了，单个不能超过 15 MB'), { fatal: true })
            const att = await uploadAttachment(entryId, prepared, {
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
              ? '这个格式传不了（只收 JPEG、PNG、WebP、PDF；HEIC 请先转成 JPEG）'
              : e instanceof Error && !isApiError(e)
                ? e.message
                : errorMessage(e)
            patch(key, { status: 'failed', error: message, fatal, progress: 0 })
          }
        }
        return failedCount()
      } finally {
        running.current = false
      }
    },
    [patch, remove, qc, owner],
  )

  /** 把失败的（能重试的）重新排进去 */
  const requeueFailed = useCallback(
    () => update((xs) => xs.map((x) => (x.status === 'failed' && !x.fatal ? { ...x, status: 'waiting', error: undefined } : x))),
    [update],
  )

  return { items, add, remove, discard, setKind, run, requeueFailed }
}

export type UploadQueue = ReturnType<typeof useUploadQueue>
