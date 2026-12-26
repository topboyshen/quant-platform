import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { fileURLToPath } from 'node:url'

const runner = fileURLToPath(new URL('./replay.py', import.meta.url))
const historicalHash = '64a1a9cdf781bc57e66906d38547bdf886270573199f26d3ccb93aefb25f13dd'
const syntheticHash = 'd1f146af825207d9003476f4be18aea8d3ae42ec91713463eb9f00e5af23e698'

function run (mode, input) {
  const result = spawnSync('python3', ['-IBS', runner, mode], {
    input,
    env: { PATH: process.env.PATH },
    timeout: 30000,
    maxBuffer: 8 * 1024 * 1024
  })
  // Do not attach the child's stdout, input or private path to TAP failures.
  if (result.error) throw result.error
  if (result.status !== 0) {
    if (mode === 'capture') throw new Error('Cannot read NNG8_TEST_CAPTURE as a bounded, regular JSON file')
    throw new Error('nnG8 ' + mode + ' failed: ' + result.stderr.toString())
  }
  return result.stdout
}

export function loadSource (capture) {
  const historical = capture !== undefined
  const expectedHash = historical ? historicalHash : syntheticHash
  const raw = historical ? run('capture', capture) : run('synthetic')
  if (createHash('sha256').update(raw).digest('hex') !== expectedHash) {
    throw new Error(historical ? 'NNG8_TEST_CAPTURE SHA-256 mismatch' : 'Synthetic nnG8 fixture SHA-256 mismatch')
  }
  return { raw, expectedHash, kind: historical ? 'historical capture' : 'synthetic legacy bundle' }
}

export function replay (mode, input) {
  return JSON.parse(run(mode, input).toString('utf8'))
}
