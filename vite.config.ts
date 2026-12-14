import { defineConfig, loadEnv } from 'vite';
import { execFileSync } from 'node:child_process';
import react from '@vitejs/plugin-react';
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import { extname, resolve, sep } from 'node:path';

const mediaTypes: Record<string, string> = {
  '.acb': 'application/octet-stream', '.flac': 'audio/flac', '.m4a': 'audio/mp4',
  '.mp3': 'audio/mpeg', '.wav': 'audio/wav', '.png': 'image/png',
  '.webp': 'image/webp', '.json': 'application/json; charset=utf-8',
};

// Serve mounted data directly: Vite's public-file inventory does not reliably
// discover newly published files inside an external symlink without a restart.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), 'CAMPUS_');
  const previewRemote = process.env.CAMPUS_PREVIEW_REMOTE;
  let revision = process.env.CAMPUS_BUILD_REVISION || 'source';
  if (!process.env.CAMPUS_BUILD_REVISION) {
    try {
      revision = execFileSync('git', ['rev-parse', '--short=7', 'HEAD'], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
      if (execFileSync('git', ['diff', 'HEAD', '--name-only'], { encoding: 'utf8' }).trim()) revision += '-local';
    } catch { /* Source archives and Docker builds may not include Git metadata. */ }
  }
  const buildVersion = `${new Date().toISOString().replace(/[-:]/g, '').replace('T', '.').slice(0, 15)}-${revision}`;
  return {
    define: { __APP_BUILD_VERSION__: JSON.stringify(buildVersion), __APP_BUILD_REVISION__: JSON.stringify(revision === 'source' ? buildVersion : revision) },
    publicDir: process.env.CAMPUS_CLOUDFLARE_BUILD ? '.wrangler/ui-public' : 'public',
    build: { outDir: process.env.CAMPUS_CLOUDFLARE_BUILD ? '.cloudflare-dist' : 'dist' },
    plugins: [react(), {
      name: 'campus-local-data',
      configureServer(server) {
        server.middlewares.use(async (req, res, next) => {
          const url = req.url || '';
          if (previewRemote && url.startsWith('/catalog/')) return next();
          const folder = url.startsWith('/music/') ? 'music' : url.startsWith('/audio/') ? 'audio' : url.startsWith('/catalog/') ? 'catalog' : url.startsWith('/assets/images/') ? 'assets' : null;
          if (!folder) return next();
          if (req.method !== 'GET' && req.method !== 'HEAD') { res.statusCode = 405; res.end(); return; }
          try {
            const root = folder === 'music' ? resolve('data/music') : folder === 'audio' ? resolve(env.CAMPUS_AUDIO_BANKS || 'public/audio') : resolve(env.CAMPUS_WEB_DATA || 'public', folder);
            const relative = decodeURIComponent(url.split('?')[0].slice(folder.length + 2));
            const file = resolve(root, relative);
            if (!file.startsWith(root + sep)) { res.statusCode = 403; res.end(); return; }
            const info = await stat(file);
            if (!info.isFile()) { res.statusCode = 404; res.end(); return; }
            res.setHeader('Content-Type', mediaTypes[extname(file)] || 'application/octet-stream');
            res.setHeader('Cache-Control', file.endsWith('.acb') ? 'no-cache, no-transform' : 'no-cache');
            if (folder === 'audio' || folder === 'music') {
              res.setHeader('Accept-Ranges', 'bytes');
              if (req.headers.range) {
                const match = /^bytes=(\d*)-(\d*)$/.exec(req.headers.range);
                const start = match?.[1] ? Number(match[1]) : Math.max(0, info.size - Number(match?.[2] || 0));
                const end = match?.[1] && match[2] ? Math.min(Number(match[2]), info.size - 1) : info.size - 1;
                if (!match || (!match[1] && !match[2]) || match.slice(1).some(n => !Number.isSafeInteger(Number(n))) || start > end || start >= info.size) { res.statusCode = 416; res.setHeader('Content-Range', `bytes */${info.size}`); res.end(); return; }
                res.statusCode = 206; res.setHeader('Content-Range', `bytes ${start}-${end}/${info.size}`); res.setHeader('Content-Length', end-start+1);
                if (req.method === 'HEAD') { res.end(); return; }
                createReadStream(file, { start, end }).on('error', () => res.destroy()).pipe(res); return;
              }
            }
            res.setHeader('Content-Length', info.size);
            if (req.method === 'HEAD') { res.end(); return; }
            createReadStream(file).on('error', () => res.destroy()).pipe(res);
          } catch { res.statusCode = 404; res.end('Resource not found'); }
        });
      },
    }],
    server: { proxy: { ...(previewRemote ? { '/catalog': { target: previewRemote, changeOrigin: true }, '/media': { target: previewRemote, changeOrigin: true }, '/api/resources': { target: previewRemote, changeOrigin: true } } : {}), '/api': { target: process.env.CAMPUS_API_PROXY_TARGET || env.CAMPUS_API_PROXY_TARGET || 'http://127.0.0.1:8787' } } },
    optimizeDeps: { exclude: ['lucide-react'] },
  };
});
