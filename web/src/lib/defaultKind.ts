import type { AttachmentKind } from '@/api/ledger'

/** PDF、OFD（全电发票）这类文件；缩略图显示文件图标 + 文件名 */
/** OFD（全电发票）：类型 application/ofd 或文件名 .ofd（PR #16 Opus 细节 2：没扩展名的也认） */
export function isOfd(f: { type?: string | null; mime?: string | null; name?: string; orig_name?: string }): boolean {
  return (f.type ?? f.mime ?? '').toLowerCase() === 'application/ofd' || /\.ofd$/i.test(f.name ?? f.orig_name ?? '')
}

export function isInvoiceDoc(f: { type?: string | null; mime?: string | null; name?: string; orig_name?: string }): boolean {
  const type = (f.type ?? f.mime ?? '').toLowerCase()
  const name = f.name ?? f.orig_name ?? ''
  return type === 'application/pdf' || type === 'application/ofd' || /\.(pdf|ofd)$/i.test(name)
}

/**
 * 附件默认算哪类（黄总定的规则，只看文件类型）：PDF、OFD 算发票（计单据张数）；
 * 图片（拍照、相册、选文件、拖进来）一律先算其他凭证，拍的是纸质发票就在缩略图下点「这是发票」。
 */
export function defaultKind(file: { name?: string; type?: string }): AttachmentKind {
  return isInvoiceDoc(file) ? 'invoice' : 'other'
}
