import { useEffect } from "react";
import { useMatches } from "react-router";

/** The `handle.title` of the current route, also used as the tab title. */
export function useScreenTitle(): string {
  const matches = useMatches();
  const title =
    matches
      .map((match) => (match.handle as { title?: string } | undefined)?.title)
      .filter(Boolean)
      .at(-1) ?? "";
  useEffect(() => {
    document.title = title ? `${title} · OpenDataTagger` : "OpenDataTagger";
  }, [title]);
  return title;
}
