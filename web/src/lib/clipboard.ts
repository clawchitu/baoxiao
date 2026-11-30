/** 复制文字：先用剪贴板接口，不行就退回 execCommand；都不行返回 false（让用户长按文本框自己复制） */
export async function copyText(text: string, fallbackEl?: HTMLTextAreaElement | null): Promise<boolean> {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // 微信、旧浏览器、非安全上下文：往下退
  }
  if (fallbackEl) {
    fallbackEl.focus()
    fallbackEl.select()
    fallbackEl.setSelectionRange(0, text.length)
    try {
      return document.execCommand('copy')
    } catch {
      return false
    }
  }
  return false
}
