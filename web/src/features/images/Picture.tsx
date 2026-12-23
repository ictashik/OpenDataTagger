import { useState } from "react";

/** A generated picture, or a sentence when its file cannot be shown. */
export function Picture({ src, alt, className }: { src: string; alt: string; className?: string }) {
  const [broken, setBroken] = useState<string | null>(null);
  if (broken === src)
    return <span className="text-[11px] text-failed">✕ picture missing</span>;
  return (
    <img
      src={src}
      alt={alt}
      loading="lazy"
      decoding="async"
      onError={() => setBroken(src)}
      className={className}
    />
  );
}
