/** What Set up did, with what it left alone first: that needs a person. */
export function SetUpActions({ actions, label = 'What Set up did' }: { actions: string[]; label?: string }) {
  const skipped = (action: string) => action.startsWith('SKIPPED')
  const ordered = [...actions.filter(skipped), ...actions.filter(a => !skipped(a))]
  return (
    <ul className="setup-actions" aria-label={label}>
      {/* By place: the same line can come twice, and the list never changes. */}
      {ordered.map((action, at) => (
        <li key={at} className={skipped(action) ? 'setup-skipped' : undefined}>{action}</li>
      ))}
    </ul>
  )
}
