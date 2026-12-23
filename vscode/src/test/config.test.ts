import { test } from 'node:test'
import * as assert from 'node:assert'
import * as fs from 'fs'
import * as os from 'os'
import * as path from 'path'
import { findUvx, mergeInto, serverEntry } from '../config'

const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'prodproxy-vscode-'))

test('mergeInto adds prodproxy and keeps the other servers and keys', () => {
  const file = path.join(tmp(), '.mcp.json')
  fs.writeFileSync(file, JSON.stringify({ mcpServers: { other: { command: 'x' } }, keep: 1 }))
  assert.ok(mergeInto(file, serverEntry('/bin/uvx', '/p')))
  const root = JSON.parse(fs.readFileSync(file, 'utf8'))
  assert.deepStrictEqual(root.mcpServers.other, { command: 'x' })
  assert.deepStrictEqual(root.mcpServers.prodproxy, {
    command: '/bin/uvx',
    args: ['prodproxy', 'mcp'],
    env: { PRODPROXY_PROJECT_DIR: '/p' },
  })
  assert.strictEqual(root.keep, 1)
})

test('mergeInto creates the file when it is missing', () => {
  const file = path.join(tmp(), 'sub', '.mcp.json')
  assert.ok(mergeInto(file, serverEntry('uvx', '/p')))
  assert.ok(JSON.parse(fs.readFileSync(file, 'utf8')).mcpServers.prodproxy)
})

test('mergeInto leaves a file that is not JSON alone', () => {
  const file = path.join(tmp(), '.mcp.json')
  fs.writeFileSync(file, '{ not json')
  assert.strictEqual(mergeInto(file, serverEntry('uvx', '/p')), false)
  assert.strictEqual(fs.readFileSync(file, 'utf8'), '{ not json')
})

test('findUvx finds an executable uvx on PATH', () => {
  const dir = tmp()
  const uvx = path.join(dir, process.platform === 'win32' ? 'uvx.exe' : 'uvx')
  fs.writeFileSync(uvx, '#!/bin/sh\n', { mode: 0o755 })
  const old = process.env.PATH
  process.env.PATH = dir
  try {
    assert.strictEqual(findUvx(), uvx)
  } finally {
    process.env.PATH = old
  }
})
