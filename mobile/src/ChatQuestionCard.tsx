import { useEffect, useMemo, useRef, useState } from 'react';
import { StyleSheet, Text, TextInput, View } from 'react-native';
import { answerChat, openQuestions, type ChatAnswer, type ChatQuestion } from './agentChatApi';
import { forgetRefusal, give, useGiven } from './answers';
import { ApiError, isApiError } from './api';
import { answersOf, oneLine, toolName } from './ask';
import { allowWords, chatCardOf, chatDrawing, modeName, outcomeOf } from './chatAsk';
import { useDraft } from './drafts';
import { rulesOf } from './drawing';
import { AskCard, type Answers } from './QuestionCard';
import { useTerminalLock } from './TerminalLockContext';
import { useColors } from './theme';
import type { Connection } from './types';

const MAX_REASON = 2000;
/** How long after a lost answer, and between tries, the computer is asked what is so. */
const CHECK_MS = 3000;
/** The refusals of the server's `agentchat` that say that the question is over: its 409s and its 404s. Any other 404 is
 * a failure on the way, but for `NO_ROUTE`. */
const OVER = ['Already answered.', 'This is no longer asked.'];
const NOT_THERE = ['There is no such chat.', 'There is no such question.'];
const isOver = (e: unknown): e is ApiError => (isApiError(e, 'server') && OVER.includes(e.message)) || (isApiError(e, 'gone') && NOT_THERE.includes(e.message));
/** A computer of before the route of the open questions answers so, and always will. */
const NO_ROUTE = 'Not Found';
const CANNOT_CHECK = 'It is not known whether your answer arrived. Look on the computer.';
/** After a lost answer: it may have been the one that closed it. */
const NOT_OPEN = 'It is no longer open. Your answer may have arrived.';

/** The unlock that the last answer to a question was sent with, by repo and question. */
const sentUnder = new Map<string, string>();
/** The words of a refusal make the card higher, and may move what holds it: so soon after, a move is their own. */
const OWN_MOVE_MS = 1000;

const ASKS: Record<ChatQuestion['kind'], string> = { permission: 'wants to use', choice: 'asks you something', plan: 'has a plan' };

/** One question of a chat's, with its answers. It can not be put away: it is answered here or on the computer. */
export function ChatQuestionCard({ repo, conn, chat, agentName, question: q, moved = 0, onUnlock, onRules }: {
  /** The repo's key. */
  repo: string;
  conn: Connection;
  /** The chat's id. */
  chat: string;
  agentName: string;
  question: ChatQuestion;
  moved?: number;
  onUnlock: () => void;
  /** The rules of "Always allow..." have opened, this far down in what holds the card. */
  onRules?: (y: number) => void;
}) {
  const colors = useColors();
  const { state: lock } = useTerminalLock();
  const token = lock.tokenFor(conn);
  const given = useGiven(repo, q.id);
  const drawing = useMemo(() => chatDrawing(q, agentName), [q, agentName]);
  const [reason, setReason] = useDraft(repo, `reason ${q.id}`, '');

  /** When the computer was last asked about a question whose answer was lost, and whether it still asked it. */
  const [checked, setChecked] = useState({ id: '', at: 0, over: false, cannot: false });
  const { at: readAt, over, cannot } = checked.id === q.id ? checked : { at: 0, over: false, cannot: false };
  const lost = given?.kind === 'unknown';
  const waiting = lost && !cannot && given.at >= readAt && token !== undefined;
  const latest = useRef(conn);
  latest.current = conn;
  useEffect(() => {
    if (!waiting) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    const ask = async () => {
      const at = Date.now();
      try {
        const open = await openQuestions(latest.current, chat, token);
        if (!stopped) setChecked({ id: q.id, at, over: !open.some((o) => o.question.id === q.id), cannot: false });
      } catch (e) {
        if (stopped) return;
        if (isOver(e)) setChecked({ id: q.id, at, over: true, cannot: false });
        else if (isApiError(e, 'gone') && e.message === NO_ROUTE) setChecked({ id: q.id, at: 0, over: false, cannot: true });
        else if (isApiError(e, 'locked') && e.lockReason === 'locked') lock.forget(latest.current, token!);
        else timer = setTimeout(() => void ask(), CHECK_MS);
      }
    };
    timer = setTimeout(() => void ask(), CHECK_MS);
    return () => { stopped = true; clearTimeout(timer); };
  }, [waiting, chat, q.id, token, lock]);

  // A refusal ages with a new unlock, and when the question changes or is moved.
  useEffect(() => {
    if (given?.kind === 'refused' && token !== undefined && sentUnder.get(`${repo} ${q.id}`) !== token) forgetRefusal(repo, q.id);
  }, [given, token, repo, q.id]);
  const age = () => { if (given?.kind === 'refused' && Date.now() - given.at >= OWN_MOVE_MS) forgetRefusal(repo, q.id); };
  const stood = [q.mode_after, q.folder, moved].join(' ');
  const before = useRef(stood);
  useEffect(() => {
    if (before.current === stood) return;
    before.current = stood;
    age();
  });

  const view = chatCardOf(q, { unlocked: token !== undefined, given, readAt, drawing, agentName });

  const send = async (body: ChatAnswer) => {
    const unlock = lock.tokenFor(conn);
    if (unlock === undefined) return null;
    sentUnder.set(`${repo} ${q.id}`, unlock);
    const words = { locked: 'It was locked again, so nothing was answered.', already_answered: OVER[0] };
    const result = await give(repo, q.id, async () => {
      try {
        await answerChat(conn, chat, q.id, body, unlock);
      } catch (e) {
        if (!isOver(e)) throw e;
        words.already_answered = e.message;
        throw Object.assign(new ApiError('server', e.message), { reason: 'already_answered' });
      }
    }, words);
    if (result?.kind === 'refused' && result.reason === 'locked') lock.forget(conn, unlock);
    if (result?.kind === 'answered') setReason('');
    return result;
  };

  if (q.state !== 'open') return null;
  // Where the card was, it says why it is gone.
  const said = given?.kind === 'refused' && given.reason === 'already_answered' ? given.text : lost && over ? NOT_OPEN : lost && cannot ? CANNOT_CHECK : null;
  if (said !== null) return <Text accessibilityLiveRegion="polite" style={[styles.said, { color: colors.text }]}>{said}</Text>;
  if (view.kind === 'gone') return null;

  const open = view.kind !== 'locked';
  // Without the unlock nothing of it is shown, not even what kind it is.
  const words = (open && ASKS[q.kind]) || ASKS.choice;
  const rules = q.kind === 'permission' ? rulesOf(q.always) : null;
  const no = q.kind === 'plan' ? 'Keep planning' : 'Deny';
  return (
    <AskCard repo={repo} id={q.id} title={`${agentName} ${words}`} tool={open && words === ASKS.permission ? toolName(q.tool).text : null}
      view={view} unknown={lost} changed={[q.mode_after ?? '', q.folder ?? '']} moved={moved}
      answers={(ask, picked): Answers<ChatAnswer> => {
        const chosen = ask.kind === 'options' ? answersOf(ask.questions, picked) : null;
        const yes = ask.kind === 'options' ? 'Send' : ask.kind !== 'plan' ? allowWords(q)
          : q.mode_after ? `Approve (${modeName(q.mode_after)})` : 'Approve';
        return {
          yes, no,
          yesBody: ask.kind === 'options' && !chosen ? null : { answer: 'allow', reason: null, answers: chosen },
          noBody: { answer: 'deny', reason: reason.trim() || null, answers: null },
        };
      }}
      send={send} onUnlock={onUnlock} onPlaced={age} onRules={onRules} always={rules && { ...rules, body: { answer: 'always', reason: null, answers: null } }}
      field={(busy) => (
        <TextInput value={reason} onChangeText={setReason} editable={!busy} multiline maxLength={MAX_REASON} placeholderTextColor={colors.muted}
          placeholder={q.kind === 'plan' ? 'What to change, if you keep planning' : 'Reason, if you deny'}
          accessibilityLabel={q.kind === 'plan' ? 'What to change, if you keep planning' : 'Reason, if you deny'}
          style={[styles.input, { color: colors.text, borderColor: colors.border, backgroundColor: colors.page }]} />
      )} />
  );
}

/** A question that is over: one line with what was asked and the answer. */
export function ClosedQuestion({ question, agentName }: { question: ChatQuestion; agentName: string }) {
  const colors = useColors();
  return (
    <View style={styles.closed}>
      <Text numberOfLines={1} style={[styles.asked, { color: colors.muted }]}>{oneLine(question.title || `${agentName} asked something`, 200).text}</Text>
      <Text numberOfLines={1} style={[styles.outcome, { color: colors.text }]}>{oneLine(outcomeOf(question), 200).text}</Text>
    </View>
  );
}

const styles = StyleSheet.create({
  said: { fontSize: 15, lineHeight: 21, marginVertical: 6 },
  input: { borderWidth: 1, borderRadius: 10, padding: 10, minHeight: 44, maxHeight: 120, fontSize: 16 },
  closed: { flexDirection: 'row', gap: 10, marginVertical: 6 },
  asked: { flexShrink: 1, fontSize: 15 },
  outcome: { flexShrink: 1, fontSize: 15 },
});
