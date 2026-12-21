import { execFileSync } from 'node:child_process'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

function resolveRelease(): string {
  const raw = process.env.VITE_RELEASE?.trim()
  if (raw) {
    const normalized = raw.length === 40 && /^[0-9a-f]+$/i.test(raw) ? raw.slice(0, 7) : raw
    return normalized.slice(0, 40)
  }
  try {
    const sha = execFileSync('git', ['rev-parse', '--short=7', 'HEAD'], {
      encoding: 'utf8',
      stdio: ['ignore', 'pipe', 'ignore'],
    }).trim()
    if (sha) return sha.slice(0, 40)
  } catch {
    // Fall through to GITHUB_SHA/dev when git metadata is unavailable.
  }
  const ghSha = process.env.GITHUB_SHA?.trim()
  return ghSha ? ghSha.slice(0, 7) : 'dev'
}

const RELEASE = resolveRelease()

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    {
      name: 'homebar-release-meta',
      transformIndexHtml(html) {
        return html.replace(
          '</head>',
          `    <meta name="homebar-release" content="${RELEASE}" />\n  </head>`,
        )
      },
    },
  ],
  define: {
    __APP_RELEASE__: JSON.stringify(RELEASE),
  },
  server: {
    proxy: {
      '/api': 'http://127.0.0.1:8100',
    },
  },
  preview: {
    proxy: {
      '/api': 'http://127.0.0.1:8100',
    },
  },
})
