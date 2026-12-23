import type { Phase } from './replyPlayer';
import type { VoiceState } from './voiceState';

/** Whether the page of Claude holds the screen on. A sleeping screen sends the app to
 * the background, which stops a reply mid-sentence and throws a recording
 * away, so it is held while a reply is read or waits on a block, and while
 * a message is recorded or sent. Otherwise the phone sleeps as it normally would. */
export function staysAwake(player: Phase, voice: VoiceState['kind']): boolean {
  return player === 'speaking' || player === 'waiting'
    || voice === 'asking' || voice === 'recording' || voice === 'stopping' || voice === 'sending';
}
