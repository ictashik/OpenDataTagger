/**
 * What a model reasoned before one attempt's reply (DESIGN §27), closed until
 * asked for. Measured in characters: the server counts thinking and answer
 * tokens together, and no count is estimated from the text.
 */
import { formatCount } from "@/lib/format";

export function Thinking({
  text,
  chars,
  outputTokens,
}: {
  text: string;
  /** All the server sent; more than `text` holds when it was cut. */
  chars: number | null;
  outputTokens: number | null;
}) {
  // By code point, as the server counts them.
  const kept = Array.from(text).length;
  const size =
    chars !== null && chars > kept
      ? `first ${formatCount(kept)} of ${formatCount(chars)} characters`
      : `${formatCount(kept)} characters`;
  return (
    <details className="mt-0.5">
      <summary>
        Thinking · {size}
        <span className="text-muted">
          {outputTokens
            ? ` · part of ${formatCount(outputTokens)} output tokens, not counted apart`
            : " · no token count"}
        </span>
      </summary>
      <pre className="mt-1 rounded-md border border-line bg-bg p-2 break-words whitespace-pre-wrap">
        {text}
      </pre>
    </details>
  );
}
