import psbBadge from '@/assets/psb-badge.png'

/** 备案号（网站号，见 docs/plan.md 3.4 第 2 步）：页面底部显示并链接到工信部网站 */
export const ICP_TEXT = '苏ICP备2026094233号-1'
export const ICP_URL = 'https://beian.miit.gov.cn/'
/** 公安联网备案号（主域名 yuanhuishop.cn，2026-12-21）：前面带公安备案图标，链接到公安备案网的查询页 */
export const PSB_TEXT = '苏公网安备32028102004259号'
export const PSB_URL = 'https://beian.mps.gov.cn/#/query/webSearch?code=32028102004259'

/** 两个号各自不拆行；一行放不下时公安备案号整个换到下一行，居中 */
export function Icp() {
  const link = 'whitespace-nowrap hover:underline'
  return (
    <div className="flex flex-wrap items-center justify-center gap-x-4 gap-y-1 text-xs text-muted-foreground">
      <a href={ICP_URL} target="_blank" rel="noreferrer" className={link}>
        {ICP_TEXT}
      </a>
      <a href={PSB_URL} target="_blank" rel="noreferrer" className={`${link} inline-flex items-center gap-1`}>
        <img src={psbBadge} alt="" width={62} height={67} className="h-[1.25em] w-auto" />
        {PSB_TEXT}
      </a>
    </div>
  )
}
