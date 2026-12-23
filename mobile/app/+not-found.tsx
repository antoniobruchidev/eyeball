import { useRouter, useUnstableGlobalHref } from 'expo-router';
import { useEffect, useRef } from 'react';
import { movedTo } from '@/serverRoutes';
import { openFromOutside } from '@/tapRoute';

/** An address that is no page, such as one of app 1.0.0 in a notification still on the phone. */
export default function NotFound() {
  const router = useRouter();
  const address = useRef(useUnstableGlobalHref()).current;
  useEffect(() => openFromOutside(router, movedTo(address)), [router, address]);
  return null;
}
