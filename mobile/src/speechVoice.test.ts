import { pickVoiceLanguage } from './speechVoice';

describe('pickVoiceLanguage', () => {
  it('returns undefined when the reply names no language', () => {
    expect(pickVoiceLanguage(undefined, [{ language: 'it-IT' }])).toBeUndefined();
  });

  it('prefers the locale the app wants for a language over the first match', () => {
    const voices = [{ language: 'en-GB' }, { language: 'it-IT' }, { language: 'en-US' }];
    expect(pickVoiceLanguage('it', voices)).toBe('it-IT');
    expect(pickVoiceLanguage('en', voices)).toBe('en-US');
  });

  it('falls back to the first voice with that primary tag when the preferred locale is absent', () => {
    expect(pickVoiceLanguage('pt', [{ language: 'pt-BR' }])).toBe('pt-BR');
  });

  it('returns undefined when no voice speaks the language', () => {
    expect(pickVoiceLanguage('de', [{ language: 'en-US' }])).toBeUndefined();
  });

  it('matches Android-style underscore tags and returns the voice language as given', () => {
    expect(pickVoiceLanguage('it', [{ language: 'it_IT' }])).toBe('it_IT');
  });

  it('compares tags case-insensitively', () => {
    expect(pickVoiceLanguage('IT', [{ language: 'it-IT' }])).toBe('it-IT');
  });
});
