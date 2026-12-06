// Renders saved command output (text files) as terminal screenshots for the report.
//   PLAYWRIGHT_DIR=<folder with node_modules/playwright> node scripts/capture_terminal.mjs <out-dir> <title>=<file.txt> ...
// Each text file is exactly what the command printed; lines starting with "$ " are shown as prompts.
import { createRequire } from 'node:module'
import { mkdirSync, readFileSync } from 'node:fs'
import path from 'node:path'

const require = createRequire(path.join(process.env.PLAYWRIGHT_DIR ?? process.cwd(), 'noop.js'))
const { chromium } = require('playwright')
const [outDir, ...pairs] = process.argv.slice(2)
mkdirSync(outDir, { recursive: true })

const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
const colour = (line) => {
  const e = esc(line)
  if (line.startsWith('$ ')) return `<span class="p">${e}</span>`
  if (line.startsWith('== ')) return e
  if (/\b(PASS|successfully rolled out|REACHED|BLOCKED|condition met|deployed tag|Completed)\b/.test(line)) return `<span class="ok">${e}</span>`
  if (/\b(FAIL|error|CrashLoopBackOff|rolling back|bad release)\b/i.test(line)) return `<span class="bad">${e}</span>`
  return e
}

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1180, height: 400 }, deviceScaleFactor: 2 })
for (const pair of pairs) {
  const [title, file] = pair.split('=')
  const body = readFileSync(file, 'utf8').replace(/\r/g, '').trimEnd().split('\n').map(colour).join('\n')
  await page.setContent(`<!doctype html><meta charset="utf-8"><style>
    body{margin:0;background:#fff;font-family:Consolas,"Cascadia Mono",monospace}
    .win{margin:14px;border-radius:8px;overflow:hidden;border:1px solid #2b2f36;width:1120px}
    .bar{background:#2b2f36;color:#c9d1d9;font:12px Segoe UI,sans-serif;padding:7px 12px}
    pre{margin:0;background:#0d1117;color:#d0d7de;font-size:12.5px;line-height:1.45;padding:12px 16px;white-space:pre-wrap;word-break:break-word}
    .p{color:#79c0ff}.ok{color:#56d364}.bad{color:#ff7b72}</style>
    <div class="win"><div class="bar">${esc(title)}</div><pre>${body}</pre></div>`)
  const win = await page.$('.win')
  const name = path.basename(file).replace(/\.txt$/, '.png')
  await win.screenshot({ path: path.join(outDir, name) })
  console.log('saved', name)
}
await browser.close()
