import { useRouteError } from "react-router";
import { ErrorState } from "@/components/states";

/** A screen that failed to load or to draw. */
export function RouteError() {
  const error = useRouteError();
  return (
    <ErrorState
      title="This screen failed"
      error={error}
      onRetry={() => window.location.reload()}
    />
  );
}
