// Compile the same page as a self-contained, network-disabled local document.
import { createHash } from 'node:crypto'
import { lstat, readFile, writeFile } from 'node:fs/promises'
import { basename } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from 'vite'
import vue from '@vitejs/plugin-vue'

const [kind, input, output, evidence] = process.argv.slice(2)
const pages = { personal: ['PersonalAccount', '个人账户月结'], sources: ['ReturnSources', '收益来源验证'], costs: ['FullCost', '个人账户全成本'], trend: ['TrendStudy', '市场趋势与择时'], industry: ['IndustryStudy', '行业趋势与市场主线'], leaders: ['LeadersStudy', '个股相对强度与收益集中度'], persistence: ['PersistenceStudy', '强势股持续性与衰竭风险'], rotation: ['RotationStudy', '主线退潮与强势股回调'], restart: ['RestartStudy', '主线分歧与二次启动'], precursor: ['PrecursorStudy', '主线修复的早期识别与启动前兆'], relay: ['RelayStudy', '主线内部的资金接力与领涨股切换'], horizon: ['HorizonStudy', '主线趋势的持有周期、动态退出与资金机会成本'], capture: ['CaptureStudy', '主线趋势的收益集中度、关键持有日与大行情捕获能力'], rebound: ['ReboundStudy', '主线潜伏、震荡蓄势与二次加速'], patience: ['PatienceStudy', '主线等待时间、时间止损与资金效率'], competition: ['CompetitionStudy', '主线之间的资金竞争与机会选择'] }
if (!Object.hasOwn(pages, kind)) throw new Error('Unknown research report')
const [component, title] = pages[kind]
let supplement = ''
if (evidence) {
  const info = await lstat(evidence)
  if (kind !== 'costs' || !info.isFile() || !info.size || info.size > 32000000) throw new Error('Invalid evidence')
  const content = await readFile(evidence)
  const identity = createHash('sha256').update(content).digest('hex')
  if (basename(evidence) !== 'observer-' + identity + '.json') throw new Error('Invalid evidence checksum')
  supplement = '<script type="application/octet-stream" id="evidence" data-name="'+basename(evidence)+'">'+content.toString('base64')+'</script>'
}
if (!input || !output?.endsWith('.html')) {
  throw new Error(`Usage: npm run export:${kind} -- ${kind}-<sha256>.json.gz report.html`)
}
const meta = await lstat(input)
if (!meta.isFile() || !meta.size || meta.size > 32000000) throw new Error('Invalid report size or type')
const compressed = await readFile(input)
const digest = createHash('sha256').update(compressed).digest('hex')
if (basename(input) !== kind + '-' + digest + '.json.gz') throw new Error('Invalid report checksum')
const result = await build({
  configFile: false, plugins: [vue()], publicDir: false,
  resolve: { alias: { 'local-viewer': fileURLToPath(new URL(`../src/views/research/${component}.vue`, import.meta.url)) } },
  define: { 'process.env.NODE_ENV': JSON.stringify('production') },
  build: {
    write: false, cssCodeSplit: false, minify: 'esbuild',
    lib: { entry: fileURLToPath(new URL('./research-entry.js', import.meta.url)), formats: ['iife'], name: 'Research' },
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
  `<title>${title} · C13 历史模拟</title>`,
  '<style>body{margin:0;padding:clamp(12px,3vw,36px);background:#f5f8fa}'+css+'</style></head>',
  '<body><div id="app">正在核验本地研究文件，请使用支持 JavaScript 的新版浏览器。</div>',
  '<script type="application/octet-stream" id="statement" data-name="'+basename(input)+'">'+compressed.toString('base64')+'</script>',
  supplement, '<script>'+js+'</script></body></html>',
].join('\n')
await writeFile(output, page, { mode: 0o600, flag: 'wx' })
console.log('Exported offline research report (' + digest.slice(0, 12) + ').')
