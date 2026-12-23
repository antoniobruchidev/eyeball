import { useColorScheme } from 'react-native';

const light = {
  page: '#ffffff',
  card: '#f3f5f7',
  text: '#111418',
  muted: '#5b6470',
  border: '#d9dde3',
  /** These two lie under white text; words on the page itself take `error`. */
  pass: '#1d8247',
  fail: '#c0392b',
  /** Under way. */
  wait: '#9a5b00',
  error: '#b3261e',
  disabled: '#9aa3ad',
  onAccent: '#ffffff',
};

export type Colors = typeof light;

const dark: Colors = {
  page: '#0f1215',
  card: '#1a1f24',
  text: '#e8ebee',
  muted: '#9aa3ad',
  border: '#2c333a',
  pass: '#23854f',
  fail: '#cf4638',
  wait: '#e0a449',
  error: '#ff8a80',
  disabled: '#4a525a',
  onAccent: '#ffffff',
};

/** File-type dot colours, the web --ft-* tokens; the same in both schemes. */
export const FILE_COLORS = {
  python: '#6fa8dc',
  ts: '#4fc1c9',
  js: '#e3c565',
  css: '#d987b5',
  html: '#e08a4f',
  markdown: '#9cc58a',
  config: '#b48ead',
  media: '#e06c9f',
  other: '#6b6b76',
} as const;

export const schemes = { light, dark };

export function useColors(): Colors {
  return useColorScheme() === 'dark' ? dark : light;
}
