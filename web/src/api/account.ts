/** 账户相关接口（服务端 server/app/routes/）和 TanStack Query 钩子 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from './client'

export interface Me {
  id: string
  phone: string
  is_admin: boolean
  name: string
  dept: string
  title: string
  phone_display: string
}

export interface LinkInfo {
  phone: string
  purpose: 'setup' | 'reset'
  name: string
  dept: string
}

export interface Member {
  id: string
  phone: string
  name: string
  dept: string
  status: 'invited' | 'active' | 'disabled'
  is_admin: boolean
  has_password: boolean
  created_at: string
  last_login_at: string | null
}

export interface PasswordLink {
  url: string
  purpose: 'setup' | 'reset'
  expires_in_days: number
}

export const meKey = ['me'] as const
export const membersKey = ['admin', 'users'] as const

export function useMe() {
  return useQuery({ queryKey: meKey, queryFn: ({ signal }) => api<Me>('/me', { signal }), staleTime: 60_000 })
}

export function useLogin() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: { phone: string; password: string }) =>
      api<Me>('/auth/login', { method: 'POST', body, authRedirect: false }),
    onSuccess: (me) => {
      qc.clear()
      qc.setQueryData(meKey, me)
    },
    meta: { inline: true },
  })
}

export function useLogout() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: () => api<void>('/auth/logout', { method: 'POST', authRedirect: false }),
    onSuccess: () => qc.clear(),
  })
}

/** 令牌只放请求体（链接里它在 # 后面，服务器和访问日志都看不到） */
export function useLinkInfo(token: string) {
  return useQuery({
    queryKey: ['password-link', token],
    queryFn: ({ signal }) =>
      api<LinkInfo>('/password-links/check', { method: 'POST', body: { token }, signal, authRedirect: false }),
    retry: false,
    staleTime: Infinity,
    meta: { inline: true },
  })
}

export function useSetPassword(token: string) {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: { password: string; name?: string; dept?: string }) =>
      api<Me>('/password-links/use', { method: 'POST', body: { token, ...body }, authRedirect: false }),
    onSuccess: (me) => {
      qc.clear()
      qc.setQueryData(meKey, me)
    },
    meta: { inline: true },
  })
}

export function useSaveHeader() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: Pick<Me, 'name' | 'dept' | 'title' | 'phone_display'>) => api<Me>('/me/header', { method: 'PUT', body }),
    onSuccess: (me) => qc.setQueryData(meKey, me),
  })
}

export function useChangePassword() {
  return useMutation({
    mutationFn: (body: { old_password: string; new_password: string }) => api<void>('/me/password', { method: 'POST', body }),
    meta: { inline: true },
  })
}

export function useMembers() {
  return useQuery({ queryKey: membersKey, queryFn: ({ signal }) => api<{ users: Member[] }>('/admin/users', { signal }) })
}

export function useCreateMember() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (body: { phone: string; name: string; is_admin: boolean }) =>
      api<{ user: Member; link: PasswordLink }>('/admin/users', { method: 'POST', body }),
    onSuccess: () => qc.invalidateQueries({ queryKey: membersKey }),
    meta: { inline: true },
  })
}

export function useMemberAction() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: ({ id, action }: { id: string; action: 'disable' | 'enable' | 'reset-link' }) =>
      api<{ user: Member; link?: PasswordLink }>(`/admin/users/${encodeURIComponent(id)}/${action}`, { method: 'POST' }),
    onSuccess: () => qc.invalidateQueries({ queryKey: membersKey }),
  })
}
