/*
 * 响应式外壳（plan.md O4 两档）：
 * - < 1024px：底部 5 个标签（首页、账本、＋记一笔、结算、我的），内容区居中限宽 640px；
 *   标签栏贴底并让出 iPhone 底部横条（safe-area-inset-bottom），内容区底部留出标签栏的高度，最后一个按钮不会被挡。
 * - ≥ 1024px：左侧固定侧边栏 224px（品牌、记一笔、导航、当前用户），主区宽表格留给后面的 PR。
 * 高度只用 dvh/svh 和内容撑开，不写死，键盘弹出时页面可以滚动。
 */
import type { ReactNode } from 'react'
import { NavLink, Link, useLocation } from 'react-router-dom'
import type { Me } from '@/api/account'
import { Icon, type IconName } from '@/components/Icons'
import { LogoutButton } from '@/components/LogoutDialog'
import { cn } from '@/lib/utils'

interface NavItem {
  to: string
  label: string
  icon: IconName
  /** 这些路径下也亮这个标签（统计的入口在「结算」里，手机上进统计时「结算」亮着） */
  also?: string[]
}

const TABS: NavItem[] = [
  { to: '/', label: '首页', icon: 'home' },
  { to: '/ledger', label: '账本', icon: 'book' },
  { to: '/new', label: '记一笔', icon: 'plus' },
  { to: '/settle', label: '结算', icon: 'box', also: ['/stats'] },
  { to: '/me', label: '我的', icon: 'user' },
]

const SIDE: NavItem[] = [
  { to: '/', label: '首页', icon: 'home' },
  { to: '/ledger', label: '账本', icon: 'plane' },
  { to: '/entries', label: '账目明细', icon: 'book' },
  { to: '/settle', label: '月度结算', icon: 'box' },
  { to: '/stats', label: '统计', icon: 'chart' },
  { to: '/me', label: '我的', icon: 'user' },
]

export function Shell({ me, children }: { me: Me; children: ReactNode }) {
  const side = me.is_admin ? [...SIDE, { to: '/admin/users', label: '成员管理', icon: 'team' as const }] : SIDE
  const { pathname } = useLocation()
  const alsoActive = (it: NavItem) => !!it.also?.some((p) => pathname === p || pathname.startsWith(p + '/'))
  return (
    <div className="min-h-dvh lg:pl-[224px]">
      <aside
        aria-label="侧边栏"
        className="fixed inset-y-0 left-0 z-30 hidden w-[224px] flex-col border-r border-border bg-card px-3.5 py-5 lg:flex"
      >
        <Link to="/" className="flex items-center gap-2.5 px-2 pb-5 text-[17px] font-bold">
          <span className="flex size-[34px] items-center justify-center rounded-[10px] bg-primary text-white">
            <Icon name="box" size={18} />
          </span>
          出差报销小助手
        </Link>
        <Link
          to="/new"
          className="mb-4 flex h-11 items-center justify-center gap-2 rounded-lg bg-primary text-base font-bold text-white hover:bg-primary-dark"
        >
          <Icon name="plus" size={18} />
          记一笔
        </Link>
        <nav className="flex flex-col gap-0.5">
          {side.map((it) => (
            <NavLink
              key={it.to}
              to={it.to}
              end={it.to === '/'}
              className={({ isActive }) =>
                cn(
                  'flex h-[46px] items-center gap-3 rounded-xl px-3 text-base text-[#374151] hover:bg-muted',
                  isActive && 'bg-accent font-bold text-primary-dark hover:bg-accent',
                )
              }
            >
              <Icon name={it.icon} size={18} />
              {it.label}
            </NavLink>
          ))}
        </nav>
        <div className="mt-auto border-t border-border px-2 pt-4 text-sm text-muted-foreground">
          <b className="block text-[15px] text-foreground">{me.name || me.phone}</b>
          {me.dept && <span>{me.dept} · </span>}
          <LogoutButton className="text-sm text-muted-foreground hover:text-foreground" />
        </div>
      </aside>

      <main className="mx-auto w-full max-w-[640px] px-4 pb-[calc(var(--tabbar-h)+env(safe-area-inset-bottom)+20px)] pt-[env(safe-area-inset-top)] lg:max-w-[1100px] lg:px-7 lg:pb-10 lg:pt-6">
        {children}
      </main>

      <nav
        aria-label="底部导航"
        data-testid="tabbar"
        className="fixed inset-x-0 bottom-0 z-30 border-t border-border bg-card pb-[env(safe-area-inset-bottom)] lg:hidden"
      >
        <div className="mx-auto flex h-[var(--tabbar-h)] max-w-[640px] px-1.5">
          {TABS.map((it) =>
            it.to === '/new' ? (
              <NavLink key={it.to} to={it.to} className="flex flex-1 flex-col items-center justify-end gap-0.5 pb-1.5 text-[12.5px] text-[#a1a1aa]">
                <span className="-mt-5 flex size-[52px] items-center justify-center rounded-[18px] bg-primary text-white shadow-[0_6px_14px_rgba(15,123,100,.35)]">
                  <Icon name="plus" />
                </span>
                {it.label}
              </NavLink>
            ) : (
              <NavLink
                key={it.to}
                to={it.to}
                end={it.to === '/'}
                className={({ isActive }) =>
                  cn(
                    'flex min-h-11 flex-1 flex-col items-center justify-center gap-0.5 text-[12.5px] text-[#a1a1aa]',
                    (isActive || alsoActive(it)) && 'font-semibold text-primary',
                  )
                }
              >
                <Icon name={it.icon} />
                {it.label}
              </NavLink>
            ),
          )}
        </div>
      </nav>
    </div>
  )
}

/** 页面标题栏（设计稿 .topbar）：手机 22px，电脑 26px */
export function PageHeader({ title, back, right }: { title: string; back?: string; right?: ReactNode }) {
  return (
    <div className="flex items-center gap-2.5 pb-3 pt-4 lg:pb-5 lg:pt-0">
      {back && (
        <Link
          to={back}
          aria-label="返回"
          className="flex size-11 items-center justify-center rounded-xl border border-border bg-card"
        >
          <Icon name="left" size={18} />
        </Link>
      )}
      <h1 className="flex-1 text-[22px] font-bold lg:text-[26px]">{title}</h1>
      {right}
    </div>
  )
}
