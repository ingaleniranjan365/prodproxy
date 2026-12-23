import * as vscode from 'vscode'
import * as path from 'path'
import { HOME, UV_INSTALL, findUvx, mergeInto, serverEntry } from './config'

let warnedNoUv = false

function warnNoUv() {
  if (warnedNoUv) return
  warnedNoUv = true
  vscode.window
    .showWarningMessage(
      "prodproxy runs with uv, which isn't installed (or isn't where VS Code can find it). Install it, then reload the window.",
      'Install uv'
    )
    .then((choice) => {
      if (choice) vscode.env.openExternal(vscode.Uri.parse(UV_INSTALL))
    })
}

async function setUpClaudeCode() {
  const folders = vscode.workspace.workspaceFolders ?? []
  if (folders.length === 0) {
    vscode.window.showWarningMessage('Open a project folder first, then run prodproxy: Set Up for Claude Code.')
    return
  }
  const uvx = findUvx()
  if (!uvx) {
    warnedNoUv = false
    warnNoUv()
    return
  }
  const written: string[] = []
  const failed: string[] = []
  for (const f of folders) {
    const file = path.join(f.uri.fsPath, '.mcp.json')
    if (mergeInto(file, serverEntry(uvx, f.uri.fsPath))) written.push(`${f.name}/.mcp.json`)
    else failed.push(`${f.name}/.mcp.json`)
  }
  let text = written.length ? `Added prodproxy for Claude Code in ${written.join(', ')}.` : ''
  if (failed.length) text += ` Couldn't read ${failed.join(', ')} as JSON, so it was left alone.`
  const choice = await vscode.window.showInformationMessage(text.trim(), 'How to use it')
  if (choice) vscode.env.openExternal(vscode.Uri.parse(HOME))
}

export function activate(context: vscode.ExtensionContext) {
  const changed = new vscode.EventEmitter<void>()
  const version = context.extension.packageJSON.version as string

  context.subscriptions.push(
    changed,
    vscode.workspace.onDidChangeWorkspaceFolders(() => changed.fire()),
    vscode.lm.registerMcpServerDefinitionProvider('prodproxy', {
      onDidChangeMcpServerDefinitions: changed.event,
      provideMcpServerDefinitions() {
        const folders = vscode.workspace.workspaceFolders ?? []
        if (folders.length === 0) return []
        const uvx = findUvx()
        if (!uvx) {
          warnNoUv()
          return []
        }
        return folders.map((f) => {
          const label = folders.length > 1 ? `prodproxy (${f.name})` : 'prodproxy'
          const e = serverEntry(uvx, f.uri.fsPath)
          const def = new vscode.McpStdioServerDefinition(label, e.command, e.args, e.env, version)
          def.cwd = f.uri
          return def
        })
      },
    }),
    vscode.commands.registerCommand('prodproxy.setUpClaudeCode', setUpClaudeCode),
    vscode.commands.registerCommand('prodproxy.openGuide', () => vscode.env.openExternal(vscode.Uri.parse(HOME)))
  )
}

export function deactivate() {}
