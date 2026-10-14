import type { Task } from './types';

/** What the check pane offers for opening the app under test: the URL to
 * open, a reason it cannot be opened from this phone, or nothing at all. */
export type OpenLink = { url: string } | { reason: string } | null;

const LOOPBACK = new Set(['localhost', '127.0.0.1', '[::1]', '::1']);

/** The same address the web dashboard's Open ↗ uses for a route task:
 * the project's base_url plus the task's path. */
export function openLink(task: Task, appUrl: string): OpenLink {
  if ((task.previews?.length ?? 0) > 0) {
    return { reason: 'Hosted preview: open it from the dashboard on a computer.' };
  }
  const host = /^https?:\/\/(\[[^\]]+\]|[^/:?#]+)/i.exec(appUrl)?.[1];
  if (!host || !task.path.startsWith('/')) return null;
  if (LOOPBACK.has(host.toLowerCase())) {
    return {
      reason:
        `The app URL is ${appUrl}, which on this phone means the phone itself. ` +
        'Set "base_url" in .eyeball/config.json to an address the phone can reach.',
    };
  }
  return { url: appUrl.replace(/\/+$/, '') + task.path };
}
