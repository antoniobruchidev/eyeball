import { openLink } from './openLink';
import type { Task } from './types';

const task = (path: string, previews?: unknown[]): Task => ({
  id: 1, title: 't', path, what_to_check: 'w', status: 'pending',
  feature: null, priority: 'normal', previews,
});

describe('openLink', () => {
  it('joins the app URL and the route', () => {
    expect(openLink(task('/orders?tab=open'), 'https://km.example.com/')).toEqual({
      url: 'https://km.example.com/orders?tab=open',
    });
  });

  it('works with a tailnet address and port', () => {
    expect(openLink(task('/cart'), 'http://100.101.102.103:5173')).toEqual({
      url: 'http://100.101.102.103:5173/cart',
    });
  });

  it('explains instead of linking when the app URL is loopback', () => {
    for (const base of ['http://localhost:3000', 'http://127.0.0.1:5173', 'http://[::1]:80']) {
      const link = openLink(task('/'), base);
      expect(link && 'reason' in link && link.reason).toContain(base);
    }
  });

  it('offers no route link for a hosted preview', () => {
    expect(openLink(task('/(hosted preview)', [{ version: 1 }]), 'https://km.example.com')).toEqual({
      reason: 'Hosted preview: open it from the dashboard on a computer.',
    });
  });

  it('gives nothing when the app URL is missing or not http(s)', () => {
    expect(openLink(task('/'), '')).toBeNull();
    expect(openLink(task('/'), 'javascript:alert(1)')).toBeNull();
  });
});
