// Uses the runner's globals (vitest `globals: true`) instead of importing
// 'vitest' here, so a linked node_modules can never load a second copy.
import * as matchers from '@testing-library/jest-dom/matchers'
import { cleanup } from '@testing-library/react'

expect.extend(matchers)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  localStorage.clear()
})

// jsdom has no matchMedia; animations are skipped when reduced motion is preferred.
window.matchMedia = window.matchMedia || ((query: string) => ({
  matches: true, media: query, onchange: null, addListener: () => {}, removeListener: () => {},
  addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
})) as unknown as typeof window.matchMedia
