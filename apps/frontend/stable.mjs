// Local macOS only. Serve the selected build without watching the checkout.
import { dirname } from 'node:path';
import { preview } from 'vite';

const target = process.env.VITE_PROXY_TARGET;
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(target ?? '')) throw Error('Invalid API target');
const proxy = { target, changeOrigin: true };
await preview({
  configFile: false,
  envDir: false,
  root: dirname(process.argv[2]),
  publicDir: false,
  build: { outDir: process.argv[2] },
  preview: {
    host: '127.0.0.1',
    port: Number(process.argv[3]),
    strictPort: true,
    headers: { 'Cache-Control': 'no-cache' },
    proxy: { '/api': proxy, '/health': proxy },
  },
});
