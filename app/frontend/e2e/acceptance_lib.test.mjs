import assert from 'node:assert/strict'
import test from 'node:test'
import {
  compareApiRows,
  compareExpected,
  compareHeaders,
  compareUiRows,
  normalizeText,
} from './acceptance_lib.mjs'

test('normalizeText collapses non-breaking and ordinary whitespace', () => {
  assert.equal(normalizeText('  入场依据冲突\n\n入场开盘价 1日 1.0  '), '入场依据冲突 入场开盘价 1日 1.0')
})

test('compareExpected allows extra server fields and reports precise nested diffs', () => {
  assert.deepEqual(compareExpected({ a: 1, extra: true, nested: { b: [1, 2] } }, { a: 1, nested: { b: [1, 2] } }), [])
  assert.deepEqual(compareExpected({ a: 2 }, { a: 1 }), ['$.a: expected 1, got 2'])
  assert.match(compareExpected({ nested: { b: [1, 3] } }, { nested: { b: [1, 2] } })[0], /nested\.b\[1\]/)
  assert.match(compareExpected({ a: false }, { a: 0 })[0], /expected 0, got false/)
  assert.match(compareExpected([1], [1, 2])[0], /expected length 2, got 1/)
  assert.deepEqual(
    compareExpected({ started_at: '2025-05-06T15:00:00+08:00' }, { started_at: '2025-05-06T07:00:00+00:00' }),
    [],
  )
  assert.match(
    compareExpected({ started_at: '2025-05-06T15:00:01+08:00' }, { started_at: '2025-05-06T07:00:00+00:00' })[0],
    /started_at/,
  )
})

test('compareApiRows enforces exact event order, uniqueness and per-event fields', () => {
  const expected = [
    { key: '2', api: { id: 2, value: 0.25 } },
    { key: '1', api: { id: 1, value: null } },
  ]
  assert.deepEqual(compareApiRows([{ id: 2, value: 0.25, extra: 1 }, { id: 1, value: null }], expected, 'id', 'page'), [])
  const missing = compareApiRows([{ id: 2, value: 0.25 }], expected, 'id', 'page')
  assert.ok(missing.some((item) => item.includes('row count expected 2')))
  const swapped = compareApiRows([{ id: 1, value: null }, { id: 2, value: 0.25 }], expected, 'id', 'page')
  assert.ok(swapped.some((item) => item.includes('order/keys')))
  const duplicate = compareApiRows([{ id: 2, value: 0.25 }, { id: 2, value: 0.25 }], expected, 'id', 'page')
  assert.ok(duplicate.some((item) => item.includes('duplicate API event')))
  const field = compareApiRows([{ id: 2, value: 0.5 }, { id: 1, value: null }], expected, 'id', 'page')
  assert.ok(field.some((item) => item.includes('expected 0.25, got 0.5')))
})

test('compareUiRows verifies every rendered cell and catches missing/extra rows', () => {
  const expected = [{ key: '10', ui_cells: ['510300', '1.23%', '一致 · 已成交持有期 1日、3日'] }]
  const good = [{ key: '10', cells: [' 510300 ', '1.23%', '一致 · 已成交持有期 1日、3日'] }]
  assert.deepEqual(compareUiRows(good, expected, 'outcomes'), [])
  const badCell = compareUiRows([{ key: '10', cells: ['510300', '1.20%', 'x'] }], expected, 'outcomes')
  assert.ok(badCell.some((item) => item.includes('cell[1] expected "1.23%"')))
  assert.ok(compareUiRows([], expected, 'outcomes').some((item) => item.includes('UI row count expected 1')))
  assert.ok(compareUiRows([...good, { key: '11', cells: [] }], expected, 'outcomes').some((item) => item.includes('UI row count')))
})

test('compareHeaders requires exact normalized columns', () => {
  assert.deepEqual(compareHeaders(['代码 ', '名称'], ['代码', '名称'], 'table'), [])
  assert.match(compareHeaders(['代码', '错误'], ['代码', '名称'], 'table')[0], /headers expected/)
})
