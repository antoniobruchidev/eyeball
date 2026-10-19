import type { PanelId } from './windows'

/** Which open panels actually render. An open Preview stays open in the
 * layout while a non-preview task is selected, so it comes back in the same
 * place for the next preview task instead of re-opening at its default. */
export function visiblePanels(
  open: PanelId[],
  ctx: { hasPreview: boolean; terminal: boolean; devices?: boolean; commands?: boolean },
): PanelId[] {
  // Claude's commands and Hidden programs are the owner's, and only with
  // the terminal on: a tester or probe never renders them, even from a
  // layout saved in this browser by the owner.
  const commands = ctx.commands === true
  return open.filter(id =>
    (id !== 'preview' || ctx.hasPreview) && (id !== 'terminal' || ctx.terminal) &&
    (id !== 'devices' || ctx.devices === true) &&
    ((id !== 'commands' && id !== 'hidden') || commands))
}

/** Claude's commands (and its Hidden programs) need the terminal on and the
 * owner's dashboard. The server refuses everyone else anyway; this keeps a
 * tester or probe from seeing a chip that could only ever fail. An older
 * server sends no role and has no commands routes either. */
export function commandsAllowed(config: { terminal?: boolean; role?: string } | null): boolean {
  return config?.terminal === true && config.role === 'owner'
}

/** Something the human asked the note to do while the Verdict window may
 * still be docked. It is held until the window has mounted, because before
 * that there is no note to focus and no panel to adopt into. */
export type NoteIntent = { kind: 'focus' } | { kind: 'adopt'; text: string }

export function applyNoteIntent(
  intent: NoteIntent,
  target: { focus: () => void; adopt: (text: string) => void },
) {
  if (intent.kind === 'focus') target.focus()
  else target.adopt(intent.text)
}
