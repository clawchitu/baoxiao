import { cpSync } from 'node:fs'
import { fileURLToPath, URL } from 'node:url'
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig, type Plugin } from 'vite'

// PDF 预览（PR-L）：pdf.js 画没嵌字体的中文 PDF（老式电子发票常见 STSong + UniGB-UCS2-H）要用内置 CMap，
// 构建时把 pdfjs-dist/cmaps 原样拷到 dist/assets/pdfjs-cmaps/（同源，按需取，首屏不下载）
const pdfjsCmaps: Plugin = {
  name: 'pdfjs-cmaps',
  apply: 'build',
  writeBundle(opts) {
    cpSync(fileURLToPath(new URL('./node_modules/pdfjs-dist/cmaps', import.meta.url)), `${opts.dir}/assets/pdfjs-cmaps`, { recursive: true })
  },
}

// 开发时 /api、/healthz 转发到本机 FastAPI（uvicorn 默认 8000）
export default defineConfig({
  plugins: [react(), tailwindcss(), pdfjsCmaps],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8000',
      '/healthz': 'http://127.0.0.1:8000',
    },
  },
})
