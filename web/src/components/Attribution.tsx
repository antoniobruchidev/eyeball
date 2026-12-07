/** The author attribution the licence requires: LICENSE-ADDITIONAL-TERMS.md
 * (an AGPL section 7(b) term) says every copy with a UI shows this line as
 * a working link, reachable from the main view. It sits in the header, which
 * every layout keeps on screen, and wraps onto its own row when narrow.
 * Do not remove or hide it; translating the text is allowed. */
export function Attribution() {
  return (
    <a className="attribution" href="https://antoniobruchi.dev"
       target="_blank" rel="noopener">
      Built on Eyeball by Antonio Bruchi
    </a>
  )
}
