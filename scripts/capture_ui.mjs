// Walks the real UI against a running system and saves report screenshots.
//   PLAYWRIGHT_DIR=<folder with node_modules/playwright> node scripts/capture_ui.mjs [base-url] [out-dir]
// Flows: sign-up, profile, Validate (question, card, challenge, what-if v2),
// thin idea (approval prompt, INSUFFICIENT EVIDENCE), Discover, compare, Ops, dark and mobile views.
import { createRequire } from 'node:module'
import { mkdirSync } from 'node:fs'
import path from 'node:path'

const require = createRequire(path.join(process.env.PLAYWRIGHT_DIR ?? process.cwd(), 'noop.js'))
const { chromium } = require('playwright')
const BASE = process.argv[2] ?? 'http://localhost:5173'
const OUT = process.argv[3] ?? 'docs/screenshots/ui'
mkdirSync(OUT, { recursive: true })

const browser = await chromium.launch()
const page = await browser.newPage({ viewport: { width: 1360, height: 900 }, deviceScaleFactor: 1 })
page.setDefaultTimeout(240_000)
const shot = async (name, full = true) => {
  await page.waitForTimeout(700)
  await page.screenshot({ path: `${OUT}/${name}.png`, fullPage: full })
  console.log('saved', name)
}
const tab = (name) => page.getByRole('navigation', { name: 'Main' }).getByRole('button', { name })

async function waitForCardOrPrompt() {
  await page.waitForFunction(() =>
    document.querySelector('[aria-label="Verdict card"]') ||
    document.querySelector('[aria-label="Clarifying question"]') ||
    document.querySelector('[aria-label="Approve expensive step"]') ||
    document.querySelector('[role="alert"]'))
}

// 1. sign-up
await page.goto(BASE, { waitUntil: 'load' })
await shot('01-sign-in', false)
await page.getByRole('button', { name: /Create an account/ }).click()
await page.getByLabel('Email').fill(`demo-${Date.now()}@example.com`)
await page.getByLabel('Password').fill('demo-password-123')
await page.getByRole('button', { name: 'Create account' }).click()

// 2. profile
await page.getByRole('form', { name: 'Profile' }).waitFor()
const chip = async (placeholder, values) => {
  for (const v of values) {
    await page.getByPlaceholder(placeholder).fill(v)
    await page.getByPlaceholder(placeholder).press('Enter')
  }
}
await chip(/python, react/, ['python', 'react', 'sql'])
await chip(/kubernetes, llm/, ['kubernetes', 'llm'])
await chip(/education, fintech/, ['fintech', 'education'])
await page.getByLabel('Team size').fill('2')
await page.getByRole('button', { name: 'Save profile' }).click()
await page.getByRole('status').waitFor()
await shot('02-profile')

// 3. Validate an idea, answering any clarifying question
await tab('Validate').click()
await page.getByLabel('Title').fill('Offline invoice tracker for freelancers')
await page.getByLabel('One line').fill('Track unpaid invoices offline and send polite payment reminders automatically')
await page.getByLabel('Problem it solves').fill('Freelancers lose track of unpaid invoices and chase late payments by hand')
await page.getByLabel('First customer').fill('freelancers')
await page.getByLabel(/Core features/).fill('Offline invoice list\nAutomatic payment reminders\nCSV export')
await page.getByRole('button', { name: 'Get a verdict' }).click()
for (let i = 0; i < 4; i++) {
  await waitForCardOrPrompt()
  const q = page.getByRole('dialog', { name: 'Clarifying question' })
  if (await q.count()) {
    await shot(`03-question-${i + 1}`)
    await q.getByRole('button').first().click()
    await page.waitForTimeout(1500)
    continue
  }
  const a = page.getByRole('dialog', { name: 'Approve expensive step' })
  if (await a.count()) {
    await shot('03-approval-validate')
    await a.getByRole('button', { name: /Decline/ }).click()
    await page.waitForTimeout(1500)
    continue
  }
  break
}
await page.getByRole('article', { name: 'Verdict card' }).waitFor()
await shot('04-verdict-card')

// 4. challenge a claim
const challenge = page.getByRole('button', { name: 'Challenge' }).first()
await challenge.click()
await page.getByText(/^(Defended|Removed):/).first().waitFor()
await shot('05-challenge')

// 5. what would make this GO -> version 2
const apply = page.getByRole('button', { name: /Apply → version/ }).first()
if (await apply.count()) {
  await apply.click()
  await page.getByText(/Version 1 was/).waitFor()
  await shot('06-whatif-version-2')
}

// 6. thin idea: approval prompt, then INSUFFICIENT EVIDENCE
await tab('Validate').click()
await tab('History & compare').click()
await tab('Validate').click()
await page.getByLabel('Title').fill('Pigeon racing loft manager')
await page.getByLabel('One line').fill('Tracks racing pigeons, races and loft hygiene for pigeon fanciers')
await page.getByLabel('First customer').fill('pigeon fanciers')
await page.getByLabel('Ask me clarifying questions').uncheck()
await page.getByRole('button', { name: 'Get a verdict' }).click()
await waitForCardOrPrompt()
const approval = page.getByRole('dialog', { name: 'Approve expensive step' })
if (await approval.count()) {
  await shot('07-approval-prompt')
  await approval.getByRole('button', { name: /Decline/ }).click()
}
await page.getByRole('article', { name: 'Verdict card' }).waitFor()
await shot('08-insufficient-evidence')

// 7. Discover
await tab('Discover').click()
await page.getByLabel(/A niche or wish/).fill('tools for freelancers and students')
await page.getByRole('spinbutton', { name: 'Ideas' }).fill('3')
await page.getByRole('form', { name: 'Discover ideas' }).getByRole('button', { name: 'Discover' }).click()
await page.getByRole('region', { name: 'Ranked ideas' }).waitFor({ timeout: 600_000 })
await shot('09-discover-results')
await page.getByRole('button', { name: 'Verdict card' }).first().click()
await shot('10-discover-card')

// 8. history and compare
await tab('History & compare').click()
await page.getByRole('region', { name: 'History' }).locator('table').waitFor()
const boxes = page.getByRole('checkbox')
await boxes.nth(0).check()
await boxes.nth(1).check()
await page.getByRole('button', { name: /Compare selected/ }).click()
await page.getByRole('region', { name: 'Comparison' }).waitFor()
await shot('11-compare')

// 9. ops
await tab('Ops').click()
await page.getByRole('region', { name: 'Latency per agent' }).waitFor()
await shot('12-ops')

// 10. dark mode and a phone-sized view of the verdict card
await page.getByRole('button', { name: 'Toggle theme' }).click()
await tab('History & compare').click()
await page.getByRole('button', { name: 'Open' }).first().click()
await page.getByRole('article', { name: 'Verdict card' }).waitFor()
await shot('13-verdict-dark')
await page.getByRole('button', { name: 'Toggle theme' }).click()
await page.setViewportSize({ width: 390, height: 844 })
await shot('14-verdict-mobile')
await browser.close()
