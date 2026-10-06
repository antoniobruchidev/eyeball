import { useColorScheme } from 'react-native';

const light = {
  page: '#ffffff',
  card: '#f3f5f7',
  text: '#111418',
  muted: '#5b6470',
  border: '#d9dde3',
  pass: '#1f8a4c',
  fail: '#c0392b',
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
  error: '#ff8a80',
  disabled: '#4a525a',
  onAccent: '#ffffff',
};

export function useColors(): Colors {
  return useColorScheme() === 'dark' ? dark : light;
}
