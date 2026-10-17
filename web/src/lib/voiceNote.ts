/** Recording a voice note for the room. The phone plays AAC in MP4 and
 * nothing else, so the browser must be able to produce exactly that: a
 * recording in another format would upload fine and then be unplayable
 * where it matters. */

export const NOTE_TYPE = 'audio/mp4'
/** The server's limit; the recorder stops itself here. */
export const MAX_NOTE_MS = 120_000

export interface NoteEnvironment {
  MediaRecorder?: { isTypeSupported?: (type: string) => boolean }
}

export function canRecord(env: NoteEnvironment): boolean {
  return env.MediaRecorder?.isTypeSupported?.(NOTE_TYPE) === true
}
