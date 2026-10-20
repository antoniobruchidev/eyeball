import { useRouter } from 'expo-router';
import { useEffect, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { fetchTaskFiles } from './api';
import { FileDot } from './FileDot';
import { serverKey } from './servers';
import { useServers } from './ServersContext';
import { useColors } from './theme';
import type { Connection, TaskFiles as TaskFilesData } from './types';

/** The files behind a check: the ones its task declared, and the ones its
 * commit changed without declaring. Owner only: the caller renders it for no one else. */
export function TaskFiles({ conn, taskId }: { conn: Connection; taskId: number }) {
  const colors = useColors();
  const router = useRouter();
  const { selected } = useServers();
  const [data, setData] = useState<TaskFilesData | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setFailed(false);
    fetchTaskFiles(conn, taskId).then(
      (d) => { if (!cancelled) setData(d); },
      () => { if (!cancelled) setFailed(true); },
    );
    return () => { cancelled = true; };
  }, [conn, taskId]);

  if (failed) return <Text style={[styles.note, { color: colors.muted }]}>Could not load this check's files.</Text>;
  if (!data || data.files.length === 0) return null;

  const open = (path: string) => {
    const server = selected ? `server=${encodeURIComponent(serverKey(selected))}&` : '';
    router.push(`/file?${server}path=${encodeURIComponent(path)}&checkout=${encodeURIComponent(data.checkout)}` as never);
  };

  return (
    <View style={styles.box}>
      <Text style={[styles.label, { color: colors.muted }]}>files</Text>
      {data.files.map((f) => {
        const inner = (
          <>
            <FileDot category={f.category} test={f.test} />
            <View style={styles.text}>
              <Text style={{ color: colors.text, fontSize: 14 }}>{f.path}</Text>
              {!f.declared && <Text style={[styles.chip, { color: colors.muted }]}>in the commit, not declared</Text>}
              {!f.openable && f.reason && <Text style={[styles.chip, { color: colors.muted }]}>{f.reason}</Text>}
            </View>
          </>
        );
        return f.openable ? (
          <Pressable key={f.path} onPress={() => open(f.path)} accessibilityRole="button" style={styles.row}>{inner}</Pressable>
        ) : (
          <View key={f.path} style={[styles.row, { opacity: 0.5 }]}>{inner}</View>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  box: { gap: 2 },
  label: { fontSize: 12, textTransform: 'uppercase' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10, minHeight: 44 },
  text: { flex: 1 },
  chip: { fontSize: 12 },
  note: { fontSize: 13 },
});
