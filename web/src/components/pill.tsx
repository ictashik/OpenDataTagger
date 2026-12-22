import type { ComponentProps } from "react";
import { cn } from "@/lib/cn";
import { TONE_TEXT, type Tone } from "./tone";

/** A small outlined label, e.g. "214 to review" in the attention tone. */
export function Pill({ tone, className, ...props }: ComponentProps<"span"> & { tone?: Tone }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-full border border-line px-2 py-px",
        tone && TONE_TEXT[tone],
        className,
      )}
      {...props}
    />
  );
}
