import { Icp } from '@/components/Icp'

/** 页脚备案号（登录页、「我的」底部） */
export function Footer() {
  return (
    <footer className="pb-[max(env(safe-area-inset-bottom),12px)] pt-5 text-center">
      <Icp />
    </footer>
  )
}
