import base from './vite.config.js'

// Relay runs PrimeVue in unstyled mode ({ unstyled: true }), so @primeuix/styles/* CSS strings are dead code.
const stripPrimeStyles = {
  name: 'strip-primeuix-styles',
  enforce: 'pre',
  resolveId(id) {
    if (id.startsWith('@primeuix/styles/')) return '\0empty-primeuix-style'
  },
  load(id) {
    if (id === '\0empty-primeuix-style') return 'export const style = "";'
  },
}

const realtimeLibraries = /\/node_modules\/(socket\.io-client|socket\.io-parser|engine\.io-client|engine\.io-parser|@socket\.io)\//
const bootVendorLibraries = /\/node_modules\/(vue|@vue|vue-router|primevue|@primevue|@primeuix|@lucide\/vue|@noble\/hashes)\//

function siteManualChunks(id) {
  if (!id.includes('/node_modules/')) return undefined
  if (id.includes('/node_modules/lottie-web/') || id.includes('/node_modules/hyperlist/')) return undefined
  if (realtimeLibraries.test(id)) return 'realtime'
  if (bootVendorLibraries.test(id)) return 'vendor'
  return undefined
}

export default {
  ...base,
  base: '/assets/relay_core/relay/',
  plugins: [...(base.plugins || []), stripPrimeStyles],
  build: {
    ...base.build,
    cssCodeSplit: true,
    manifest: true,
    outDir: '../relay_core/public/relay',
    emptyOutDir: true,
    rollupOptions: {
      ...base.build.rollupOptions,
      input: 'site.html',
      output: {
        ...base.build.rollupOptions?.output,
        manualChunks: siteManualChunks,
      },
    },
  },
}
