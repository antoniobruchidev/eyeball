import { pickKey } from './roles';

describe('pickKey', () => {
  it('is stable per server and safe for SecureStore', () => {
    const a = pickKey({ host: '10.0.0.2', port: 7317, token: 'x' });
    expect(a).toBe(pickKey({ host: '10.0.0.2', port: 7317, token: 'other' }));
    expect(a).not.toBe(pickKey({ host: '10.0.0.3', port: 7317, token: 'x' }));
    expect(a).toMatch(/^eyeball\.rolePick\.[0-9a-f]+$/);
  });
});
