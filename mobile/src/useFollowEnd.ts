import { useCallback, useEffect, useRef, useState } from 'react';
import type { FlatList, LayoutChangeEvent, NativeScrollEvent, NativeSyntheticEvent } from 'react-native';
import { atEnd } from './chat';

/** Quiet for this long after the finger was lifted, the list rests: a glide, if there is one, is told of right after. */
const LIFTED_MS = 100;
/** Android does not always tell that a drag or a glide has ended. Quiet for this long, it is taken to have. */
const DRAG_QUIET_MS = 3000;
const GLIDE_QUIET_MS = 300;

/** A list of a chat: it follows its end while the reader is there, and otherwise stays where it is. `newest` changes
 * whenever there is something new at the end. Give the list `ref` and `listProps`. */
export function useFollowEnd<T>(newest: string) {
  const list = useRef<FlatList<T>>(null);
  const size = useRef({ offset: 0, view: 0, content: 0 });
  const follow = useRef(true);
  const [away, setAway] = useState<string | null>(null);
  const moving = useRef<{ until: number; again?: ReturnType<typeof setTimeout> }>({ until: 0 });
  // A finger on the list, or the list still gliding from it: then nothing moves it but that.
  const held = useRef(false);
  const quiet = useRef(DRAG_QUIET_MS);
  const settling = useRef<ReturnType<typeof setTimeout>>(undefined);
  useEffect(() => () => { clearTimeout(moving.current.again); clearTimeout(settling.current); }, []);
  // The list only guesses the height of what it has not drawn, so it may stop short and has to go on from there.
  const keepEnd = useCallback((animated = false) => {
    moving.current.until = Date.now() + (animated ? 600 : 200);
    list.current?.scrollToEnd({ animated });
    clearTimeout(moving.current.again);
    moving.current.again = setTimeout(() => { if (follow.current) list.current?.scrollToEnd({ animated: false }); }, animated ? 500 : 100);
  }, []);
  const toEnd = useCallback((animated: boolean) => {
    held.current = false;
    clearTimeout(settling.current);
    follow.current = true;
    setAway(null);
    keepEnd(animated);
  }, [keepEnd]);
  const latest = useRef(newest);
  latest.current = newest;
  /** The reader is elsewhere now. */
  const leave = useCallback(() => {
    if (!follow.current) return;
    follow.current = false;
    setAway(latest.current);
  }, []);
  const showAt = useCallback((index: number) => {
    leave();
    list.current?.scrollToIndex({ index, animated: false, viewPosition: 0 });
  }, [leave]);

  const measure = (e: NativeScrollEvent) => {
    size.current = { offset: e.contentOffset.y, view: e.layoutMeasurement.height, content: e.contentSize.height };
  };
  /** The list rests where the finger left it: from there it is decided again. */
  const settle = () => {
    clearTimeout(settling.current);
    if (!held.current) return;
    held.current = false;
    if (atEnd(size.current)) toEnd(false);
  };
  const wait = (ms = quiet.current) => {
    quiet.current = ms;
    clearTimeout(settling.current);
    settling.current = setTimeout(() => {
      // A finger may rest without a move: in a drag only a list at its very end is let go, so that it pulls nobody.
      const { offset, view, content } = size.current;
      if (ms !== DRAG_QUIET_MS || offset + view >= content - 2) settle();
    }, ms);
  };

  return {
    ref: list,
    toEnd,
    leave,
    showAt,
    /** Something has come that the reader, not being at the end, has not seen. */
    unseen: away !== null && away !== newest,
    listProps: {
      onScrollToIndexFailed: ({ index, averageItemLength }: { index: number; averageItemLength: number }) => {
        list.current?.scrollToOffset({ offset: index * averageItemLength, animated: false });
        setTimeout(() => list.current?.scrollToIndex({ index, animated: false }), 100);
      },
      onLayout: (e: LayoutChangeEvent) => { size.current.view = e.nativeEvent.layout.height; if (follow.current) keepEnd(); },
      onContentSizeChange: (_w: number, h: number) => { size.current.content = h; if (follow.current) keepEnd(); },
      onScrollBeginDrag: () => {
        held.current = true;
        moving.current.until = 0;
        clearTimeout(moving.current.again);
        wait(DRAG_QUIET_MS);
        leave();
      },
      onScrollEndDrag: ({ nativeEvent }: NativeSyntheticEvent<NativeScrollEvent>) => { measure(nativeEvent); wait(LIFTED_MS); },
      onMomentumScrollBegin: () => { if (held.current) wait(GLIDE_QUIET_MS); },
      onMomentumScrollEnd: ({ nativeEvent }: NativeSyntheticEvent<NativeScrollEvent>) => { if (held.current) { measure(nativeEvent); settle(); } },
      scrollEventThrottle: 32,
      onScroll: ({ nativeEvent: e }: NativeSyntheticEvent<NativeScrollEvent>) => {
        // Neither the page's own scrolling nor what grew is the reader leaving the end.
        const grew = e.contentSize.height !== size.current.content || e.layoutMeasurement.height !== size.current.view;
        const still = grew || Date.now() < moving.current.until;
        // A clear move up is the reader's also then: a screen reader or a tap on the status bar, which is no drag.
        const up = !grew && e.contentOffset.y < size.current.offset - 40;
        measure(e);
        if (held.current) { wait(); return; }
        if (atEnd(size.current)) { follow.current = true; if (away !== null) setAway(null); } else if ((!still || up) && follow.current) { follow.current = false; setAway(newest); }
      },
    },
  };
}
