/**
 * DESIGN §13. Yellow (working) means working and nothing else; orange
 * (attention) and red (failed) mean you are needed.
 */
export type Tone = "ok" | "working" | "attention" | "failed" | "muted";

export const TONE_TEXT: Record<Tone, string> = {
  ok: "text-accent",
  working: "text-working",
  attention: "text-attention",
  failed: "text-failed",
  muted: "text-muted",
};

export const TONE_FILL: Record<Tone, string> = {
  ok: "bg-accent",
  working: "bg-working",
  attention: "bg-attention",
  failed: "bg-failed",
  muted: "bg-muted",
};
