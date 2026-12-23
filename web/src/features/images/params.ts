/** A generation request (`images.params`) as a person reads it. */
type Params = Record<string, unknown>;

const text = (value: unknown) =>
  value === undefined || value === null || value === "" ? "—" : String(value);

export function promptOf(params: Params): string {
  return String(params["prompt"] ?? "");
}

export function settingsOf(params: Params): [string, string][] {
  const loras = Array.isArray(params["loras"]) ? (params["loras"] as Params[]) : [];
  const found: [string, string][] = [
    ["size", `${text(params["width"])} × ${text(params["height"])}`],
    ["steps", text(params["steps"])],
    ["guidance", text(params["guidance_scale"])],
    ["scheduler", text(params["scheduler"])],
  ];
  if (loras.length > 0)
    found.push(["add-ons", loras.map((l) => `${text(l["id"])} × ${text(l["scale"])}`).join(", ")]);
  if (params["negative_prompt"]) found.push(["avoid", text(params["negative_prompt"])]);
  return found;
}
