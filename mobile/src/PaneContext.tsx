import { useNavigation, usePathname, useRouter } from 'expo-router';
import { TabActions } from 'expo-router/react-navigation';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useWindowDimensions } from 'react-native';
import { useFocusEffect } from 'expo-router';
import { isWide } from './layout';
import { leaveThen } from './unsent';

export type TabName = 'index' | 'repos';

interface Pane {
  /** The list is beside the page rather than under it. */
  wide: boolean;
  /** Which of the two lists is shown, on a phone as on a tablet, so that turning it keeps the list too. */
  tab: TabName;
  show(tab: TabName): void;
  /** The tab screens' own way to follow. */
  followers: { current: ((tab: TabName) => void) | null };
  setTab(tab: TabName): void;
}

const Context = createContext<Pane | null>(null);

export function PaneProvider({ children }: { children: ReactNode }) {
  const wide = isWide(useWindowDimensions().width);
  const [tab, setTab] = useState<TabName>('index');
  const followers = useRef<((tab: TabName) => void) | null>(null);
  const show = useCallback((next: TabName) => { setTab(next); followers.current?.(next); }, []);
  const value = useMemo(() => ({ wide, tab, show, followers, setTab }), [wide, tab, show]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function usePane(): Pane {
  const pane = useContext(Context);
  if (!pane) throw new Error('usePane must be used inside PaneProvider');
  return pane;
}

/** Ties a tab's screen to the list beside the page. Jumping changes the tab under an open page without closing it. */
export function useTabScreen(name: TabName): Pane {
  const pane = usePane();
  const navigation = useNavigation();
  const { setTab, followers } = pane;
  useFocusEffect(useCallback(() => { setTab(name); }, [name, setTab]));
  useEffect(() => {
    followers.current = (tab) => navigation.dispatch(TabActions.jumpTo(tab));
  }, [followers, navigation]);
  return pane;
}

/** Opens a line of a list: on top of it on a phone, in place of what was open on a tablet. */
export function useOpenFromList(): (route: string) => void {
  const router = useRouter();
  const { wide } = usePane();
  return useCallback((route: string) => {
    if (!wide || !router.canDismiss()) { router.navigate(route as never); return; }
    leaveThen(() => {
      router.dismissAll();
      router.navigate(route as never);
    }, 'page');
  }, [router, wide]);
}

/** The path of the open page, to mark its line in the list beside it. Null on a phone. */
export function useOpenPath(): string | null {
  const path = usePathname();
  const { wide } = usePane();
  return wide ? path : null;
}

/** Whether `route` leads to the page at `path`, or, for a repo's or computer's own page, to one below it. */
export function isOpen(route: string, path: string | null): boolean {
  if (path === null) return false;
  const plain = (address: string) => {
    const [at] = address.split('?');
    try { return decodeURIComponent(at); } catch { return at; }
  };
  const [line, open] = [plain(route), plain(path)];
  return open === line || (line.split('/').length === 3 && open.startsWith(`${line}/`));
}
