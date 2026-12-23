import { canSeeFiles } from './files';
import { serverKey } from './servers';
import { useServers } from './ServersContext';

/** Whether the selected server's tree and a check's files may be asked for: only once its role is known to be the owner's.
 * (The queue's own role starts as owner before the config is read, which is too early to ask an owner-only route.) */
export function useCanSeeFiles(): boolean {
  const { selected, roles } = useServers();
  const role = selected ? roles[serverKey(selected)] : undefined;
  return role !== undefined && canSeeFiles(role);
}
