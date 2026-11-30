import { defineConfig } from 'vite'
import { resolve } from 'node:path'

/**
 * M118（ADR 0024）：两个入口。
 *   index.html  = 管理后台（默认页，PPX 的 dev 与打包都只认这个名字）
 *   editor.html = 流程编辑器（M118 前的 index.html 平移过来）
 *
 * 必须显式配 `rollupOptions.input`：vite 默认只打包 index.html，
 * 不配的话打包态 editor.html 不存在，后台点「打开流程」就是 404。
 */
export default defineConfig({
  build: {
    rollupOptions: {
      input: {
        console: resolve(import.meta.dirname, 'index.html'),
        editor: resolve(import.meta.dirname, 'editor.html'),
      },
    },
  },
})
