/**
 * The image settings of a column: the panel's text fields, and `extra.image`
 * (DESIGN §22). The ranges are the server's (domain/extra.py); it checks again
 * when a run is made.
 */
import { STYLE_PRESETS, type StylePreset } from "./presets";

export interface LoraDraft {
  id: string;
  scale: string;
}

export interface ImageDraft {
  /** The column makes images. */
  enabled: boolean;
  model: string;
  scheduler: string;
  negativePrompt: string;
  width: string;
  height: string;
  steps: string;
  guidance: string;
  /** Empty: a new one every time. */
  seed: string;
  numImages: string;
  loras: LoraDraft[];
  nameFrom: string;
  format: "png" | "jpg";
}

export type Extra = Record<string, unknown>;

/** What a setting is when nothing says otherwise. */
const DEFAULTS = {
  model: "",
  scheduler: "default",
  negative_prompt: "",
  width: 512,
  height: 512,
  steps: 30,
  guidance: 7.5,
  num_images: 1,
  name_from: "",
  format: "png",
} as const;

/** v1's keys for the same settings; a column saved here drops them. */
const V1_KEYS = ["ImageParams", "ImageNaming", "ImageFormat"] as const;

function object(value: unknown): Extra | null {
  if (typeof value === "string") {
    try {
      return object(JSON.parse(value));
    } catch {
      return null;
    }
  }
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Extra)
    : null;
}

/** What the column holds now: `extra.image`, or what the v1 import stored. */
function stored(extra: Extra): Extra | null {
  const image = object(extra["image"]);
  if (image) return image;
  if (!String(extra["ImageParams"] ?? "").trim()) return null;
  const old = object(extra["ImageParams"]) ?? {};
  const loras =
    Array.isArray(old["loras"]) && old["loras"].length > 0
      ? old["loras"]
      : old["lora"]
        ? [{ id: old["lora"], scale: old["lora_scale"] }]
        : [];
  return { ...old, loras, name_from: extra["ImageNaming"], format: extra["ImageFormat"] };
}

const given = (value: unknown, otherwise: string | number) =>
  String(value === undefined || value === null || value === "" ? otherwise : value);

export function draftFrom(extra: Extra): ImageDraft {
  const image = stored(extra);
  const from = image ?? {};
  const seed = given(from["seed"], "");
  const loras = Array.isArray(from["loras"]) ? from["loras"] : [];
  const format = given(from["format"], DEFAULTS.format).trim().toLowerCase();
  return {
    enabled: image !== null,
    model: given(from["model"], DEFAULTS.model),
    scheduler: given(from["scheduler"], DEFAULTS.scheduler),
    negativePrompt: given(from["negative_prompt"], DEFAULTS.negative_prompt),
    width: given(from["width"], DEFAULTS.width),
    height: given(from["height"], DEFAULTS.height),
    steps: given(from["steps"], DEFAULTS.steps),
    guidance: given(from["guidance"], DEFAULTS.guidance),
    seed: Number(seed) === -1 ? "" : seed,
    numImages: given(from["num_images"], DEFAULTS.num_images),
    loras: loras.map((lora) => ({
      id: given(object(lora)?.["id"], ""),
      scale: given(object(lora)?.["scale"], 1),
    })),
    nameFrom: given(from["name_from"], DEFAULTS.name_from),
    format: format === "jpg" || format === "jpeg" ? "jpg" : "png",
  };
}

export type ImageErrors = Partial<
  Record<"model" | "width" | "height" | "steps" | "guidance" | "seed" | "numImages" | "loras", string>
>;

function within(value: string, low: number, high: number): number | null {
  const found = value.trim() === "" ? NaN : Number(value);
  return Number.isFinite(found) && found >= low && found <= high ? found : null;
}

function whole(value: string, low: number, high: number): number | null {
  const found = within(value, low, high);
  return found !== null && Number.isInteger(found) ? found : null;
}

export function errorsOf(draft: ImageDraft): ImageErrors {
  if (!draft.enabled) return {};
  const errors: ImageErrors = {};
  const range = (low: number, high: number) => `A whole number from ${low} to ${high}.`;
  if (!draft.model.trim()) errors.model = "Choose the image model.";
  if (whole(draft.width, 64, 4096) === null) errors.width = range(64, 4096);
  if (whole(draft.height, 64, 4096) === null) errors.height = range(64, 4096);
  if (whole(draft.steps, 1, 500) === null) errors.steps = range(1, 500);
  if (within(draft.guidance, 0, 100) === null) errors.guidance = "A number from 0 to 100.";
  if (draft.seed.trim() && whole(draft.seed, 0, 2 ** 32 - 1) === null)
    errors.seed = "A whole number from 0 to 4294967295, or empty.";
  if (whole(draft.numImages, 1, 16) === null) errors.numImages = range(1, 16);
  if (draft.loras.some((lora) => !lora.id || within(lora.scale, -10, 10) === null))
    errors.loras = "Each add-on needs a model and a strength from -10 to 10.";
  return errors;
}

/**
 * The column's `extra` as saving the draft leaves it. Other settings are kept,
 * except quality and reference lookups, which an image column cannot have. Call
 * it only when `errorsOf` found nothing.
 */
export function extraFrom(extra: Extra, draft: ImageDraft): Extra {
  const next: Extra = { ...extra };
  const before = stored(extra);
  for (const key of V1_KEYS) delete next[key];
  if (!draft.enabled) {
    delete next["image"];
    return next;
  }
  delete next["quality"];
  delete next["retrieval"];
  delete next["RetrievalConfig"];
  next["image"] = {
    model: draft.model.trim(),
    negative_prompt: draft.negativePrompt,
    width: Number(draft.width),
    height: Number(draft.height),
    steps: Number(draft.steps),
    guidance: Number(draft.guidance),
    seed: draft.seed.trim() ? Number(draft.seed) : null,
    num_images: Number(draft.numImages),
    loras: draft.loras.map((lora) => ({ id: lora.id, scale: Number(lora.scale) })),
    scheduler: draft.scheduler || DEFAULTS.scheduler,
    name_from: draft.nameFrom || null,
    format: draft.format,
    // Make-and-check is set elsewhere (a plan); saving here keeps it.
    ...(before?.["check"] ? { check: before["check"] } : {}),
  };
  return next;
}

/** The preset whose text and numbers the draft holds, if any. */
export function presetOf(draft: ImageDraft): StylePreset | undefined {
  return STYLE_PRESETS.find(
    (preset) =>
      preset.negative_prompt !== "" &&
      preset.negative_prompt === draft.negativePrompt &&
      (preset.steps === null || preset.steps === Number(draft.steps)) &&
      (preset.guidance === null || preset.guidance === Number(draft.guidance)),
  );
}

/** As v1 applied one: what it says is filled in, what it leaves out is kept. */
export function withPreset(draft: ImageDraft, name: string): ImageDraft {
  const preset = STYLE_PRESETS.find((p) => p.name === name);
  if (!preset) return draft;
  // "None" takes a preset's text out again, never the person's own.
  const wasPreset = STYLE_PRESETS.some(
    (p) => p.negative_prompt !== "" && p.negative_prompt === draft.negativePrompt,
  );
  return {
    ...draft,
    negativePrompt: preset.negative_prompt || (wasPreset ? "" : draft.negativePrompt),
    steps: preset.steps === null ? draft.steps : String(preset.steps),
    guidance: preset.guidance === null ? draft.guidance : String(preset.guidance),
  };
}
