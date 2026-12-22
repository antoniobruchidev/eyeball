/** What the server says to a device it does not let in (any more), in words.
 * Loading the page again shows what to do about it. */
const REFUSED: Record<string, string> = {
  device_pending: 'Waiting for the owner to let this device in.',
  device_denied: 'This device is not allowed.',
}

export class AccessError extends Error {}

/** The error for the `detail` of an answer, if that is what it says. */
export const refusalOf = (detail: unknown) =>
  typeof detail === 'string' && Object.hasOwn(REFUSED, detail) ? new AccessError(REFUSED[detail]) : null

/** Whether a message on screen is one of these. */
export const isRefusal = (message: string | null) => message !== null && Object.values(REFUSED).includes(message)
