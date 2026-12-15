import { defineConfig, mergeConfig } from 'vite'
import path from 'node:path'
import baseConfig from './vite.config'

export default defineConfig(env => {
  const base = typeof baseConfig === 'function' ? baseConfig(env) : baseConfig
  return mergeConfig(base, {
    base: './',
    build: {
      outDir: 'dist-desktop',
      emptyOutDir: true,
      rollupOptions: {
        input: { desktop: path.resolve(__dirname, 'desktop.html') },
      },
    },
  })
})
