import { useAudioPlayer, useAudioPlayerStatus } from 'expo-audio';
import { router, Stack, useLocalSearchParams } from 'expo-router';
import { useVideoPlayer, VideoView } from 'expo-video';
import { useEffect, useMemo, useState } from 'react';
import { Image, Pressable, ScrollView, StyleSheet, Text, View } from 'react-native';
import { setAudioModeAsync } from 'expo-audio';
import { fetchFile, rawFileSource } from '@/api';
import { CodeView } from '@/CodeView';
import { resolveTarget, type Target } from '@/fileTarget';
import { CATEGORY_LABEL, filesRoute, headLabel, languageOf } from '@/files';
import { highlightLines, shouldHighlight } from '@/highlight';
import { ageOf } from '@/inbox';
import { Markdown } from '@/Markdown';
import { Button } from '@/parts';
import { repoScreen, type OpenRepo } from '@/RepoScreen';
import { useColors } from '@/theme';
import type { Connection, FileContent } from '@/types';

function sizeLabel(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

/** One repo file, read-only. Text only ever reaches the screen as React text
 * nodes (markdown as React elements), so nothing a file contains can run. */
function FileScreen({ repo: { key, conn } }: { repo: OpenRepo }) {
  const colors = useColors();
  const params = useLocalSearchParams<{ item?: string; latest?: string; path?: string; checkout?: string }>();
  const [target, setTarget] = useState<Target | null>(null);
  const [file, setFile] = useState<FileContent | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { item, latest, path, checkout } = params;

  useEffect(() => {
    let cancelled = false;
    setTarget(null);
    setFile(null);
    setError(null);
    (async () => {
      const t = await resolveTarget(conn, { item, latest, path, checkout });
      if (cancelled) return;
      if (t.isDir) {
        // A directory is for the tree to show.
        router.replace(filesRoute(key, { prefix: t.path, checkout: t.checkout }) as never);
        return;
      }
      setTarget(t);
      const f = await fetchFile(conn, t.path, t.checkout ?? undefined);
      if (!cancelled) setFile(f);
    })().catch((e) => { if (!cancelled) setError(e instanceof Error ? e.message : String(e)); });
    return () => { cancelled = true; };
  }, [conn, key, item, latest, path, checkout]);

  const name = target?.path.split('/').pop() ?? path?.split('/').pop() ?? 'File';
  return (
    <>
      <Stack.Screen options={{ title: name }} />
      {error ? (
        <Text style={[styles.note, { color: colors.error }]}>{error}</Text>
      ) : !target || !file ? (
        <Text style={[styles.note, { color: colors.muted }]}>Loading…</Text>
      ) : (
        <FileBody conn={conn} repoKey={key} target={target} file={file} />
      )}
    </>
  );
}

function FileBody({ conn, repoKey, target, file }: { conn: Connection; repoKey: string; target: Target; file: FileContent }) {
  const colors = useColors();
  const meta = [
    headLabel(file.branch, file.commit),
    file.lines !== null ? `${file.lines} lines · ${sizeLabel(file.size)}` : sizeLabel(file.size),
    CATEGORY_LABEL[file.category],
    'read-only',
  ];
  const tree = filesRoute(repoKey, { focus: target.path, checkout: target.checkout });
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
          <Button title="Tree" label="Show it among the files" onPress={() => router.push(tree as never)} />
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
      return <ImageBody source={source} label={target.path} />;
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
    const all = highlightLines(text, shouldHighlight(text, file.category) ? languageOf(path) : null);
    // Text ending in a newline yields one empty line past the last.
    return text.endsWith('\n') ? all.slice(0, -1) : all;
  }, [text, path, markdown, file.category]);
  const note = file.truncated
    ? <Text style={[styles.note, { color: colors.muted }]}>File too large: showing the first 1 MB.</Text>
    : null;
  if (markdown) {
    return (
      <ScrollView style={styles.fill}>
        <View style={styles.doc}><Markdown text={text} document /></View>
        {note}
      </ScrollView>
    );
  }
  return <CodeView lines={lines} footer={note} />;
}

type Source = { uri: string; headers: Record<string, string> };

function ImageBody({ source, label }: { source: Source; label: string }) {
  // The real shape, once the image says what it is; square until then.
  const [ratio, setRatio] = useState(1);
  return (
    // Pinch to zoom on iOS; Android shows the image fitted.
    <ScrollView style={styles.fill} maximumZoomScale={4} minimumZoomScale={1} contentContainerStyle={styles.imageBox} centerContent>
      <Image
        source={source}
        resizeMode="contain"
        style={[styles.image, { aspectRatio: ratio }]}
        accessibilityLabel={label}
        onLoad={(e) => {
          const { width, height } = e.nativeEvent.source;
          if (width > 0 && height > 0) setRatio(width / height);
        }}
      />
    </ScrollView>
  );
}

function AudioBody({ source }: { source: Source }) {
  const colors = useColors();
  const player = useAudioPlayer(source);
  const status = useAudioPlayerStatus(player);
  return (
    <View style={styles.media}>
      <Pressable
        accessibilityRole="button"
        style={[styles.play, { borderColor: colors.border, backgroundColor: colors.card }]}
        onPress={() => {
          if (status.playing) { player.pause(); return; }
          setAudioModeAsync({ playsInSilentMode: true, allowsRecording: false }).catch(() => {}).then(() => player.play());
        }}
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

export default repoScreen('file', FileScreen);

const styles = StyleSheet.create({
  fill: { flex: 1 },
  note: { padding: 14, fontSize: 14 },
  reason: { margin: 10, marginBottom: 0, padding: 10, borderWidth: StyleSheet.hairlineWidth, borderRadius: 8, gap: 4 },
  reasonText: { fontSize: 15, lineHeight: 21 },
  head: { padding: 10, borderBottomWidth: StyleSheet.hairlineWidth, gap: 4 },
  headTop: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  path: { flex: 1, fontSize: 13 },
  meta: { fontSize: 12 },
  doc: { padding: 14 },
  imageBox: { flexGrow: 1, justifyContent: 'center' },
  image: { width: '100%' },
  media: { padding: 20, gap: 12, alignItems: 'flex-start' },
  play: { borderWidth: StyleSheet.hairlineWidth, borderRadius: 8, paddingHorizontal: 20, paddingVertical: 10 },
  video: { width: '100%', aspectRatio: 16 / 9 },
});
