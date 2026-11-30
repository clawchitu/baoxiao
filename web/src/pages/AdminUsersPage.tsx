import { zodResolver } from '@hookform/resolvers/zod'
import { useRef, useState } from 'react'
import { Controller, useForm } from 'react-hook-form'
import { toast } from 'sonner'
import { useCreateMember, useMemberAction, useMembers, type Me, type Member, type PasswordLink } from '@/api/account'
import { errorMessage, isApiError } from '@/api/client'
import { PageHeader } from '@/components/Shell'
import { ErrorCard, Loading } from '@/components/States'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardHint } from '@/components/ui/card'
import { Dialog, DialogClose, DialogContent, DialogDescription, DialogFooter, DialogTitle } from '@/components/ui/dialog'
import { FieldError, Input, Label } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { formatDateTime, formatPhone } from '@/lib/format'
import { copyText } from '@/lib/clipboard'
import { newMemberSchema, type NewMemberForm } from '@/lib/validation'

const STATUS: Record<Member['status'], { text: string; variant: 'default' | 'gray' | 'warn' }> = {
  active: { text: '正常', variant: 'default' },
  invited: { text: '待设密码', variant: 'warn' },
  disabled: { text: '已停用', variant: 'gray' },
}

export function AdminUsersPage({ me }: { me: Me }) {
  const members = useMembers()
  const [creating, setCreating] = useState(false)
  const [shown, setShown] = useState<{ member: Member; link: PasswordLink } | null>(null)
  const [confirmDisable, setConfirmDisable] = useState<Member | null>(null)
  const action = useMemberAction()

  const resetLink = (m: Member) =>
    action.mutate({ id: m.id, action: 'reset-link' }, { onSuccess: (r) => r.link && setShown({ member: r.user, link: r.link }) })
  const enable = (m: Member) => action.mutate({ id: m.id, action: 'enable' }, { onSuccess: () => toast.success(`已启用 ${m.name}`) })
  const disable = (m: Member) =>
    action.mutate(
      { id: m.id, action: 'disable' },
      {
        onSuccess: () => {
          toast.success(`已停用 ${m.name}，他的登录已全部失效`)
          setConfirmDisable(null)
        },
      },
    )

  return (
    <>
      <PageHeader
        title="成员管理"
        back="/me"
        right={
          <Button size="sm" onClick={() => setCreating(true)}>
            新建成员
          </Button>
        }
      />
      <CardHint className="mb-3">只管账号：建号、停用、重置密码。管理员看不到别人的账。</CardHint>
      {members.isPending ? (
        <Loading />
      ) : members.isError ? (
        <ErrorCard error={members.error} onRetry={() => members.refetch()} />
      ) : (
        <div className="grid gap-3 lg:grid-cols-2">
          {members.data.users.map((m) => (
            <Card key={m.id} data-testid="member">
              <div className="flex items-start gap-3">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <b className="text-[17px]">{m.name}</b>
                    <Badge variant={STATUS[m.status].variant}>{STATUS[m.status].text}</Badge>
                    {m.is_admin && <Badge variant="gray">管理员</Badge>}
                  </div>
                  <div className="mt-1 text-sm tabular-nums text-muted-foreground">
                    {formatPhone(m.phone)}
                    {m.dept && ` · ${m.dept}`}
                  </div>
                  <div className="mt-0.5 text-[13px] text-muted-foreground">
                    {m.last_login_at ? `最后登录 ${formatDateTime(m.last_login_at)}` : '还没登录过'}
                  </div>
                </div>
              </div>
              {m.id !== me.id && (
                <div className="mt-3 grid grid-cols-2 gap-2">
                  {m.status === 'disabled' ? (
                    <Button variant="ghost" size="sm" disabled={action.isPending} onClick={() => enable(m)}>
                      启用
                    </Button>
                  ) : (
                    <Button variant="ghost" size="sm" disabled={action.isPending} onClick={() => setConfirmDisable(m)}>
                      停用
                    </Button>
                  )}
                  <Button variant="soft" size="sm" disabled={action.isPending || m.status === 'disabled'} onClick={() => resetLink(m)}>
                    {m.has_password ? '重置密码' : '重发链接'}
                  </Button>
                </div>
              )}
            </Card>
          ))}
        </div>
      )}

      <NewMemberDialog
        open={creating}
        onOpenChange={setCreating}
        onCreated={(member, link) => {
          setCreating(false)
          setShown({ member, link })
        }}
      />
      <LinkDialog shown={shown} onClose={() => setShown(null)} />
      <Dialog open={!!confirmDisable} onOpenChange={(v) => !v && setConfirmDisable(null)}>
        <DialogContent>
          <DialogTitle>停用 {confirmDisable?.name}？</DialogTitle>
          <DialogDescription>停用后他马上会被退出登录、不能再登录；数据都保留，以后可以再启用。</DialogDescription>
          <DialogFooter>
            <DialogClose asChild>
              <Button variant="ghost">取消</Button>
            </DialogClose>
            <Button variant="destructive" disabled={action.isPending} onClick={() => confirmDisable && disable(confirmDisable)}>
              停用
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  )
}

function NewMemberDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean
  onOpenChange: (v: boolean) => void
  onCreated: (m: Member, l: PasswordLink) => void
}) {
  const create = useCreateMember()
  const form = useForm<NewMemberForm, unknown, { phone: string; name: string; is_admin: boolean }>({
    resolver: zodResolver(newMemberSchema),
    defaultValues: { phone: '', name: '', is_admin: false },
  })
  const { errors } = form.formState
  const close = (v: boolean) => {
    if (!v) {
      form.reset()
      create.reset()
    }
    onOpenChange(v)
  }
  const onSubmit = form.handleSubmit((v) =>
    create.mutate(v, {
      onSuccess: (r) => {
        form.reset()
        onCreated(r.user, r.link)
      },
      onError: (e) => {
        if (isApiError(e) && e.code === 'phone_taken') form.setError('phone', { message: e.message })
        else form.setError('root', { message: errorMessage(e) })
      },
    }),
  )
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent>
        <form onSubmit={onSubmit} noValidate>
          <DialogTitle>新建成员</DialogTitle>
          <DialogDescription>建好后会给一条设置密码的链接，通过微信发给本人，7 天内有效。</DialogDescription>
          <Label htmlFor="m-phone">手机号</Label>
          <Input id="m-phone" type="tel" inputMode="numeric" aria-invalid={!!errors.phone} {...form.register('phone')} />
          <FieldError message={errors.phone?.message} />
          <Label htmlFor="m-name">姓名</Label>
          <Input id="m-name" aria-invalid={!!errors.name} {...form.register('name')} />
          <FieldError message={errors.name?.message} />
          <label htmlFor="m-admin" className="mt-4 flex min-h-11 items-center justify-between gap-3">
            <span>
              <b className="block text-base">设为管理员</b>
              <span className="text-[13.5px] text-muted-foreground">能管成员、改车补标准；同样看不到别人的账</span>
            </span>
            <Controller
              control={form.control}
              name="is_admin"
              render={({ field }) => <Switch id="m-admin" checked={field.value} onCheckedChange={field.onChange} />}
            />
          </label>
          <FieldError message={errors.root?.message} />
          <div className="mt-5 grid grid-cols-2 gap-2.5">
            <DialogClose asChild>
              <Button variant="ghost">取消</Button>
            </DialogClose>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? '创建中…' : '创建'}
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  )
}

function LinkDialog({ shown, onClose }: { shown: { member: Member; link: PasswordLink } | null; onClose: () => void }) {
  const ref = useRef<HTMLTextAreaElement>(null)
  const [copyFailed, setCopyFailed] = useState(false)
  const onCopy = async () => {
    if (!shown) return
    const ok = await copyText(shown.link.url, ref.current)
    setCopyFailed(!ok)
    if (ok) toast.success('链接已复制，去微信里发给他')
    else ref.current?.select()
  }
  return (
    <Dialog
      open={!!shown}
      onOpenChange={(v) => {
        if (!v) {
          setCopyFailed(false)
          onClose()
        }
      }}
    >
      <DialogContent>
        <DialogTitle>{shown?.link.purpose === 'reset' ? '重置密码链接' : '设置密码链接'}</DialogTitle>
        <DialogDescription>
          发给 {shown?.member.name}（{shown && formatPhone(shown.member.phone)}），{shown?.link.expires_in_days} 天内有效、只能用一次。
          这个链接只显示这一次，关掉后要重新生成。
        </DialogDescription>
        <textarea
          ref={ref}
          readOnly
          aria-label="设置密码链接"
          data-testid="link-text"
          value={shown?.link.url ?? ''}
          rows={3}
          onFocus={(e) => e.currentTarget.select()}
          className="mt-4 w-full resize-none break-all rounded-lg border border-border bg-muted p-3 font-mono text-[15px] leading-snug"
        />
        {copyFailed && (
          <p role="alert" className="mt-1.5 text-sm text-[#b45309]">
            自动复制不了，请长按上面的链接，选「全选」再「复制」。
          </p>
        )}
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="ghost">关闭</Button>
          </DialogClose>
          <Button onClick={onCopy}>复制链接</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
