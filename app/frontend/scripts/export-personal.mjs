// Compile the same page as a self-contained, network-disabled local document.
import { createHash } from 'node:crypto'
import { lstat, readFile, writeFile } from 'node:fs/promises'
import { basename } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'vite'
import vue from '@vitejs/plugin-vue'

const [input, output] = process.argv.slice(2)
if (!input || !output?.endsWith('.html')) {
  throw new Error('Usage: npm run export:personal -- personal-<sha256>.json.gz new-account.html')
}
const meta = await lstat(input)
if (!meta.isFile() || !meta.size || meta.size > 32000000) throw new Error('Invalid report size or type')
const compressed = await readFile(input)
const digest = createHash('sha256').update(compressed).digest('hex')
if (basename(input) !== 'personal-' + digest + '.json.gz') throw new Error('Invalid report checksum')
const result = await build({
  configFile: false, plugins: [vue()], publicDir: false,
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: {
    write: false, cssCodeSplit: false, minify: 'esbuild',
    lib: { entry: fileURLToPath(new URL('./personal-entry.js', import.meta.url)), formats: ['iife'], name: 'Personal' },
  },
})
const artifacts = (Array.isArray(result) ? result[0] : result).output
const js = artifacts.find(a => a.type === 'chunk' && a.isEntry)?.code
const css = artifacts.find(a => a.type === 'asset' && a.fileName.endsWith('.css'))?.source
if (!js || !css || /<\/script/i.test(js) || /<\/style/i.test(css)) throw new Error('Unexpected Vite output')
const hash = createHash('sha256').update(js).digest('base64')
const page = [
  '<!doctype html><html lang="zh-CN"><head><meta charset="UTF-8">',
  '<meta name="viewport" content="width=device-width, initial-scale=1">',
  `<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'sha256-${hash}'; style-src 'unsafe-inline'; connect-src 'none'; base-uri 'none'; form-action 'none'">`,
  '<title>个人账户月结 · C13 历史模拟</title>',
  '<style>body{margin:0;padding:clamp(12px,3vw,36px);background:#f5f8fa}'+css+'</style></head>',
  '<body><div id="app">正在核验本地月结文件，请使用支持 JavaScript 的新版浏览器。</div>',
  '<script type="application/octet-stream" id="statement" data-name="'+basename(input)+'">'+compressed.toString('base64')+'</script>',
  '<script>'+js+'</script></body></html>',
].join('\n')
await writeFile(output, page, { mode: 0o600, flag: 'wx' })
console.log('Exported offline personal account statement (' + digest.slice(0, 12) + ').')
