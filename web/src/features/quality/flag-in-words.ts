/**
 * The flags the engine writes on a cell (DESIGN §20,
 * src/odt/engine/quality_steps.py), in words: what happened, and what a
 * reviewer should do. Unknown shapes fall back to the flag itself — the
 * server's words, never invented ones.
 */

/** The reason a call was given up, when there is one to say. */
function because(why: string): string {
  const reason = why.trim();
  return reason === "" ? "" : ` (${reason})`;
}

const ESCALATION_FAILED = /^escalation failed:\s*([\s\S]*)$/;
const ONLY_ANSWERED = /^only (\d+) of (\d+) answered$/;
const DISAGREEMENT = /^disagreement:\s*([\s\S]*)$/;
const VERIFY = /^verify:\s*([\s\S]*)$/;
const UNVERIFIED = /^unverified:\s*([\s\S]*)$/;

/**
 * What the flag says, for a person reviewing a cell. The shapes are the ones
 * the engine writes; anything else is returned as it is.
 */
export function flagInWords(flag: string): string {
  let match = ESCALATION_FAILED.exec(flag);
  if (match) {
    return `The escalation was given up${because(match[1])}. The cell holds the first answer; check it.`;
  }
  match = ONLY_ANSWERED.exec(flag);
  if (match) {
    return `Only ${match[1]} of the ${match[2]} calls this column needs were answered. The winner was counted from them; check it.`;
  }
  match = DISAGREEMENT.exec(flag);
  if (match) {
    return `The answers disagreed: ${match[1]}. Fewer agreed than the column asks for; check it.`;
  }
  match = VERIFY.exec(flag);
  if (match) {
    const reason = match[1].trim();
    return reason === ""
      ? "A checker said the answer is wrong. Check it."
      : `A checker said the answer is wrong: ${reason}. Check it.`;
  }
  match = UNVERIFIED.exec(flag);
  if (match) {
    return `The checker was given up${because(match[1])}, so the answer went unchecked. Check it.`;
  }
  return flag;
}

/** The role of a vote (§19), in words. */
export function roleInWords(role: string): string {
  switch (role) {
    case "answer":
      return "the run's model's first answer";
    case "escalation":
      return "the escalation's answer";
    case "voter":
      return "a voter's answer";
    case "verdict":
      return "a checker's verdict";
    default:
      return role;
  }
}