/** The way to the machine's repo manager, while one is running. It answers on
 * the host name this page was opened with, on its own port, and may have a
 * certificate where this repo has none. */
export function AllReposLink({ port, scheme, page = window.location }: {
  port: number | null | undefined
  /** Without it, as this page. */
  scheme?: 'http' | 'https' | null
  page?: Pick<Location, 'protocol' | 'hostname'>
}) {
  if (!port) return null
  // `hostname` keeps the brackets of an IPv6 address.
  return <a className="docs-chip" href={`${scheme ? `${scheme}:` : page.protocol}//${page.hostname}:${port}/`}>All repos</a>
}
