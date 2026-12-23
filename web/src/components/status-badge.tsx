import { Pill } from "./pill";
import { statusInfo, type StatusKind } from "./status";
import type { Tone } from "./tone";

// A shape as well as a colour, and always the word (DESIGN §13).
const MARK: Record<Tone, string> = {
  ok: "✓",
  working: "●",
  attention: "!",
  failed: "✕",
  muted: "○",
};

export function StatusBadge({ kind, status }: { kind: StatusKind; status: string }) {
  const { label, tone } = statusInfo(kind, status);
  return (
    <Pill tone={tone} className={tone === "muted" ? undefined : "border-current"}>
      <span aria-hidden>{MARK[tone]}</span>
      {label}
    </Pill>
  );
}
