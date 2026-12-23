interface Way { canDismiss(): boolean; dismissAll(): void; navigate(href: never): void; push(href: never): void }

/** Closes every page and shows one of the two lists, whichever was in front. */
export function toList(router: Way, list: '/' | '/repos'): void {
  if (router.canDismiss()) router.dismissAll();
  router.navigate(list as never);
}

/** Opens a page from outside the app's own lists: a tapped buzz, or an old address. Everything goes that was open, so
 * that Back leads to For you. */
export function openFromOutside(router: Way, route: string): void {
  toList(router, '/');
  if (route !== '/') router.push(route as never);
}
