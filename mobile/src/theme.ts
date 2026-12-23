import { useColorScheme } from 'react-native';

const light = {
  page: '#ffffff',
  card: '#f3f5f7',
  text: '#111418',
  muted: '#5b6470',
  border: '#d9dde3',
  pass: '#1f8a4c',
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
  pass: '#2ea164',
  fail: '#e05545',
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

export function useColors(): Colors {
  return useColorScheme() === 'dark' ? dark : light;
}
