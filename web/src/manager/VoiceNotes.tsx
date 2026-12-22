import type { MachineSettings } from './types'

/** What voice still needs on this machine. */
export function VoiceNotes({ service, voice, terminal }: {
  service: MachineSettings['voice_service']
  voice: boolean
  terminal: boolean
}) {
  return (
    <>
      {service === 'not_set_up' && (
        <p className="settings-note">
          Voice needs the transcribe service. Run <code>eyeball voice-setup</code> on this machine.
        </p>
      )}
      {service === 'invalid' && (
        <p className="settings-note">
          The settings of the transcribe service cannot be used. Run <code>eyeball voice-setup</code> on
          this machine again.
        </p>
      )}
      {voice && !terminal && <p className="settings-note">Voice needs the terminal.</p>}
    </>
  )
}
