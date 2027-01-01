import { useCallback, useEffect, useRef, useState } from 'react';
import type { FlatList, LayoutChangeEvent, NativeScrollEvent, NativeSyntheticEvent } from 'react-native';
import { atEnd } from './chat';

/** A list of a chat: it follows its end while the reader is there, and otherwise stays where it is. `newest` changes
 * whenever there is something new at the end. Give the list `ref` and `listProps`. */
export function useFollowEnd<T>(newest: string) {
  const list = useRef<FlatList<T>>(null);
  const size = useRef({ offset: 0, view: 0, content: 0 });
  const follow = useRef(true);
  const [away, setAway] = useState<string | null>(null);
  const moving = useRef<{ until: number; again?: ReturnType<typeof setTimeout> }>({ until: 0 });
  useEffect(() => () => clearTimeout(moving.current.again), []);
  // The list only guesses the height of what it has not drawn, so it may stop short and has to go on from there.
  const keepEnd = useCallback((animated = false) => {
    moving.current.until = Date.now() + (animated ? 600 : 200);
    list.current?.scrollToEnd({ animated });
    clearTimeout(moving.current.again);
    moving.current.again = setTimeout(() => { if (follow.current) list.current?.scrollToEnd({ animated: false }); }, animated ? 500 : 100);
  }, []);
  const toEnd = useCallback((animated: boolean) => {
    follow.current = true;
    setAway(null);
    keepEnd(animated);
  }, [keepEnd]);
  const latest = useRef(newest);
  latest.current = newest;
  /** The reader is elsewhere now. */
  const leave = useCallback(() => {
    follow.current = false;
    setAway(latest.current);
  }, []);
  const showAt = useCallback((index: number) => {
    leave();
    list.current?.scrollToIndex({ index, animated: false, viewPosition: 0 });
  }, [leave]);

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
      scrollEventThrottle: 32,
      onScroll: ({ nativeEvent: e }: NativeSyntheticEvent<NativeScrollEvent>) => {
        // Neither the page's own scrolling nor what grew is the reader leaving the end.
        const still = Date.now() < moving.current.until || e.contentSize.height !== size.current.content || e.layoutMeasurement.height !== size.current.view;
        size.current = { offset: e.contentOffset.y, view: e.layoutMeasurement.height, content: e.contentSize.height };
        if (atEnd(size.current)) { follow.current = true; if (away !== null) setAway(null); } else if (!still && follow.current) { follow.current = false; setAway(newest); }
      },
    },
  };
}
