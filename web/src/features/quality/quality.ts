/**
 * The quality settings of one column (DESIGN §20): `spec.extra["quality"]`.
 *
 * A column holds at most one mode, and the run's models give the first answer
 * in all three:
 *
 *   {"cascade":   {"to": ["<tag>"], "values": ["unsure"], "not_sure": true}}
 *   {"consensus": {"voters": ["<tag>", "same"], "min_agree": 3}}
 *   {"verify":    {"by": ["<tag>"], "think": "low", "max_tokens": 2048, "items": true}}
 *
 * The server is the authority (src/odt/domain/quality.py checks when a column
 * is saved and again when a run starts). The warnings here mirror its rules but
 * never block a save: the server's 422 is shown inline instead.
 */
import type { components } from "@/api/client";

type Spec = components["schemas"]["ColumnSpec"];

export type Mode = "none" | "cascade" | "consensus" | "verify";

export interface QualityDraft {
  mode: Mode;
  /** cascade: the tags to escalate to, as typed. */
  to: string;
  /** cascade: the first answers handed on (bool and category columns only). */
  values: string[];
  /** cascade: also escalate when the model says it is not sure. */
  notSure: boolean;
  /** consensus: the voters, as typed. */
  voters: string;
  /** consensus: how many must agree; "" is all of them. */
  minAgree: string;
  /** verify: the tags that check the answer, as typed. */
  by: string;
  /** verify: how much the checking model thinks, whatever the column says. */
  checkThink: string;
  /** verify: the token limit of the verdict, as typed; "" is automatic. */
  checkTokens: string;
  /** verify: each item of a list answer is checked with its own call. */
  items: boolean;
}

/** The level the verdict call thinks at when the setting does not say (§20). */
export const CHECK_THINK = "low";

export const EMPTY_DRAFT: QualityDraft = {
  mode: "none",
  to: "",
  values: [],
  notSure: false,
  voters: "",
  minAgree: "",
  by: "",
  checkThink: CHECK_THINK,
  checkTokens: "",
  items: false,
};

/** Comma-separated tags: trimmed, without repeats, in order. */
export function tagsOf(text: string): string[] {
  return [...new Set(text.split(",").map((tag) => tag.trim()).filter(Boolean))];
}

const list = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];

/** The draft `extra["quality"]` says. Anything else reads as no mode. */
export function draftOf(extra: Record<string, unknown>): QualityDraft {
  const quality = extra["quality"];
  if (typeof quality !== "object" || quality === null || Array.isArray(quality)) {
    return EMPTY_DRAFT;
  }
  const body = quality as Record<string, unknown>;
  if ("cascade" in body) {
    const cascade = (body["cascade"] ?? {}) as Record<string, unknown>;
    return {
      ...EMPTY_DRAFT,
      mode: "cascade",
      to: list(cascade["to"]).join(", "),
      values: list(cascade["values"]),
      notSure: cascade["not_sure"] === true,
    };
  }
  if ("consensus" in body) {
    const consensus = (body["consensus"] ?? {}) as Record<string, unknown>;
    const minAgree = consensus["min_agree"];
    return {
      ...EMPTY_DRAFT,
      mode: "consensus",
      voters: list(consensus["voters"]).join(", "),
      minAgree: typeof minAgree === "number" ? String(minAgree) : "",
    };
  }
  if ("verify" in body) {
    const verify = (body["verify"] ?? {}) as Record<string, unknown>;
    const think = verify["think"];
    const tokens = verify["max_tokens"];
    return {
      ...EMPTY_DRAFT,
      mode: "verify",
      by: list(verify["by"]).join(", "),
      checkThink: typeof think === "string" ? think : CHECK_THINK,
      checkTokens: typeof tokens === "number" ? String(tokens) : "",
      items: verify["items"] === true,
    };
  }
  return EMPTY_DRAFT;
}

/** True when extra["quality"] holds something this screen does not know. */
export function unrecognized(extra: Record<string, unknown>): boolean {
  const quality = extra["quality"];
  if (quality === undefined) return false;
  if (typeof quality !== "object" || quality === null || Array.isArray(quality)) return true;
  return !Object.keys(quality).some((key) => key === "cascade" || key === "consensus" || key === "verify");
}

/** The `extra["quality"]` the draft says; null for no mode. */
export function buildQuality(draft: QualityDraft): Record<string, unknown> | null {
  switch (draft.mode) {
    case "cascade":
      return {
        cascade: {
          to: tagsOf(draft.to),
          values: [...draft.values],
          not_sure: draft.notSure,
        },
      };
    case "consensus": {
      const calls = 1 + tagsOf(draft.voters).length;
      const typed = draft.minAgree.trim();
      // Empty is all of them; anything else goes as it was typed, and the
      // server refuses what it cannot use.
      const minAgree = typed === "" ? calls : Number.isFinite(Number(typed)) ? Number(typed) : typed;
      return { consensus: { voters: tagsOf(draft.voters), min_agree: minAgree } };
    }
    case "verify": {
      // The defaults are left unsaid. A limit that is no number goes as it was
      // typed, and the server refuses it.
      const typed = draft.checkTokens.trim();
      const tokens = Number.isFinite(Number(typed)) ? Number(typed) : typed;
      return {
        verify: {
          by: tagsOf(draft.by),
          ...(draft.checkThink !== CHECK_THINK && { think: draft.checkThink }),
          ...(typed !== "" && { max_tokens: tokens }),
          // Left out when off: a column saved before the key stays as it was.
          ...(draft.items && { items: true }),
        },
      };
    }
    case "none":
      return null;
  }
}

/** The most calls one cell takes (DESIGN §20): none 1, cascade and verify 2,
 * consensus 1 + voters. */
export function maxCallsOf(draft: QualityDraft): number {
  if (draft.mode === "consensus") return 1 + tagsOf(draft.voters).length;
  if (draft.mode === "none") return 1;
  return 2;
}

/** Whether the column's answer is a list, so its items can be checked (§20). */
export function isList(spec: Spec): boolean {
  return spec.type === "json" && spec.json_schema?.["type"] === "array";
}

/** Whether answers of this column can be counted (the consensus types, §20). */
function countable(spec: Spec): boolean {
  if (spec.type === "bool" || spec.type === "category" || spec.type === "number") return true;
  const schema = spec.json_schema;
  if (spec.type !== "json" || schema == null || schema["type"] !== "array") return false;
  const items = schema["items"];
  if (typeof items !== "object" || items === null) return false;
  const choices = (items as Record<string, unknown>)["enum"];
  if (choices !== undefined) {
    return Array.isArray(choices) && choices.every((choice) => typeof choice === "string");
  }
  return (items as Record<string, unknown>)["type"] === "string";
}

/** What the server would refuse, said before the run starts. Never blocks. */
export function warningsOf(draft: QualityDraft, spec: Spec): string[] {
  const warnings: string[] = [];
  if (draft.mode !== "none" && "image" in spec.extra) {
    warnings.push("An image column has no quality settings; the server refuses them.");
  }
  switch (draft.mode) {
    case "cascade":
      if (tagsOf(draft.to).length === 0) {
        warnings.push("Cascade needs at least one model to escalate to.");
      }
      if (draft.values.length > 0 && spec.type !== "bool" && spec.type !== "category") {
        warnings.push("Only bool and category columns have first answers to hand on.");
      }
      break;
    case "consensus": {
      if (!countable(spec)) {
        warnings.push("Consensus counts answers, and this column's answers cannot be counted.");
      }
      const voters = tagsOf(draft.voters).length;
      if (voters === 0) {
        warnings.push("Consensus needs at least one voter.");
      }
      const typed = draft.minAgree.trim();
      if (typed !== "") {
        const agreed = Number(typed);
        if (!Number.isInteger(agreed) || agreed < 1 || agreed > 1 + voters) {
          warnings.push(`How many must agree is a whole number from 1 to ${1 + voters}.`);
        }
      }
      break;
    }
    case "verify": {
      if (tagsOf(draft.by).length === 0) {
        warnings.push("Verify needs at least one model to check the answer.");
      }
      const typed = draft.checkTokens.trim();
      const limit = Number(typed);
      if (typed !== "" && (!Number.isInteger(limit) || limit < 1 || limit > 200_000)) {
        warnings.push("The checker's token limit is a whole number from 1 to 200000.");
      }
      if (draft.items && !isList(spec)) {
        warnings.push("Only a list answer (a json schema of type array) has items to check.");
      }
      break;
    }
    case "none":
      break;
  }
  return warnings;
}

/** Whether two drafts ask for the same settings, however the tags are typed. */
export function same(a: QualityDraft, b: QualityDraft): boolean {
  return JSON.stringify(fingerprint(a)) === JSON.stringify(fingerprint(b));
}

function fingerprint(draft: QualityDraft) {
  return {
    mode: draft.mode,
    to: tagsOf(draft.to),
    values: [...draft.values].sort(),
    notSure: draft.notSure,
    voters: tagsOf(draft.voters),
    minAgree: draft.minAgree.trim(),
    by: tagsOf(draft.by),
    checkThink: draft.checkThink,
    checkTokens: draft.checkTokens.trim(),
    items: draft.items,
  };
}