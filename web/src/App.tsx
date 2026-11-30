import { QueryClientProvider } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { createBrowserRouter, Outlet, RouterProvider } from 'react-router-dom'
import { useMe, type Me } from '@/api/account'
import { isApiError, loginUrl, setUnauthorizedHandler } from '@/api/client'
import { createQueryClient } from '@/api/queryClient'
import { Shell } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Toaster } from '@/components/ui/sonner'
import { AdminUsersPage } from '@/pages/AdminUsersPage'
import { LoginPage } from '@/pages/LoginPage'
import { MePage } from '@/pages/MePage'
import { HomePage, LedgerPage, NewEntryPage, NoAccess, NotFound, SettlePage } from '@/pages/Placeholders'
import { SetPasswordPage } from '@/pages/SetPasswordPage'

/** 要登录的页面：先取当前用户；401 时 api 客户端已经跳去 /login（带上原地址） */
function RequireAuth() {
  const me = useMe()
  if (me.isPending || isApiError(me.error, 401)) return <Loading />
  if (me.isError) return <ErrorCard error={me.error} onRetry={() => me.refetch()} />
  return (
    <Shell me={me.data}>
      <Outlet />
    </Shell>
  )
}

function WithMe({ render, admin = false }: { render: (me: Me) => ReactNode; admin?: boolean }) {
  const me = useMe().data
  if (!me) return null
  if (admin && !me.is_admin) return <NoAccess />
  return <>{render(me)}</>
}

const queryClient = createQueryClient()

const router = createBrowserRouter([
  { path: '/login', element: <LoginPage /> },
  { path: '/set-password/:token', element: <SetPasswordPage /> },
  {
    element: <RequireAuth />,
    children: [
      { path: '/', element: <WithMe render={(me) => <HomePage me={me} />} /> },
      { path: '/ledger', element: <LedgerPage /> },
      { path: '/new', element: <NewEntryPage /> },
      { path: '/settle', element: <SettlePage /> },
      { path: '/me', element: <WithMe render={(me) => <MePage me={me} />} /> },
      { path: '/admin/*', element: <WithMe admin render={(me) => <AdminUsersPage me={me} />} /> },
      { path: '*', element: <NotFound /> },
    ],
  },
])

setUnauthorizedHandler(() => {
  const { pathname, search } = window.location
  if (pathname === '/login' || pathname.startsWith('/set-password/')) return
  queryClient.removeQueries({ queryKey: ['me'] })
  void router.navigate(loginUrl(pathname + search), { replace: true })
})

export default function App() {
  const [qc] = useState(() => queryClient)
  return (
    <QueryClientProvider client={qc}>
      <RouterProvider router={router} />
      <Toaster />
    </QueryClientProvider>
  )
}
