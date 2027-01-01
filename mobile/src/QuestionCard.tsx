import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, useWindowDimensions, View, type StyleProp, type TextStyle } from 'react-native';
import { answerQuestion, hideQuestion, isApiError, type Answer, type Question } from './api';
import { give, useGiven } from './answers';
import { answersOf, cardOf, measured, NOTHING, sawEnd, scrolledTo, SETTLE_MS, tapCounts, toolName, type Ask, type Box, type CardView, type Choice, type Given, type Picked } from './ask';
import { drawingOf, textOf, type Block, type Drawing, type DrawnChoice, type DrawnRules } from './drawing';
import { useDraft } from './drafts';
import { Icon } from './Icon';
import { Markdown } from './Markdown';
import { Button } from './parts';
import { useTerminalLock } from './TerminalLockContext';
import { useColors } from './theme';
import type { Connection } from './types';
import { visible, type Part } from './visible';

const NONE: Picked[] = [];
const MAX_OWN = 2000;
/** The computer says what it is at the next reading. After this long something is wrong. */
const SLOW_MS = 3000;
/** Claude's own tools for asking, which the app has words for. */
const ASKS: Record<string, string> = { AskUserQuestion: 'asks you something', ExitPlanMode: 'has a plan' };

/** What "Send" and "Deny" are, and what they send. `yesBody` null: not all is answered. */
export interface Answers<B> { yes: string; no: string; yesBody: B | null; noBody: B }

/** The card of one question, whoever asks it: what is shown and allowed is decided by `view` (`cardOf`), and a tap
 * counts only for what has stood still. `moved` changes whenever what holds the card moves it. */
export function AskCard<B>({ repo, id, title, tool: name = null, view, cut = false, unknown = false, changed = [], moved, answers, send, field, always = null, onUnlock, onTerminal, onPutAway, onPlaced, onRules }: {
  /** The repo's key. */
  repo: string;
  /** The question's. */
  id: string;
  title: string;
  /** The tool, where the title leads up to it. */
  tool?: string | null;
  view: Exclude<CardView, { kind: 'gone' }>;
  /** What is drawn is only a part of it. */
  cut?: boolean;
  /** An answer may or may not have arrived: the buttons stay, off until it is known. */
  unknown?: boolean;
  /** What else, if it changes, makes this another card to a finger. */
  changed?: string[];
  moved: number;
  answers: (ask: Ask, picked: Picked[]) => Answers<B>;
  /** What became of it; null if nothing was sent. */
  send: (body: B) => Promise<Given | null>;
  /** What stands above the answers. */
  field?: (busy: boolean) => ReactNode;
  /** A second way to say yes, shown in a step of its own. */
  always?: (DrawnRules & { body: B }) | null;
  onUnlock: () => void;
  onTerminal?: () => void;
  onPutAway?: () => void;
  /** The card has another place, or another width. */
  onPlaced?: () => void;
  /** The rules of `always` have opened, this far down in what holds the card. */
  onRules?: (y: number) => void;
}) {
  const colors = useColors();
  const [picked, setPicked] = useDraft<Picked[]>(repo, `answer ${id}`, NONE);
  const [seen, setSeen] = useState('');
  /** For which question the rules are open. `moved` does not close them: they make the card higher, which moves what
   * holds it. A tap there has to wait until it stands still, as any other. */
  const [opened, setOpened] = useState('');
  const rulesOpen = opened === id;
  const justOpened = useRef(false);
  // Also on the way to another question and back.
  useLayoutEffect(() => { setOpened(''); }, [id]);
  useLayoutEffect(() => { if (view.kind !== 'open') setOpened(''); }, [view.kind]);

  const loading = view.kind === 'loading';
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    setSlow(false);
    if (!loading) return;
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, [loading, id]);

  // What a tap is for: this question, in this state, at this place.
  const key = [id, view.kind, ...(view.kind === 'open' ? [view.allow, view.deny, view.note] : []), ...changed].join(' ');
  const still = useRef({ key: '', stillSince: 0 });
  const down = useRef<{ key: string; at: number } | null>(null);
  const place = useRef({ size: '', at: '', y: 0 });
  useLayoutEffect(() => { still.current = { key, stillSince: Date.now() }; }, [key, moved]);
  const moves = () => { still.current = { ...still.current, stillSince: Date.now() }; };
  const onPressIn = () => { down.current = { key: still.current.key, at: Date.now() }; };
  const tapped = (act: () => void) => () => {
    // A screen reader presses without a finger.
    const from = down.current ?? { key: still.current.key, at: Date.now() };
    down.current = null;
    if (tapCounts(from, still.current)) act();
  };

  const answer = async (body: B) => {
    if ((await send(body))?.kind === 'answered') setPicked(NONE);
  };

  const button = (words: string, body: B | null, tone: 'go' | 'plain', on: boolean) => (
    <Button wide title={words} tone={tone} disabled={!on} onPressIn={onPressIn} onPress={tapped(() => { if (on && body) void answer(body); })} />
  );
  const note = view.kind !== 'loading' && view.note;

  return (
    <View testID="question" style={[styles.card, { backgroundColor: colors.card, borderColor: colors.border }]}
      onLayout={({ nativeEvent: { layout: { x, y, width, height } } }) => {
        const now = { at: `${x} ${y} ${width}`, size: `${x} ${y} ${width} ${height}`, y };
        if (place.current.size !== '' && place.current.size !== now.size) moves();
        // It grows with its own rules, which does not close them.
        if (place.current.at !== '' && place.current.at !== now.at) {
          setOpened('');
          onPlaced?.();
        }
        place.current = now;
      }}>
      <Text accessibilityRole="header" accessibilityLiveRegion="polite" style={[styles.title, { color: colors.text }]}>{title}</Text>
      {name !== null && <Framed name="tool" text={name} lines={1} />}
      {view.kind === 'open' && <What key={id} drawing={view.drawing} part={cut} onMove={moves} seen={seen === id} onSeen={(yes) => setSeen(yes ? id : '')} picked={picked} onPick={setPicked} off={!view.allow} />}
      {loading && <Text style={[styles.text, { color: colors.muted }]}>Asking the computer what it is…</Text>}
      {loading && slow && onTerminal && <Button title="Open the terminal" onPress={onTerminal} />}
      {note && <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.text }]}>{note}</Text>}
      {view.kind === 'locked' && <Button title="Unlock to see and answer" tone="go" onPress={onUnlock} />}
      {view.kind === 'open' && (() => {
        const { drawing: { ask }, allow, deny, busy, offer } = view;
        const { yes, no, yesBody, noBody } = answers(ask, picked);
        // Off, but still there, where only something of the moment is in the way.
        const offers = offer && (allow || busy || deny || unknown);
        const ready = allow && (ask.kind === 'options' || seen === id);
        return (
          <>
            {busy && <Text accessibilityLiveRegion="polite" style={[styles.text, { color: colors.muted }]}>Sending your answer…</Text>}
            {field?.(busy)}
            {(offers || deny) && (
              <View style={styles.answers}>
                {offers && button(yes, yesBody, 'go', ready && yesBody !== null)}
                {button(no, noBody, 'plain', deny)}
              </View>
            )}
            {offers && always && <Button title="Always allow..." disabled={!allow} onPress={() => { moves(); justOpened.current = !rulesOpen; setOpened(rulesOpen ? '' : id); }} />}
            {offers && always && rulesOpen && (
              <Rules rules={always} onPlaced={(y) => {
                if (!justOpened.current) return;
                justOpened.current = false;
                moves();
                onRules?.(place.current.y + y);
              }}>{button('Always allow this', always.body, 'go', ready)}</Rules>
            )}
            {(onTerminal || onPutAway) && (
              <View style={styles.ways}>
                {view.terminal && onTerminal && <Button title="Open the terminal" onPress={onTerminal} />}
                {onPutAway && (
                  <Pressable onPressIn={onPressIn} onPress={tapped(onPutAway)} accessibilityRole="button" accessibilityLabel="Put away"
                    accessibilityHint="Takes the card away. The question stays open in the terminal." style={styles.quiet}>
                    <Text style={[styles.text, { color: colors.muted }]}>Put away</Text>
                  </Pressable>
                )}
              </View>
            )}
          </>
        );
      })()}
    </View>
  );
}

/** One permission question of Claude's in a terminal, with its answers. A wrong "Allow" runs a command on the owner's
 * computer: what is shown and allowed is decided in ask.ts. */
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
  const { state: lock } = useTerminalLock();
  const given = useGiven(repo, q.id);
  // eslint-disable-next-line react-hooks/exhaustive-deps -- a question keeps its input, though each reading brings a new object
  const drawing = useMemo(() => q.input && drawingOf(q.tool, q.input), [q.id, q.input === null]);
  const view = cardOf(q, { unlocked: lock.tokenFor(conn) !== undefined, given, readAt, drawing });

  const answer = async (body: Answer) => {
    const token = lock.tokenFor(conn);
    if (token === undefined) return null;
    const result = await give(repo, q.id, () => answerQuestion(conn, session, q.id, body, token));
    if (result === null) return null;
    if (result.kind === 'refused' && result.reason === 'locked') lock.forget(conn, token);
    if (result.kind === 'refused' && result.reason === 'already_answered') onSaid(result.text);
    onChange();
    return result;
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
  const words = ASKS[q.tool] as string | undefined;
  return (
    <AskCard repo={repo} id={q.id} title={`${title} ${words ?? 'wants to use'}`} tool={words ? null : toolName(q.tool).text} view={view} cut={q.cut} moved={moved}
      unknown={given?.kind === 'unknown' && q.answerable}
      answers={(ask, picked): Answers<Answer> => {
        const [yes, no] = ask.kind === 'options' ? ['Send', 'Deny'] : ask.kind === 'plan' ? ['Approve', 'Keep planning'] : ['Allow once', 'Deny'];
        const chosen = ask.kind === 'options' ? answersOf(ask.questions, picked) : null;
        return { yes, no, yesBody: ask.kind === 'options' ? chosen && { answers: chosen } : { allow: true }, noBody: { allow: false } };
      }}
      send={answer} onUnlock={onUnlock} onTerminal={onTerminal} onPutAway={() => void putAway()} />
  );
}

/** What the server says is asked, where a command runs if not in the chat's folder, and why it is asked. */
function Above({ drawing: { title, folder, why } }: { drawing: Drawing }) {
  const colors = useColors();
  return (
    <>
      {title && <Outside name="asked" parts={title} />}
      {folder && (
        <View style={styles.piece}>
          <Text style={[styles.label, { color: colors.muted }]}>Runs in</Text>
          <Outside name="folder" parts={folder} />
        </View>
      )}
      {why && (
        <View style={styles.piece}>
          <Text style={[styles.label, { color: colors.muted }]}>Why this is asked:</Text>
          <Outside name="why" parts={why} />
        </View>
      )}
    </>
  );
}

/** Words from outside in a frame of their own, marked where something hides. */
function Outside({ name, parts }: { name: string; parts: Part[] }) {
  const colors = useColors();
  return (
    <View style={[styles.framed, { backgroundColor: colors.page, borderColor: colors.border }]}>
      <Text testID={name} selectable style={[styles.text, { color: colors.text }]}><Said parts={parts} style={styles.text} color={colors.text} /></Text>
    </View>
  );
}

/** The exact rules of "always", and where they are kept, above the button that sets them. */
function Rules({ rules: { rules, saved, whole }, onPlaced, children }: { rules: DrawnRules; onPlaced: (y: number) => void; children: ReactNode }) {
  const colors = useColors();
  return (
    <View testID="rules" style={styles.choice} onLayout={({ nativeEvent: { layout } }) => onPlaced(layout.y)}>
      <Text style={[styles.text, { color: colors.text }]}>Allows this, and from now on without a question:</Text>
      {rules.map((r, i) => <View key={i} style={[styles.framed, { backgroundColor: colors.page, borderColor: colors.border }]}><Raw parts={r} /></View>)}
      <Text style={[styles.label, { color: colors.muted }]}>Saved</Text>
      <Outside name="saved" parts={saved} />
      {whole ? children : <Text style={[styles.text, { color: colors.text }]}>Too long to show all of it here. Set it on the computer.</Text>}
    </View>
  );
}

/** Text that is not the app's, set apart from its words. */
export function Framed({ name, text, lines }: { name: string; text: string; lines: number }) {
  const colors = useColors();
  return (
    <View style={[styles.framed, { backgroundColor: colors.page, borderColor: colors.border }]}>
      <Text testID={name} selectable numberOfLines={lines} ellipsizeMode={lines === 1 ? 'middle' : 'tail'} style={[styles.mono, { color: colors.text }]}>{text}</Text>
    </View>
  );
}

/** All of what is asked, only ever from its drawing, which knows whether it is all. Everything of Claude's stands in a
 * frame of its own, apart from the words of the app. `onMove`: the box lies differently. */
function What({ drawing, part, onMove, seen, onSeen, picked, onPick, off }: {
  drawing: Drawing; part: boolean; onMove: () => void; seen: boolean; onSeen: (yes: boolean) => void; picked: Picked[]; onPick: (p: Picked[]) => void; off: boolean;
}) {
  const { ask, blocks, choices } = drawing;
  const colors = useColors();
  const { height } = useWindowDimensions();
  const box = useRef<ScrollView>(null);
  const size = useRef<Box>({ view: 0, content: 0, offset: 0 });
  const settling = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [long, setLong] = useState(false);
  const [formatted, setFormatted] = useState(false);
  const judge = () => {
    const { view, content } = size.current;
    if (sawEnd(size.current)) onSeen(true);
    else if (view > 0 && content > 0) setLong(true);
  };
  /** A new layout: what was seen of the last one does not count. */
  const anew = () => {
    onSeen(false);
    onMove();
    // Where it counts from, and so that "Go to the end" has somewhere to go.
    box.current?.scrollTo({ y: 0, animated: false });
    clearTimeout(settling.current);
    settling.current = setTimeout(() => {
      settling.current = undefined;
      judge();
    }, SETTLE_MS);
  };
  const report = (now: Partial<Omit<Box, 'offset'>>) => {
    const { box: next, changed } = measured(size.current, now);
    size.current = next;
    if (changed) anew();
  };
  const scrolled = (now: { view: number; content: number; offset: number }) => {
    size.current = scrolledTo(size.current, now);
    if (settling.current === undefined) judge();
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps -- once: a card that was locked in between begins anew
  useLayoutEffect(() => { onSeen(false); return () => clearTimeout(settling.current); }, []);
  const turn = () => {
    clearTimeout(settling.current);
    settling.current = undefined;
    // The plain text comes back as a new box. While it is away, that it was read stays true.
    size.current = { view: 0, content: 0, offset: 0 };
    if (formatted) onSeen(false);
    setLong(false);
    setFormatted(!formatted);
  };
  const ended = part ? 'This part ends there.' : 'That was all of it.';
  if (ask.kind === 'options') {
    return (
      <>
        <Above drawing={drawing} />
        {ask.questions.map((c, n) => <OneChoice key={n} choice={c} drawn={choices[n]} off={off} picked={picked[n] ?? NOTHING} onPick={(p) => onPick(ask.questions.map((_, i) => (i === n ? p : picked[i] ?? NOTHING)))} />)}
        {blocks.length > 0 && <View style={[styles.box, styles.inside, { backgroundColor: colors.page, borderColor: colors.border }]}><Blocks blocks={blocks} /></View>}
      </>
    );
  }
  const looks = [styles.box, { backgroundColor: colors.page, borderColor: colors.border, maxHeight: Math.max(120, Math.min(340, height * 0.3)) }];
  return (
    <>
      {ask.kind === 'plan' && <View style={styles.turn}><Button title={formatted ? 'Show the plain text' : 'Show it formatted'} onPress={turn} /></View>}
      {ask.kind === 'plan' && formatted ? (
        <>
          <ScrollView key="formatted" nestedScrollEnabled persistentScrollbar style={looks} contentContainerStyle={styles.inside}>
            <Above drawing={drawing} />
            <Markdown text={visible(ask.plan)} document />
          </ScrollView>
          <Text style={[styles.text, { color: colors.muted }]}>
            {`This view may leave something out. ${seen ? 'You have seen all of the plain text.' : 'To approve, read the plain text to its end.'}`}
          </Text>
        </>
      ) : (
        <ScrollView key="plain" ref={box} nestedScrollEnabled persistentScrollbar scrollEventThrottle={16} style={looks} contentContainerStyle={styles.inside}
          onLayout={({ nativeEvent: { layout } }) => report({ view: layout.height, width: layout.width })}
          onContentSizeChange={(_w, h) => report({ content: h })}
          onScroll={({ nativeEvent: e }) => scrolled({ offset: e.contentOffset.y, view: e.layoutMeasurement.height, content: e.contentSize.height })}>
          <Above drawing={drawing} />
          <Blocks blocks={blocks} />
        </ScrollView>
      )}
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

function Blocks({ blocks }: { blocks: Block[] }) {
  const colors = useColors();
  return (
    <>
      {blocks.map((b, i) => (
        <View key={i} style={styles.piece}>
          {b.label !== null && <Text style={[styles.label, { color: colors.muted }]}>{b.label}</Text>}
          {b.name !== null && <Said parts={b.name} style={styles.label} color={colors.muted} />}
          {b.text.length > 0 && (b.lines ? <Lines parts={b.text} /> : <Raw parts={b.text} large={b.large} />)}
        </View>
      ))}
    </>
  );
}

/** Text as it is, letter by letter, with what cannot be seen spelled out in another colour. It goes into a Text. */
function useSpelled(parts: Part[]): ReactNode[] {
  const colors = useColors();
  return parts.map((p, i) => (p.mark ? <Text key={i} style={{ color: colors.onAccent, backgroundColor: colors.fail }}>{p.text}</Text> : p.text));
}

function Raw({ parts, large = false }: { parts: Part[]; large?: boolean }) {
  const colors = useColors();
  return <Text testID="raw" selectable style={[styles.mono, large && styles.large, { color: colors.text }]}>{useSpelled(parts)}</Text>;
}

/** The lines of a change of a file, each by itself: what wraps stands past the sign, so that it does not pass for a
 * line of its own. */
function Lines({ parts }: { parts: Part[] }) {
  const lines: Part[][] = [[]];
  for (const { text, mark } of parts) {
    text.split('\n').forEach((t, n) => {
      if (n > 0) lines.push([]);
      if (t !== '') lines[lines.length - 1].push({ text: t, mark });
    });
  }
  return <View>{lines.map((line, i) => <Line key={i} parts={line} />)}</View>;
}

function Line({ parts: [first, ...more] }: { parts: Part[] }) {
  const colors = useColors();
  const sign = first && !first.mark && '+- '.includes(first.text[0]) ? first.text[0] : '';
  const rest = !first ? [] : sign === '' ? [first, ...more] : [{ ...first, text: first.text.slice(1) }, ...more];
  return (
    <View testID="line" style={styles.line}>
      <Text testID="sign" style={[styles.mono, styles.sign, { color: colors.text }]}>{sign}</Text>
      <Text testID="text" selectable style={[styles.mono, styles.lineText, { color: colors.text }]}>{useSpelled(rest)}</Text>
    </View>
  );
}

/** Words of Claude's in the letters of the app, only ever inside a frame. */
function Said({ parts, style, color }: { parts: Part[]; style: StyleProp<TextStyle>; color: string }) {
  return <Text style={[style, { color }]}>{useSpelled(parts)}</Text>;
}

/** One question with its options: in the frame what Claude wrote, outside it what the app says. */
function OneChoice({ choice: c, drawn, picked: p, onPick, off }: { choice: Choice; drawn: DrawnChoice; picked: Picked; onPick: (p: Picked) => void; off: boolean }) {
  const colors = useColors();
  const row = (key: string, says: string, on: boolean, act: () => void, inner: ReactNode) => (
    <Pressable key={key} onPress={act} disabled={off} accessibilityRole={c.several ? 'checkbox' : 'radio'} accessibilityState={{ checked: on, disabled: off }} accessibilityLabel={says}
      style={[styles.option, { borderColor: on ? colors.text : colors.border, backgroundColor: colors.card }]}>
      <View style={[styles.tick, !c.several && styles.round, { borderColor: colors.text }]}>{on && <Icon name="check" color={colors.text} size={16} />}</View>
      <View style={styles.optionText}>{inner}</View>
    </Pressable>
  );
  return (
    <View style={styles.choice} accessibilityRole={c.several ? undefined : 'radiogroup'}>
      {c.several && <Text style={[styles.label, { color: colors.muted }]}>You can choose several.</Text>}
      <View style={[styles.box, styles.asked, { backgroundColor: colors.page, borderColor: colors.border }]}>
        {drawn.header.length > 0 && <Said parts={drawn.header} style={styles.label} color={colors.muted} />}
        <Said parts={drawn.question} style={styles.question} color={colors.text} />
        <Blocks blocks={drawn.more} />
        {drawn.options.map((o, i) => {
          const on = p.picked.includes(i);
          const says = [textOf(o.label), textOf(o.description), ...o.more.map((b) => `${textOf(b.name ?? [])}: ${textOf(b.text)}`)].filter(Boolean).join(', ');
          return row(`${i}`, says, on, () => onPick(c.several ? { ...p, picked: on ? p.picked.filter((x) => x !== i) : [...p.picked, i] } : { ...p, picked: [i], own: false }), (
            <>
              <Said parts={o.label} style={[styles.text, styles.strong]} color={colors.text} />
              {o.description.length > 0 && <Said parts={o.description} style={styles.text} color={colors.muted} />}
              {o.preview.length > 0 && <Raw parts={o.preview} />}
              <Blocks blocks={o.more} />
            </>
          ));
        })}
      </View>
      {row('own', 'Something else', p.own, () => onPick({ ...p, own: !p.own, picked: c.several ? p.picked : [] }), <Text style={[styles.text, styles.strong, { color: colors.text }]}>Something else</Text>)}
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
  asked: { padding: 10, gap: 8 },
  framed: { borderWidth: 1, borderRadius: 8, paddingHorizontal: 10, paddingVertical: 6 },
  turn: { flexDirection: 'row' },
  piece: { gap: 4 },
  mono: { fontFamily: Platform.select({ ios: 'Menlo', default: 'monospace' }), fontSize: 13, lineHeight: 19 },
  large: { fontSize: 16, lineHeight: 23 },
  line: { flexDirection: 'row' },
  sign: { width: 16 },
  lineText: { flex: 1, minWidth: 0 },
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
