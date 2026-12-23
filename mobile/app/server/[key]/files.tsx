import { Stack, useLocalSearchParams, useRouter } from 'expo-router';
import { useEffect, useMemo, useState } from 'react';
import { FlatList, Pressable, StyleSheet, Text, TextInput, View } from 'react-native';
import { fetchFileTree } from '@/api';
import { ancestorsOf, buildTree, canSeeFiles, CATEGORY_LABEL, fileRoute, filterTree, type TreeNode } from '@/files';
import { FileDot } from '@/FileDot';
import { serverKey, type Server } from '@/servers';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';
import type { FileCategory, FileTree } from '@/types';

const HINT = 'Add one-line summaries for every file: install the filetree plugin and run /filetree:init.';
const LEGEND: FileCategory[] = ['python', 'ts', 'js', 'css', 'html', 'markdown', 'config', 'image', 'other'];

type Row = { node: TreeNode; depth: number };

/** The repo's tracked files as a tree: a colour dot per type, a one-line
 * summary from FILETREE.md, and a mark where the summary may be out of date.
 * `prefix` narrows it to a directory Claude sent; `focus` opens down to one file;
 * `checkout` lists that worktree instead of the main checkout. */
export default function FilesScreen() {
  const colors = useColors();
  const router = useRouter();
  const params = useLocalSearchParams<{ server?: string; prefix?: string; focus?: string; checkout?: string }>();
  const { servers, selected, roles } = useServers();
  const server: Server | null = params.server ? servers.find((s) => serverKey(s) === params.server) ?? null : selected;
  const serverId = server ? serverKey(server) : '';
  // Only the owner has a tree: nothing is asked of a connection whose role is not (yet) known to be the owner's.
  const role = server ? roles[serverKey(server)] : undefined;
  const allowed = role !== undefined && canSeeFiles(role);
  const [tree, setTree] = useState<FileTree | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState('');
  const [prefix, setPrefix] = useState(params.prefix ?? '');
  // The worktree a directory was sent from; "Show all" goes back to the main checkout with the prefix.
  const [checkout, setCheckout] = useState(params.checkout ?? '');
  const [closed, setClosed] = useState<Set<string>>(new Set());
  const focus = params.focus ?? '';

  useEffect(() => {
    if (!server || !allowed) return;
    let cancelled = false;
    setTree(null);
    setError(null);
    fetchFileTree(server.conn, checkout || undefined).then(
      (t) => { if (!cancelled) setTree(t); },
      (e) => { if (!cancelled) setError(e instanceof Error ? e.message : String(e)); },
    );
    return () => { cancelled = true; };
  }, [server, allowed, checkout]);

  // For a focused file, every directory but its ancestors starts closed.
  useEffect(() => {
    if (!tree || !focus) return;
    const open = new Set(ancestorsOf(focus));
    const dirs = new Set<string>();
    for (const f of tree.files) for (const a of ancestorsOf(f.path)) if (!open.has(a)) dirs.add(a);
    setClosed(dirs);
  }, [tree, focus]);

  const nodes = useMemo(() => {
    if (!tree) return [];
    const under = prefix ? prefix.replace(/\/+$/, '') + '/' : '';
    return buildTree(tree.files.filter((f) => f.path.startsWith(under)));
  }, [tree, prefix]);
  const rows = useMemo(() => {
    const out: Row[] = [];
    const walk = (list: TreeNode[], depth: number) => {
      for (const n of list) {
        out.push({ node: n, depth });
        // A filter shows every match, whatever was collapsed.
        if (n.dir && (query !== '' || !closed.has(n.path))) walk(n.children, depth + 1);
      }
    };
    walk(filterTree(nodes, query), 0);
    return out;
  }, [nodes, query, closed]);

  const toggle = (path: string) =>
    setClosed((c) => {
      const next = new Set(c);
      if (!next.delete(path)) next.add(path);
      return next;
    });

  if (!server) return <Text style={[styles.note, { color: colors.error }]}>{params.server ? 'Server not found.' : 'No server connected.'}</Text>;
  if (role === undefined) return <Text style={[styles.note, { color: colors.muted }]}>Loading…</Text>;
  if (!allowed) return <Text style={[styles.note, { color: colors.muted }]}>Files are for the owner.</Text>;

  const header = (
    <View style={styles.head}>
      <TextInput
        style={[styles.filter, { color: colors.text, borderColor: colors.border, backgroundColor: colors.card }]}
        value={query}
        onChangeText={setQuery}
        placeholder="Filter files"
        placeholderTextColor={colors.disabled}
        accessibilityLabel="Filter files"
        autoCapitalize="none"
        autoCorrect={false}
      />
      {prefix !== '' && (
        <Text style={[styles.meta, { color: colors.muted }]}>
          Showing {prefix}{' '}
          <Text onPress={() => { setPrefix(''); setCheckout(''); }} accessibilityRole="button" style={{ color: colors.text, textDecorationLine: 'underline' }}>Show all</Text>
        </Text>
      )}
      {tree && !tree.manifest && <Text style={[styles.meta, { color: colors.muted }]}>{HINT}</Text>}
      {error && <Text style={[styles.meta, { color: colors.error }]}>{error}</Text>}
      {!tree && !error && <Text style={[styles.meta, { color: colors.muted }]}>Loading…</Text>}
    </View>
  );

  const legend = (
    <View style={styles.legend}>
      {LEGEND.map((c) => (
        <View key={c} style={styles.legendItem}>
          <FileDot category={c} />
          <Text style={[styles.meta, { color: colors.muted }]}>{c === 'image' ? 'Image / audio / video' : CATEGORY_LABEL[c]}</Text>
        </View>
      ))}
      <View style={styles.legendItem}>
        <FileDot category="other" test />
        <Text style={[styles.meta, { color: colors.muted }]}>Test</Text>
      </View>
    </View>
  );

  return (
    <>
      <Stack.Screen options={{ title: 'Files' }} />
      <FlatList
        data={rows}
        keyExtractor={(r) => r.node.path}
        ListHeaderComponent={header}
        ListFooterComponent={legend}
        keyboardShouldPersistTaps="handled"
        renderItem={({ item: { node, depth } }) => {
          const pad = { paddingLeft: 12 + depth * 16 };
          if (node.dir) {
            const isOpen = query !== '' || !closed.has(node.path);
            return (
              <Pressable onPress={() => toggle(node.path)} accessibilityRole="button" accessibilityState={{ expanded: isOpen }} style={[styles.row, pad]}>
                <Text style={{ color: colors.muted }}>{isOpen ? '▾' : '▸'}</Text>
                <Text style={{ color: colors.text, fontSize: 15 }}>{node.name}</Text>
              </Pressable>
            );
          }
          const f = node.file;
          return (
            <Pressable
              onPress={() => router.push(fileRoute(serverId, node.path, tree?.checkout ?? (checkout || null)) as never)}
              accessibilityRole="button"
              style={[styles.row, pad, node.path === focus && { backgroundColor: colors.card }]}
            >
              <FileDot category={f.category} test={f.test} />
              <View style={styles.text}>
                <Text style={{ color: colors.text, fontSize: 15 }}>{node.name}</Text>
                {f.summary ? <Text style={[styles.meta, { color: colors.muted }]} numberOfLines={2}>{f.summary}</Text> : null}
                {f.summary && f.stale ? <Text style={[styles.meta, { color: colors.muted }]}>summary may be stale</Text> : null}
              </View>
            </Pressable>
          );
        }}
      />
    </>
  );
}

const styles = StyleSheet.create({
  note: { padding: 16, fontSize: 15 },
  head: { padding: 12, gap: 8 },
  filter: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 12, paddingVertical: 8, fontSize: 16 },
  meta: { fontSize: 12 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 8, minHeight: 44, paddingRight: 12 },
  text: { flex: 1 },
  legend: { flexDirection: 'row', flexWrap: 'wrap', gap: 12, padding: 12 },
  legendItem: { flexDirection: 'row', alignItems: 'center', gap: 6 },
});
