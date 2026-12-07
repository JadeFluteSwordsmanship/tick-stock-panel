import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 托管扩展包配套页面: 单文件自包含 ES 模块, 直接作为 extension.yaml 的 frontend 产物。
export default defineConfig({
  plugins: [react()],
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: {
    outDir: '../dist',
    emptyOutDir: true,
    lib: { entry: 'src/extension.tsx', formats: ['es'] },
    rollupOptions: { output: { entryFileNames: 'extension.mjs', chunkFileNames: '[name].mjs' } },
  },
})
