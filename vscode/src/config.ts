import * as fs from 'fs'
import * as os from 'os'
import * as path from 'path'

const PACKAGE = 'prodproxy'
export const UV_INSTALL = 'https://docs.astral.sh/uv/getting-started/installation/'
export const HOME = 'https://ingaleniranjan365.github.io/prodproxy/'

// uvx on PATH or where uv's installers put it: an editor started from the Dock doesn't see the shell's PATH.
export function findUvx(): string | undefined {
  const home = os.homedir()
  const win = process.platform === 'win32'
  const names = win ? ['uvx.exe'] : ['uvx']
  const dirs = (process.env.PATH ?? '').split(path.delimiter).concat([
    path.join(home, '.local', 'bin'),
    path.join(home, '.cargo', 'bin'),
    '/opt/homebrew/bin',
    '/usr/local/bin',
    '/usr/bin',
    path.join(home, 'AppData', 'Local', 'uv', 'bin'),
  ])
  for (const d of dirs) {
    for (const n of names) {
      const f = path.join(d, n)
      try {
        fs.accessSync(f, fs.constants.X_OK)
        if (fs.statSync(f).isFile()) return f
      } catch {
        // not here
      }
    }
  }
  return undefined
}

export function serverEntry(uvx: string, folder: string) {
  return { command: uvx, args: [PACKAGE, 'mcp'], env: { PRODPROXY_PROJECT_DIR: folder } }
}

// Adds or replaces the "prodproxy" server in an mcp.json-style file, keeping every other server and key.
export function mergeInto(file: string, entry: object): boolean {
  let root: any = {}
  if (fs.existsSync(file)) {
    try {
      root = JSON.parse(fs.readFileSync(file, 'utf8'))
    } catch {
      return false
    }
    if (typeof root !== 'object' || root === null || Array.isArray(root)) return false
  }
  root.mcpServers = { ...(root.mcpServers ?? {}), prodproxy: entry }
  fs.mkdirSync(path.dirname(file), { recursive: true })
  fs.writeFileSync(file, JSON.stringify(root, null, 2) + '\n')
  return true
}
