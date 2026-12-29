/** What stopping a repo does to its terminals and chats; null: nobody could count them. */
export function sessionsWarning(sessions: number | null): string {
  const end = 'will end, including any Claude session'
  if (sessions === null) return `Open terminal sessions and chats could not be counted. Any that are open ${end}.`
  return `${sessions} open terminal ${sessions === 1 ? 'session or chat' : 'sessions or chats'} ${end}.`
}
