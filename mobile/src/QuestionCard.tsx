import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, useWindowDimensions, View } from 'react-native';
import { answerQuestion, hideQuestion, isApiError, type Answer, type Question } from './api';
import { give, useGiven } from './answers';
import { answersOf, cardOf, NOTHING, sawEnd, tapCounts, type Ask, type Choice, type Field, type Picked } from './ask';
import { useDraft } from './drafts';
import { Icon } from './Icon';
import { Markdown } from './Markdown';
import { Button } from './parts';
import { useTerminalLock } from './TerminalLockContext';
import { useColors } from './theme';
import type { Connection } from './types';
import { visible, visibleParts } from './visible';

const NONE: Picked[] = [];
const MAX_OWN = 2000;
/** Above this, a text is mostly marks, and drawing each would freeze the phone. */
const MAX_PARTS = 2000;

function headline(title: string, tool: string): string {
  return tool === 'AskUserQuestion' ? `${title} asks you something` : tool === 'ExitPlanMode' ? `${title} has a plan` : `${title} wants to use ${visible(tool)}`;
}

/** One permission question of Claude's, with its answers. A wrong "Allow" runs a command on the owner's computer: what
 * is shown and allowed is decided in ask.ts. `moved` changes whenever what holds the card moves it. */
export function QuestionCard({ repo, conn, session, title, question: q, readAt, moved = 0, onUnlock, onTerminal, onChange, onSaid }: {
  /** The repo's key. */
  repo: string;
  conn: Connection;
  session: string;
  /** Who asks. */
  title: string;
  question: Question;
  /** When the reading that listed the question began. */
  readAt: number;
  moved?: number;
  onUnlock: () => void;
  onTerminal: () => void;
  /** Something was answered or tried: the questions are to be read again. */
  onChange: () => void;
  /** Something to say after the card has gone. */
  onSaid: (text: string) => void;
}) {
  const colors = useColors();
  const { state: lock } = useTerminalLock();
  const given = useGiven(repo, q.id);
  const view = cardOf(q, { unlocked: lock.tokenFor(conn) !== undefined, given, readAt });
  const [picked, setPicked] = useDraft<Picked[]>(repo, `answer ${q.id}`, NONE);
  const [seen, setSeen] = useState('');

  // What a tap is for: this question, in this state, at this place.
  const key = [q.id, view.kind, ...(view.kind === 'open' ? [view.allow, view.deny, view.note] : [])].join(' ');
  const still = useRef({ key: '', stillSince: 0 });
  const down = useRef<{ key: string; at: number } | null>(null);
  const place = useRef('');
  useLayoutEffect(() => { still.current = { key, stillSince: Date.now() }; }, [key, moved]);
  const onPressIn = () => { down.current = { key: still.current.key, at: Date.now() }; };
  const tapped = (act: () => void) => () => {
    // A screen reader presses without a finger.
    const from = down.current ?? { key: still.current.key, at: Date.now() };
    down.current = null;
    if (tapCounts(from, still.current)) act();
  };

  const answer = async (body: Answer) => {
    const token = lock.tokenFor(conn);
    if (token === undefined) return;
    const result = await give(repo, q.id, () => answerQuestion(conn, session, q.id, body, token));
    if (result === null) return;
    if (result.kind === 'answered') setPicked(NONE);
    if (result.kind === 'refused' && result.reason === 'locked') lock.forget(conn, token);
    if (result.kind === 'refused' && result.reason === 'already_answered') onSaid(result.text);
    onChange();
  };
  const putAway = async () => {
    const token = lock.tokenFor(conn);
    if (token === undefined) return;
    try {
      await hideQuestion(conn, session, q.id, token);
    } catch (e) {
      if (isApiError(e, 'locked') && e.lockReason === 'locked') lock.forget(conn, token);
      onSaid('It could not be put away.');
    }
    onChange();
  };

  if (view.kind === 'gone') return null;
  const button = (words: string, body: Answer | null, tone: 'go' | 'plain', on: boolean) => (
    <Button wide title={words} tone={tone} disabled={!on} onPressIn={onPressIn} onPress={tapped(() => { if (on && body) void answer(body); })} />
  );
  const note = view.kind !== 'loading' && view.note;

  return (
    <View testID="question" style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}
      onLayout={({ nativeEvent: { layout: { y, height } } }) => {
        if (place.current !== '' && place.current !== `${y} ${height}`) still.current = { ...still.current, stillSince: Date.now() };
        place.current = `${y} ${height}`;
      }}>
      <Text accessibilityRole="header" accessibilityLiveRegion="polite" style={[styles.title, { color: colors.text }]}>{headline(title, q.tool)}</Text>
      {view.kind === 'open' && <What key={q.id} ask={view.ask} part={q.cut} seen={seen === q.id} onSeen={() => setSeen(q.id)} picked={picked} onPick={setPicked} off={!view.allow} />}
      {view.kind === 'loading' && <Text style={[styles.text, { color: colors.muted }]}>Asking the computer what it is…</Text>}
      {note && <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.text }]}>{note}</Text>}
      {view.kind === 'locked' && <Button title="Unlock to see and answer" tone="go" onPress={onUnlock} />}
      {view.kind === 'open' && (() => {
        const { ask, allow, deny, busy } = view;
        const [yes, no] = ask.kind === 'options' ? ['Send', 'Deny'] : ask.kind === 'plan' ? ['Approve', 'Keep planning'] : ['Allow once', 'Deny'];
        const answers = ask.kind === 'options' ? answersOf(ask.questions, picked) : null;
        const body: Answer | null = ask.kind === 'options' ? answers && { answers } : { allow: true };
        // Off, but still there, where only something of the moment is in the way.
        const offers = allow || busy || (deny && ask.allow && !q.cut) || (given?.kind === 'unknown' && ask.allow && !q.cut && q.answerable);
        return (
          <>
            {busy && <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.muted }]}>Sending your answer…</Text>}
            {(offers || deny) && (
              <View style={styles.answers}>
                {offers && button(yes, body, 'go', allow && body !== null && (ask.kind === 'options' || seen === q.id))}
                {button(no, { allow: false }, 'plain', deny)}
              </View>
            )}
            <View style={styles.ways}>
              {view.terminal && <Button title="Open the terminal" onPress={onTerminal} />}
              <Pressable onPressIn={onPressIn} onPress={tapped(() => void putAway())} accessibilityRole="button" accessibilityLabel="Put away"
                accessibilityHint="Takes the card away. The question stays open in the terminal." style={styles.quiet}>
                <Text style={[styles.text, { color: colors.muted }]}>Put away</Text>
              </Pressable>
            </View>
          </>
        );
      })()}
    </View>
  );
}

/** All of what is asked. Everything of Claude's stands in a frame of its own, apart from the words of the app. */
function What({ ask, part, seen, onSeen, picked, onPick, off }: { ask: Ask; part: boolean; seen: boolean; onSeen: () => void; picked: Picked[]; onPick: (p: Picked[]) => void; off: boolean }) {
  const colors = useColors();
  const { height } = useWindowDimensions();
  const box = useRef<ScrollView>(null);
  const size = useRef({ view: 0, content: 0, offset: 0 });
  const [long, setLong] = useState(false);
  const measured = (change: Partial<typeof size.current>) => {
    size.current = { ...size.current, ...change };
    const end = sawEnd(size.current);
    if (end && !seen) onSeen();
    if (!end && size.current.view > 0 && size.current.content > 0) setLong(true);
  };
  const ended = part ? 'This part ends there.' : 'That was all of it.';
  if (ask.kind === 'options') {
    return <>{ask.questions.map((c, n) => <OneChoice key={n} choice={c} off={off} picked={picked[n] ?? NOTHING} onPick={(p) => onPick(ask.questions.map((_, i) => (i === n ? p : picked[i] ?? NOTHING)))} />)}</>;
  }
  return (
    <>
      <ScrollView ref={box} nestedScrollEnabled persistentScrollbar scrollEventThrottle={16}
        style={[styles.box, { backgroundColor: colors.page, borderColor: colors.border, maxHeight: Math.max(120, Math.min(340, height * 0.3)) }]} contentContainerStyle={styles.inside}
        onLayout={(e) => measured({ view: e.nativeEvent.layout.height })}
        onContentSizeChange={(_w, h) => measured({ content: h })}
        onScroll={({ nativeEvent: e }) => measured({ offset: e.contentOffset.y, view: e.layoutMeasurement.height, content: e.contentSize.height })}>
        <Details ask={ask} />
      </ScrollView>
      {/* It keeps its room once it was there: the buttons below must not move up under a finger. */}
      {long && (
        <Pressable onPress={() => box.current?.scrollToEnd({ animated: true })} disabled={seen} accessibilityRole="button" accessibilityLabel={seen ? ended : 'There is more below. Go to the end'} style={styles.more}>
          <Text style={[styles.text, { color: seen ? colors.muted : colors.text }]}>{seen ? ended : 'There is more below. '}</Text>
          {!seen && <Text style={[styles.text, styles.link, { color: colors.text }]}>Go to the end</Text>}
        </Pressable>
      )}
    </>
  );
}

function Details({ ask }: { ask: Exclude<Ask, { kind: 'options' }> }) {
  switch (ask.kind) {
    case 'command': return (
      <>
        <Raw text={ask.command} large />
        {ask.description !== null && <Piece label="Claude says about it" text={ask.description} />}
        <Fields fields={ask.more} />
      </>
    );
    case 'change': return (
      <>
        <Piece label="Changes the file" text={ask.file} />
        <Piece label="Takes out" text={ask.before} />
        <Piece label={ask.after === '' ? 'Puts in nothing' : 'Puts in'} text={ask.after} />
        <Fields fields={ask.more} />
      </>
    );
    case 'write': return <><Piece label="Writes the file" text={ask.file} /><Piece label={ask.content === '' ? 'Leaves it empty' : 'Puts in'} text={ask.content} /><Fields fields={ask.more} /></>;
    case 'plan': return <><Markdown text={visible(ask.plan)} document /><Fields fields={ask.more} /></>;
    case 'fields': return <NoneOr fields={ask.fields} />;
  }
}

function NoneOr({ fields }: { fields: Field[] }) {
  const colors = useColors();
  return fields.length > 0 ? <Fields fields={fields} /> : <Text style={[styles.label, { color: colors.muted }]}>It says nothing more about it.</Text>;
}

const Fields = ({ fields }: { fields: Field[] }) => <>{fields.map((f, i) => <Piece key={i} label={visible(f.name)} text={f.text} />)}</>;

function Piece({ label, text }: { label: string; text: string }) {
  const colors = useColors();
  return (
    <View style={styles.piece}>
      <Text style={[styles.label, { color: colors.muted }]}>{label}</Text>
      {text !== '' && <Raw text={text} />}
    </View>
  );
}

/** Text as it is, letter by letter, with what cannot be seen spelled out in another colour. */
function Raw({ text, large = false }: { text: string; large?: boolean }) {
  const colors = useColors();
  const parts = useMemo(() => visibleParts(text), [text]);
  return (
    <Text selectable style={[styles.mono, large && styles.large, { color: colors.text }]}>
      {parts.length > MAX_PARTS ? parts.map((p) => p.text).join('')
        : parts.map((p, i) => (p.mark ? <Text key={i} style={{ color: colors.onAccent, backgroundColor: colors.fail }}>{p.text}</Text> : p.text))}
    </Text>
  );
}

function OneChoice({ choice: c, picked: p, onPick, off }: { choice: Choice; picked: Picked; onPick: (p: Picked) => void; off: boolean }) {
  const colors = useColors();
  const row = (label: string, on: boolean, act: () => void, says: string, below?: string, raw?: string) => (
    <Pressable key={says} onPress={act} disabled={off} accessibilityRole={c.several ? 'checkbox' : 'radio'} accessibilityState={{ checked: on, disabled: off }} accessibilityLabel={says}
      style={[styles.option, { borderColor: on ? colors.text : colors.border, backgroundColor: colors.page }]}>
      <View style={[styles.tick, !c.several && styles.round, { borderColor: colors.text }]}>{on && <Icon name="check" color={colors.text} size={16} />}</View>
      <View style={styles.optionText}>
        <Text style={[styles.text, styles.strong, { color: colors.text }]}>{label}</Text>
        {below ? <Text style={[styles.text, { color: colors.muted }]}>{below}</Text> : null}
        {raw ? <Raw text={raw} /> : null}
      </View>
    </Pressable>
  );
  return (
    <View style={styles.choice} accessibilityRole={c.several ? undefined : 'radiogroup'}>
      {c.header !== '' && <Text style={[styles.label, { color: colors.muted }]}>{visible(c.header)}</Text>}
      <Text style={[styles.question, { color: colors.text }]}>{visible(c.question)}</Text>
      {c.several && <Text style={[styles.label, { color: colors.muted }]}>You can choose several.</Text>}
      {c.options.map((o, i) => {
        const on = p.picked.includes(i);
        const [label, below] = [visible(o.label), visible(o.description)];
        return row(label, on, () => onPick(c.several ? { ...p, picked: on ? p.picked.filter((x) => x !== i) : [...p.picked, i] } : { ...p, picked: [i], own: false }),
          [label, below].filter(Boolean).join(', '), below, o.preview);
      })}
      {row('Something else', p.own, () => onPick({ ...p, own: !p.own, picked: c.several ? p.picked : [] }), 'Something else')}
      {p.own && (
        <TextInput value={p.text} onChangeText={(text) => onPick({ ...p, text })} editable={!off} multiline maxLength={MAX_OWN} placeholder="Your own words" placeholderTextColor={colors.muted}
          accessibilityLabel="Your own words" style={[styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.page }]} />
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  card: { borderRadius: 14, borderWidth: 1, padding: 14, marginVertical: 6, gap: 10 },
  title: { fontSize: 16, fontWeight: '600' },
  text: { fontSize: 15, lineHeight: 21 },
  strong: { fontWeight: '600' },
  question: { fontSize: 16, lineHeight: 22 },
  label: { fontSize: 13 },
  box: { borderWidth: 1, borderRadius: 10, flexGrow: 0 },
  inside: { padding: 12, gap: 12 },
  piece: { gap: 4 },
  mono: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 13, lineHeight: 19 },
  large: { fontSize: 16, lineHeight: 23 },
  more: { minHeight: 44, flexDirection: 'row', flexWrap: 'wrap', alignItems: 'center' },
  link: { textDecorationLine: 'underline' },
  answers: { flexDirection: 'row', gap: 12 },
  ways: { flexDirection: 'row', flexWrap: 'wrap', gap: 12, alignItems: 'center', justifyContent: 'flex-end' },
  quiet: { minHeight: 44, minWidth: 44, justifyContent: 'center', paddingHorizontal: 8 },
  choice: { gap: 8 },
  option: { flexDirection: 'row', gap: 10, borderWidth: 1, borderRadius: 10, padding: 10, minHeight: 44, alignItems: 'flex-start' },
  optionText: { flex: 1, minWidth: 0, gap: 2 },
  tick: { width: 22, height: 22, borderWidth: 1.5, borderRadius: 4, alignItems: 'center', justifyContent: 'center' },
  round: { borderRadius: 11 },
  input: { borderWidth: 1, borderRadius: 10, padding: 10, minHeight: 44, maxHeight: 120, fontSize: 16 },
});
