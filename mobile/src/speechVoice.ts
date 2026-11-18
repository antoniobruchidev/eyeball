/** The locale the app speaks a reply's language in when the device has several voices for it. */
export const PREFERRED_LOCALE: Record<string, string> = {
  en: 'en-US', it: 'it-IT', es: 'es-ES', fr: 'fr-FR', de: 'de-DE', pt: 'pt-PT',
};

/** The two-letter language of a BCP-47-ish tag: `it-IT` and `it_IT` are both `it`. */
const primaryTag = (tag: string) => tag.split(/[-_]/)[0].toLowerCase();

/** The language of the installed voice to speak `tag` with, or undefined when
 * there is no tag or no voice for it. The preferred locale wins over the
 * first matching voice. */
export function pickVoiceLanguage(
  tag: string | undefined,
  voices: { language: string }[],
): string | undefined {
  if (!tag) return undefined;
  const primary = primaryTag(tag);
  const matches = voices.filter((v) => primaryTag(v.language) === primary);
  if (matches.length === 0) return undefined;
  const preferred = PREFERRED_LOCALE[primary]?.toLowerCase();
  const exact = matches.find((v) => v.language.replace('_', '-').toLowerCase() === preferred);
  return (exact ?? matches[0]).language;
}
