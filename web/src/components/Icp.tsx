/** 备案号（网站号，见 docs/plan.md 3.4 第 2 步）：页面底部显示并链接到工信部网站 */
export const ICP_TEXT = '苏ICP备2026094233号-1'
export const ICP_URL = 'https://beian.miit.gov.cn/'

export function Icp({ className }: { className?: string }) {
  return (
    <a href={ICP_URL} target="_blank" rel="noreferrer" className={className ?? 'text-xs text-muted-foreground hover:underline'}>
      {ICP_TEXT}
    </a>
  )
}
