import type { Connection, Task } from './types';

/** Mirrors web/src/lib/roles.ts — mobile does not import web code. */
export interface PickerRole { name: string; undeclared: boolean }

export function pickerRoles(declared: string[], tasks: Task[]): PickerRole[] {
  const out = declared.map((name) => ({ name, undeclared: false }));
  const known = new Set(declared);
  for (const t of tasks) {
    if (t.role && !known.has(t.role)) {
      known.add(t.role);
      out.push({ name: t.role, undeclared: true });
    }
  }
  return out;
}

/** null is All; a role shows its own checks plus the role-less ones. */
export function visible(tasks: Task[], pick: string | null): Task[] {
  if (pick === null) return tasks;
  return tasks.filter((t) => t.role === pick || t.role == null);
}

export function resolvePick(saved: string | null, roles: PickerRole[]): string | null {
  return saved !== null && roles.some((r) => r.name === saved) ? saved : null;
}

/** One remembered pick per server. SecureStore keys allow only
 * alphanumerics, `.`, `-` and `_`, hence a hash rather than the host. */
export function pickKey(conn: Connection): string {
  let h = 5381;
  for (const ch of `${conn.host}:${conn.port}`) h = ((h * 33) ^ ch.charCodeAt(0)) >>> 0;
  return `eyeball.rolePick.${h.toString(16)}`;
}

export type Tier = 'free' | 'paid';

/** null is All; Free is everything not marked paid. */
export function byTier(tasks: Task[], tier: Tier | null): Task[] {
  if (tier === null) return tasks;
  return tasks.filter((t) => (t.paid === true) === (tier === 'paid'));
}

export function hasPaid(tasks: Task[]): boolean {
  return tasks.some((t) => t.paid === true);
}

/** No paid task listed, no tier filter on screen — so none in effect. */
export function resolveTier(saved: Tier | null, tasks: Task[]): Tier | null {
  return hasPaid(tasks) ? saved : null;
}
