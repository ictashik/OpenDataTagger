/* The loading, empty and error states every view needs (DESIGN §13). */
import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import { Button } from "./ui/button";

function messageOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function LoadingState({ label = "Loading…" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center justify-center gap-2 p-8 text-muted">
      <span
        aria-hidden
        className="size-3 animate-spin rounded-full border-2 border-line border-t-muted motion-reduce:animate-none"
      />
      {label}
    </div>
  );
}

export function EmptyState({
  title,
  children,
  action,
  className,
}: {
  title: string;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("grid justify-items-center gap-2 p-8 text-center", className)}>
      <p className="font-sans text-sm font-semibold">{title}</p>
      {children && <p className="max-w-[55ch] font-sans text-muted">{children}</p>}
      {action}
    </div>
  );
}

export function ErrorState({
  title = "Something went wrong",
  error,
  onRetry,
}: {
  title?: string;
  error?: unknown;
  onRetry?: () => void;
}) {
  return (
    <div role="alert" className="grid justify-items-center gap-2 p-8 text-center">
      <p className="font-sans text-sm font-semibold text-failed">✕ {title}</p>
      {error !== undefined && <p className="max-w-[60ch] break-words">{messageOf(error)}</p>}
      {onRetry && <Button onClick={onRetry}>Try again</Button>}
    </div>
  );
}

/** A failed action, next to what caused it. Renders nothing without an error. */
export function InlineError({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p role="alert" className="break-words text-failed">
      ✕ {messageOf(error)}
    </p>
  );
}

/**
 * Loading, error and empty around a TanStack Query result. Data already on
 * screen stays there when a refetch fails.
 */
export function QueryState<T>({
  query,
  isEmpty,
  empty,
  children,
}: {
  query: { data: T | undefined; error: unknown; isError: boolean; refetch: () => unknown };
  isEmpty?: (data: T) => boolean;
  empty?: ReactNode;
  children: (data: T) => ReactNode;
}) {
  const { data, error, isError, refetch } = query;
  if (data === undefined) {
    return isError ? <ErrorState error={error} onRetry={() => void refetch()} /> : <LoadingState />;
  }
  return (
    <>
      {isError && <InlineError error={error} />}
      {isEmpty?.(data) ? empty : children(data)}
    </>
  );
}
