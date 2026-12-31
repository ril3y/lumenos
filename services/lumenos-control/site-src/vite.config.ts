// Build the owner site into ../server/site with fixed, deterministic names. The output is committed
// so the image build host needs no Node: index.html, app.js and app.css (no hashes, no chunks, no
// inline script or style, which the server's CSP would refuse anyway), plus owner.css for the
// static agent guide (see build/agentStyles.ts).
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { agentStyles } from './build/agentStyles';
import { noticesBanner } from './build/notices';

const here = (path: string) => fileURLToPath(new URL(path, import.meta.url));

// `npm run dev` can proxy the owner API to a local synthetic control server, e.g.
// LUMENOS_CONTROL_URL=https://127.0.0.1:8443 npm run dev. Never point this at a real Mirror.
const control = process.env.LUMENOS_CONTROL_URL;
const proxied = [
  '/owner',
  '/agent',
  '/openapi.json',
  '/manrope.woff2',
  '/outfit.woff2',
  '/icon.svg',
  '/icon-180.png',
  '/favicon.ico',
  '/health',
];

export default defineConfig({
  base: '/',
  plugins: [react(), agentStyles()],
  publicDir: false,
  resolve: {
    alias: {
      // Shared modules that stay at their served paths (face-model.js is byte-for-byte shared
      // with the renderer and the Python server; qrcode.js is vendored).
      '@site': here('../server/site'),
    },
  },
  server: {
    fs: { allow: [here('.'), here('../server/site')] },
    proxy: control
      ? Object.fromEntries(proxied.map((path) => [path, { target: control, secure: false }]))
      : undefined,
  },
  build: {
    outDir: here('../server/site'),
    // Other files (fonts, agent.html, face-model.js, the vendored qrcode.js that the bundle
    // imports) live in the same folder.
    emptyOutDir: false,
    assetsDir: '',
    cssCodeSplit: false,
    modulePreload: { polyfill: false },
    sourcemap: false,
    reportCompressedSize: false,
    rolldownOptions: {
      output: {
        entryFileNames: 'app.js',
        // The minifier drops comments; the bundled code's license notices go on top afterwards.
        postBanner: noticesBanner(),
        chunkFileNames: 'app-[name].js',
        assetFileNames: (asset) =>
          asset.names.some((n) => n.endsWith('.css')) ? 'app.css' : '[name][extname]',
        codeSplitting: false,
      },
    },
  },
});
