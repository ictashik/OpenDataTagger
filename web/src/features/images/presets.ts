/** v1's size and style presets (AthensMT/tagger_app/utils.py, style_presets.json). */
import styles from "./style_presets.json";

export interface StylePreset {
  name: string;
  negative_prompt: string;
  steps: number | null;
  guidance: number | null;
}

export const STYLE_PRESETS: StylePreset[] = styles;

export const ASPECT_PRESETS = [
  { label: "Square 1:1", width: 512, height: 512 },
  { label: "Portrait 2:3", width: 512, height: 768 },
  { label: "Landscape 3:2", width: 768, height: 512 },
  { label: "Portrait 9:16", width: 576, height: 1024 },
  { label: "Landscape 16:9", width: 1024, height: 576 },
  { label: "Wide 16:9 (XL)", width: 1344, height: 768 },
] as const;
