/** The way to the machine's repo manager, while one is running. It answers on
 * the host name and scheme this page was opened with, on its own port. */
export function AllReposLink({ port, page = window.location }: {
  port: number | null | undefined
  page?: Pick<Location, 'protocol' | 'hostname'>
}) {
  if (!port) return null
  // `hostname` keeps the brackets of an IPv6 address.
  return <a className="docs-chip" href={`${page.protocol}//${page.hostname}:${port}/`}>All repos</a>
}
