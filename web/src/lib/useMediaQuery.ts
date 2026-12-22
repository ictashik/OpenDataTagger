import { useCallback, useSyncExternalStore } from "react";

export function useMediaQuery(query: string): boolean {
  const subscribe = useCallback(
    (onChange: () => void) => {
      const list = window.matchMedia(query);
      list.addEventListener("change", onChange);
      return () => list.removeEventListener("change", onChange);
    },
    [query],
  );
  return useSyncExternalStore(subscribe, () => window.matchMedia(query).matches);
}

/** DESIGN §13: below 768 px the app shows status only. */
export const PHONE_QUERY = "(max-width: 767px)";

export function useIsPhone(): boolean {
  return useMediaQuery(PHONE_QUERY);
}
