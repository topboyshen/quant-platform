/** Pure comparison/format helpers for cross-end event-level Playwright acceptance. */

export function normalizeText(value) {
  return String(value ?? '')
    .replaceAll(String.fromCharCode(160), ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

export function normalizeCells(cells) {
  return cells.map((cell) => normalizeText(cell))
}

/** Compare an actual API/UI value against a fixture oracle subset. */
export function compareExpected(actual, expected, path = '$') {
  const failures = []
  if (Array.isArray(expected)) {
    if (!Array.isArray(actual)) return [`${path}: expected array, got ${actual === null ? 'null' : typeof actual}`]
    if (actual.length !== expected.length) return [`${path}: expected length ${expected.length}, got ${actual.length}`]
    expected.forEach((item, index) => {
      failures.push(...compareExpected(actual[index], item, `${path}[${index}]`))
    })
    return failures
  }
  if (expected !== null && typeof expected === 'object') {
    if (actual === null || typeof actual !== 'object' || Array.isArray(actual)) {
      return [`${path}: expected object, got ${actual === null ? 'null' : Array.isArray(actual) ? 'array' : typeof actual}`]
    }
    for (const [key, expectedValue] of Object.entries(expected)) {
      if (!(key in actual)) {
        failures.push(`${path}.${key}: missing`)
        continue
      }
      if (key.endsWith('_at') && typeof expectedValue === 'string' && typeof actual[key] === 'string') {
        const expectedMs = Date.parse(expectedValue)
        const actualMs = Date.parse(actual[key])
        if (Number.isFinite(expectedMs) && Number.isFinite(actualMs)) {
          if (expectedMs !== actualMs) {
            failures.push(`${path}.${key}: expected ${expectedValue} (${expectedMs}), got ${actual[key]} (${actualMs})`)
          }
          continue
        }
      }
      failures.push(...compareExpected(actual[key], expectedValue, `${path}.${key}`))
    }
    return failures
  }
  if (!Object.is(actual, expected)) failures.push(`${path}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`)
  return failures
}

export function compareApiRows(actualRows, expectedEvents, keyField, pageName) {
  const failures = []
  if (!Array.isArray(actualRows)) return [`${pageName}: API rows is not an array`]
  const expectedKeys = expectedEvents.map((event) => String(event.key))
  const actualKeys = actualRows.map((row) => String(row?.[keyField]))
  if (actualKeys.length !== expectedKeys.length) {
    failures.push(`${pageName}: API row count expected ${expectedKeys.length}, got ${actualKeys.length} (${actualKeys.join(',')})`)
  }
  if (actualKeys.join('|') !== expectedKeys.join('|')) {
    failures.push(`${pageName}: API event order/keys expected [${expectedKeys.join(',')}], got [${actualKeys.join(',')}]`)
  }
  const byKey = new Map()
  for (const row of actualRows) {
    const key = String(row?.[keyField])
    if (byKey.has(key)) failures.push(`${pageName}: duplicate API event key ${key}`)
    byKey.set(key, row)
  }
  for (const event of expectedEvents) {
    const actual = byKey.get(String(event.key))
    if (!actual) {
      failures.push(`${pageName}: API event ${event.key} missing`)
      continue
    }
    for (const problem of compareExpected(actual, event.api, `${pageName}.${event.key}`)) failures.push(problem)
  }
  return failures
}

export function compareUiRows(actualRows, expectedEvents, pageName) {
  const failures = []
  const expectedKeys = expectedEvents.map((event) => String(event.key))
  const actualKeys = actualRows.map((row) => String(row.key))
  if (actualKeys.length !== expectedKeys.length) {
    failures.push(`${pageName}: UI row count expected ${expectedKeys.length}, got ${actualKeys.length} (${actualKeys.join(',')})`)
  }
  if (actualKeys.join('|') !== expectedKeys.join('|')) {
    failures.push(`${pageName}: UI event order/keys expected [${expectedKeys.join(',')}], got [${actualKeys.join(',')}]`)
  }
  const byKey = new Map()
  for (const row of actualRows) {
    if (byKey.has(String(row.key))) failures.push(`${pageName}: duplicate UI event key ${row.key}`)
    byKey.set(String(row.key), row)
  }
  for (const event of expectedEvents) {
    const actual = byKey.get(String(event.key))
    if (!actual) {
      failures.push(`${pageName}: UI event ${event.key} missing`)
      continue
    }
    const expectedCells = normalizeCells(event.ui_cells)
    const actualCells = normalizeCells(actual.cells || [])
    if (actualCells.length !== expectedCells.length) {
      failures.push(`${pageName}.${event.key}: UI cell count expected ${expectedCells.length}, got ${actualCells.length}`)
      continue
    }
    expectedCells.forEach((expectedCell, index) => {
      if (actualCells[index] !== expectedCell) {
        failures.push(
          `${pageName}.${event.key}: cell[${index}] expected ${JSON.stringify(expectedCell)}, got ${JSON.stringify(actualCells[index])}`,
        )
      }
    })
  }
  return failures
}

export function compareHeaders(actualHeaders, expectedHeaders, pageName) {
  const actual = normalizeCells(actualHeaders)
  const expected = normalizeCells(expectedHeaders)
  if (actual.length !== expected.length || actual.some((value, index) => value !== expected[index])) {
    return [`${pageName}: headers expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`]
  }
  return []
}
