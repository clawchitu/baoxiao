import { Icp } from '@/components/Icp'

export default function App() {
  return (
    <div className="flex min-h-svh flex-col">
      <main className="mx-auto flex w-full max-w-md flex-1 flex-col items-center justify-center gap-2 p-6 text-center">
        <h1 className="text-2xl font-semibold">出差报销小助手</h1>
        <p className="text-muted-foreground">云端版正在建设中</p>
      </main>
      <footer className="pb-[max(env(safe-area-inset-bottom),12px)] pt-2 text-center">
        <Icp />
      </footer>
    </div>
  )
}
