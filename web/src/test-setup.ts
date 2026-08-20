import { afterEach } from 'vitest'
import { cleanup } from '@testing-library/react'

// Testing Library's automatic post-test unmount relies on detecting a
// global `afterEach` from the test framework. Vitest only exposes one when
// `test.globals` is on, which this project deliberately leaves off (every
// other test file imports `describe`/`it`/`expect` explicitly) — so without
// this, DOM from one test in a file leaks into the next and duplicate-text
// queries (`getByText`) start finding more than one match.
afterEach(() => { cleanup() })
