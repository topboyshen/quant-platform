// Local-only archive. A name digest detects corruption, not the identity of the sender.
export async function archive(file: File, prefix: 'personal' | 'sources' | 'costs' | 'trend' | 'industry' | 'leaders' | 'persistence' | 'rotation' | 'restart' | 'precursor' | 'relay' | 'horizon' | 'capture' | 'rebound' | 'patience' | 'competition') {
  function check(ok: boolean) {
    if (!ok) throw new Error('文件摘要或大小不符合要求。')
  }
  check(file.size > 0 && file.size <= 32000000)
  const input = await file.arrayBuffer()
  const sha = await crypto.subtle.digest('SHA-256', input)
  const hex = Array.from(new Uint8Array(sha), x => x.toString(16).padStart(2, '0')).join('')
  check(file.name === prefix + '-' + hex + '.json.gz')
  const reader = new Blob([input]).stream().pipeThrough(new DecompressionStream('gzip')).getReader()
  const parts: Uint8Array[] = []
  let length = 0
  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      length += value.byteLength
      check(length <= 96000000)
      parts.push(value)
    }
  } finally {
    await reader.cancel()
  }
  const raw = await new Blob(parts).text()
  return JSON.parse(raw)
}
