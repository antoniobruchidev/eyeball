import { parseTable } from './table'

describe('parseTable', () => {
  it('splits a markdown table into a header and rows of plain cell text', () => {
    expect(parseTable('| Phone | Status |\n|---|:---:|\n| **Pixel** | `ok` |\n| iPhone | down |')).toEqual({
      header: ['Phone', 'Status'],
      align: ['left', 'center'],
      rows: [['Pixel', 'ok'], ['iPhone', 'down']],
    })
  })

  it('pads a short row so every row has a cell per column', () => {
    expect(parseTable('| a | b |\n|---|---|\n| 1 |')?.rows).toEqual([['1', '']])
  })

  it('returns null for text that is not a table, so the caller shows it raw', () => {
    expect(parseTable('just | some | pipes')).toBeNull()
  })
})
