import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const frontendRoot = path.resolve(here, '../..')
const backendRoot = path.resolve(frontendRoot, '../../execution/quantdinger')

const template = fs.readFileSync(
  path.join(frontendRoot, 'deploy/nginx-docker.conf.template'),
  'utf8'
).replace(/#.*$/gm, '')
const api = template.match(/^\s*location\s+(\^~\s+)?\/api\/\s*\{([\s\S]*?)^\s*\}/m)

test('Docker Nginx re-resolves a recreated backend and preserves the request URI', () => {
  assert.ok(api, 'missing /api/ location')
  assert.match(template, /resolver\s+127\.0\.0\.11\s+valid=10s\s+ipv6=off;/)
  assert.match(api[2], /set\s+\$backend_url\s+\$\{BACKEND_URL\};/)
  assert.match(api[2], /proxy_pass\s+\$backend_url\$request_uri;/)
  assert.doesNotMatch(template, /proxy_pass\s+\$\{BACKEND_URL\}\/api\//)
})

test('API URLs ending in static file extensions still reach the backend', () => {
  assert.equal(api?.[1]?.trim(), '^~', 'API prefix must take precedence over static asset regexes')
})

for (const composeFile of ['docker-compose.yml', 'docker-compose.ghcr.yml']) {
  test(`${composeFile} checks the frontend API proxy`, () => {
    const compose = fs.readFileSync(path.join(backendRoot, composeFile), 'utf8')
    // Stay inside this service. A backend probe or a commented example
    // elsewhere in the compose file must not satisfy the frontend check.
    const frontend = compose.split(/\n  frontend:[ \t]*\r?\n/, 2)[1]
      ?.split(/\n(?=\S|  \S)/, 1)[0].replace(/^\s*#.*$/gm, '')

    assert.ok(frontend, 'frontend service must exist')
    const probe = frontend.match(/^    healthcheck:\s*\n      test:\s*(\[.+\])/m)
    assert.ok(probe, 'frontend healthcheck must have an explicit command')
    assert.deepEqual(JSON.parse(probe[1]), ['CMD', 'curl', '-f', 'http://localhost/api/health'])
    assert.doesNotMatch(frontend, /healthcheck:[\s\S]*http:\/\/localhost\/health/)
  })
}
