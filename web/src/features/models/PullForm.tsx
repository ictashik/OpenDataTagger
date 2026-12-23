import { useId, useRef, useState, type FormEvent, type RefObject } from "react";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input, Select } from "@/components/ui/input";
import { usePull, type DownloadKind, type HostModel } from "./data";

export interface Draft {
  name: string;
  kind: DownloadKind;
}

/**
 * Pull by name from an Ollama server, or download a repository through an image
 * server. A token is typed for one request and then forgotten.
 */
export function PullForm({
  hostId,
  image,
  draft,
  onDraft,
  suggestions,
  tokenInput,
}: {
  hostId: string;
  /** An image server: repositories, LoRAs and a token. */
  image: boolean;
  draft: Draft;
  onDraft: (draft: Draft) => void;
  suggestions: HostModel[];
  tokenInput: RefObject<HTMLInputElement | null>;
}) {
  const listId = useId();
  const [token, setToken] = useState("");
  const secret = useRef("");
  const pull = usePull(hostId);
  const name = draft.name.trim();
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!name || pull.isPending) return;
    secret.current = token.trim();
    setToken("");
    const once = () => {
      const value = secret.current;
      secret.current = "";
      return value;
    };
    pull.mutate(
      { name, kind: draft.kind, secret: once },
      { onSuccess: () => onDraft({ ...draft, name: "" }) },
    );
  };
  return (
    <form
      aria-label={image ? "Download from the model hub" : "Pull a model"}
      onSubmit={submit}
      className="grid content-start gap-2 rounded-lg border border-line bg-panel p-3"
    >
      <h2 className="font-sans font-semibold">
        {image ? "Download from the model hub" : "Pull a model"}
      </h2>
      <div
        className={
          image
            ? "grid items-start gap-2 sm:grid-cols-[2fr_10rem_1fr]"
            : "grid items-start gap-2 sm:max-w-md"
        }
      >
        <Field
          label={image ? "Repository id" : "Model name"}
          hint={image ? "For example organisation/model." : "For example llama3.2:3b."}
        >
          {(control) => (
            <Input
              {...control}
              list={listId}
              autoComplete="off"
              spellCheck={false}
              value={draft.name}
              onChange={(e) => onDraft({ ...draft, name: e.target.value })}
            />
          )}
        </Field>
        {image && (
          <>
            <Field label="What it is">
              {(control) => (
                <Select
                  {...control}
                  value={draft.kind}
                  onChange={(e) => onDraft({ ...draft, kind: e.target.value as DownloadKind })}
                >
                  <option value="model">image model</option>
                  <option value="lora">LoRA</option>
                </Select>
              )}
            </Field>
            <Field
              label="Access token"
              hint="Only for a gated repository. Sent to this image server once; ODT keeps no copy."
            >
              {(control) => (
                <Input
                  {...control}
                  ref={tokenInput}
                  type="password"
                  autoComplete="off"
                  spellCheck={false}
                  value={token}
                  onChange={(e) => setToken(e.target.value)}
                />
              )}
            </Field>
          </>
        )}
      </div>
      <datalist id={listId}>
        {suggestions
          .filter((model) => !image || (model.kind === "lora") === (draft.kind === "lora"))
          .map((model) => (
            <option key={model.name} value={model.name}>
              {model.label}
            </option>
          ))}
      </datalist>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" variant="primary" disabled={!name || pull.isPending}>
          {image ? "Download" : "Pull"}
        </Button>
        <InlineError error={pull.error} />
      </div>
    </form>
  );
}
