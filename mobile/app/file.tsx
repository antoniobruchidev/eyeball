import { useAudioPlayer, useAudioPlayerStatus } from 'expo-audio';
import { Link, Stack, useLocalSearchParams } from 'expo-router';
import { useVideoPlayer, VideoView } from 'expo-video';
import { useEffect, useMemo, useState } from 'react';
import { Image, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { fetchFile, getInboxItem, listInbox, rawFileSource } from '@/api';
import { CodeView } from '@/CodeView';
import { CATEGORY_LABEL, languageOf } from '@/files';
import { highlightLines } from '@/highlight';
import { ageOf } from '@/inbox';
import { Markdown } from '@/Markdown';
import { serverKey, type Server } from '@/servers';
import { useServers } from '@/ServersContext';
import { useColors } from '@/theme';
import type { Connection, FileContent } from '@/types';

function sizeLabel(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** What to open: a file from the inbox (by item, or the newest one Claude sent) or a path in the repo. */
interface Target { path: string; checkout: string | null; reason: string | null; sentAt: string | null }

async function resolveTarget(
  conn: Connection,
  p: { item?: string; latest?: string; path?: string; checkout?: string },
): Promise<Target> {
  if (p.item) {
    const it = await getInboxItem(conn, p.item);
    if (it.kind !== 'file' || !it.path) throw new Error('that item is not a file');
    return { path: it.path, checkout: it.checkout, reason: it.reason, sentAt: it.created_at };
  }
  if (p.latest) {
    // Newest first, so the first file is the latest one.
    const it = (await listInbox(conn)).find((i) => i.kind === 'file' && i.path);
    if (!it) throw new Error('Claude has not sent a file');
    return { path: it.path!, checkout: it.checkout, reason: it.reason, sentAt: it.created_at };
  }
  if (!p.path) throw new Error('no file given');
  return { path: p.path, checkout: p.checkout || null, reason: null, sentAt: null };
}

/** One repo file, read-only. Text only ever reaches the screen as React text
 * nodes (markdown as React elements), so nothing a file contains can run. */
export default function FileScreen() {
  const colors = useColors();
  const params = useLocalSearchParams<{ server?: string; item?: string; latest?: string; path?: string; checkout?: string }>();
  const { servers, selected } = useServers();
  const server: Server | null = (params.server ? servers.find((s) => serverKey(s) === params.server) : null) ?? selected;
  const [target, setTarget] = useState<Target | null>(null);
  const [file, setFile] = useState<FileContent | null>(null);
  const [error, setError] = useState<string | null>(null);
  const conn = server?.conn ?? null;
  const { item, latest, path, checkout } = params;

  useEffect(() => {
    if (!conn) return;
    let cancelled = false;
    setTarget(null);
    setFile(null);
    setError(null);
    (async () => {
      const t = await resolveTarget(conn, { item, latest, path, checkout });
      if (cancelled) return;
      setTarget(t);
      const f = await fetchFile(conn, t.path, t.checkout ?? undefined);
      if (!cancelled) setFile(f);
    })().catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : String(e)); });
    return () => { cancelled = true; };
  }, [conn, item, latest, path, checkout]);

  const name = target?.path.split('/').pop() ?? path?.split('/').pop() ?? 'File';
  return (
    <>
      <Stack.Screen options={{ title: name }} />
      {!conn ? (
        <Text style={[styles.note, { color: colors.error }]}>No server connected.</Text>
      ) : error ? (
        <Text style={[styles.note, { color: colors.error }]}>{error}</Text>
      ) : !target || !file ? (
        <Text style={[styles.note, { color: colors.muted }]}>Loading…</Text>
      ) : (
        <FileBody conn={conn} serverId={params.server ?? null} target={target} file={file} />
      )}
    </>
  );
}

function FileBody({ conn, serverId, target, file }: { conn: Connection; serverId: string | null; target: Target; file: FileContent }) {
  const colors = useColors();
  const meta = [
    `${file.branch} @ ${file.commit.slice(0, 7)}`,
    file.lines !== null ? `${file.lines} lines · ${sizeLabel(file.size)}` : sizeLabel(file.size),
    CATEGORY_LABEL[file.category],
    'read-only',
  ];
  const tree = `/files?server=${encodeURIComponent(serverId ?? '')}&focus=${encodeURIComponent(target.path)}`;
  return (
    <View style={styles.fill}>
      {target.reason !== null || target.sentAt ? (
        <View style={[styles.reason, { backgroundColor: colors.card, borderColor: colors.border }]}>
          <Text style={[styles.meta, { color: colors.muted }]}>
            Claude{target.sentAt ? `, ${ageOf(target.sentAt, Date.now())}` : ''}
          </Text>
          {target.reason ? <Text style={[styles.reasonText, { color: colors.text }]} selectable>{target.reason}</Text> : null}
        </View>
      ) : null}
      <View style={[styles.head, { borderColor: colors.border }]}>
        <View style={styles.headTop}>
          <Text style={[styles.path, { color: colors.text }]} selectable>{target.path}</Text>
          <Link href={tree as never} asChild>
            <Pressable accessibilityRole="button" style={[styles.tree, { borderColor: colors.border }]}>
              <Text style={{ color: colors.text }}>Tree</Text>
            </Pressable>
          </Link>
        </View>
        <Text style={[styles.meta, { color: colors.muted }]}>{meta.join(' · ')}</Text>
      </View>
      <Body conn={conn} target={target} file={file} />
    </View>
  );
}

function Body({ conn, target, file }: { conn: Connection; target: Target; file: FileContent }) {
  const colors = useColors();
  const source = useMemo(
    () => rawFileSource(conn, target.path, target.checkout ?? undefined),
    [conn, target.path, target.checkout],
  );
  switch (file.kind) {
    case 'text': return <TextBody file={file} path={target.path} />;
    case 'image':
      // Pinch to zoom on iOS; Android shows the image fitted.
      return (
        <ScrollView
          style={styles.fill}
          maximumZoomScale={4}
          minimumZoomScale={1}
          contentContainerStyle={styles.imageBox}
          centerContent
        >
          <Image source={source} resizeMode="contain" style={styles.image} accessibilityLabel={target.path} />
        </ScrollView>
      );
    case 'audio': return <AudioBody source={source} />;
    case 'video': return <VideoBody source={source} />;
    default:
      return (
        <Text style={[styles.note, { color: colors.muted }]}>
          {target.path.split('/').pop()} · {sizeLabel(file.size)}
        </Text>
      );
  }
}

function TextBody({ file, path }: { file: FileContent; path: string }) {
  const colors = useColors();
  const text = file.text ?? '';
  // Only markdown is a document; html and svg stay source, so nothing renders as markup.
  const markdown = file.category === 'markdown';
  const lines = useMemo(() => {
    if (markdown) return [];
    const all = highlightLines(text, languageOf(path));
    // Text ending in a newline yields one empty line past the last.
    return text.endsWith('\n') ? all.slice(0, -1) : all;
  }, [text, path, markdown]);
  return (
    <ScrollView style={styles.fill}>
      {markdown ? <View style={styles.doc}><Markdown text={text} document /></View> : <CodeView lines={lines} />}
      {file.truncated ? (
        <Text style={[styles.note, { color: colors.muted }]}>File too large: showing the first 1 MB.</Text>
      ) : null}
    </ScrollView>
  );
}

type Source = { uri: string; headers: Record<string, string> };

function AudioBody({ source }: { source: Source }) {
  const colors = useColors();
  const player = useAudioPlayer(source);
  const status = useAudioPlayerStatus(player);
  return (
    <View style={styles.media}>
      <Pressable
        accessibilityRole="button"
        style={[styles.play, { borderColor: colors.border, backgroundColor: colors.card }]}
        onPress={() => { if (status.playing) player.pause(); else player.play(); }}
      >
        <Text style={{ color: colors.text }}>{status.playing ? 'Pause' : 'Play'}</Text>
      </Pressable>
      <Text style={[styles.meta, { color: colors.muted }]}>
        {Math.floor(status.currentTime)}s{status.duration ? ` / ${Math.floor(status.duration)}s` : ''}
      </Text>
    </View>
  );
}

function VideoBody({ source }: { source: Source }) {
  const player = useVideoPlayer(source);
  return <VideoView player={player} style={styles.video} nativeControls contentFit="contain" />;
}

const styles = StyleSheet.create({
  fill: { flex: 1 },
  note: { padding: 14, fontSize: 14 },
  reason: { margin: 10, marginBottom: 0, padding: 10, borderWidth: StyleSheet.hairlineWidth, borderRadius: 8, gap: 4 },
  reasonText: { fontSize: 15, lineHeight: 21 },
  head: { padding: 10, borderBottomWidth: StyleSheet.hairlineWidth, gap: 4 },
  headTop: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  path: { flex: 1, fontSize: 13 },
  meta: { fontSize: 12 },
  tree: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 6, paddingHorizontal: 12, paddingVertical: 6 },
  doc: { padding: 14 },
  imageBox: { flexGrow: 1, justifyContent: 'center' },
  image: { width: '100%', aspectRatio: 1 },
  media: { padding: 20, gap: 12, alignItems: 'flex-start' },
  play: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 8, paddingHorizontal: 20, paddingVertical: 10 },
  video: { width: '100%', aspectRatio: 16 / 9 },
});
