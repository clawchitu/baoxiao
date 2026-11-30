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

/**
 * 先向服务端要链接、再复制。iOS Safari 只允许在点按的那一刻写剪贴板，等完网络再写会被拒：
 * 支持 ClipboardItem 的浏览器把「还在路上的链接」直接交给剪贴板（点按时就调用），拿到后自动写入；
 * 不支持的退回「拿到链接再 writeText」。返回是否复制成功；失败时调用方显示可长按选中的文本框。
 */
export async function copyFromPromise(text: Promise<string>): Promise<boolean> {
  try {
    if (typeof ClipboardItem !== 'undefined' && navigator.clipboard?.write) {
      const item = new ClipboardItem({ 'text/plain': text.then((t) => new Blob([t], { type: 'text/plain' })) })
      await navigator.clipboard.write([item])
      return true
    }
  } catch {
    // 往下退
  }
  try {
    return await copyText(await text)
  } catch {
    return false
  }
}
