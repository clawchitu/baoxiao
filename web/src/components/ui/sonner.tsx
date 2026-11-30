import { Toaster as Sonner, type ToasterProps } from 'sonner'

/* 轻提示：顶部居中（避开手机底部标签栏），3 秒消失 */
function Toaster(props: ToasterProps) {
  return (
    <Sonner
      position="top-center"
      duration={3000}
      containerAriaLabel="通知"
      hotkey={[]}
      toastOptions={{ style: { fontSize: '15px', fontFamily: 'inherit' } }}
      {...props}
    />
  )
}

export { Toaster }
