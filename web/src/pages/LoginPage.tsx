/**
 * Sign in with the admin token, or with a pairing code. A pairing link is
 * `/login#code=…`: the code stays in the fragment, which is never sent to the
 * server or written to its access log.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useLocation, useNavigate, useSearchParams } from "react-router";
import { ApiError, request } from "@/api/client";
import { InlineError } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { ThemeSwitch } from "@/theme/ThemeSwitch";
import { safeNext } from "./safeNext";

type Kind = "token" | "code";

function refusal(kind: Kind): string {
  return kind === "code"
    ? "That code was not accepted. A code works once and expires after 5 minutes."
    : "That token was not accepted.";
}

export default function LoginPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [params] = useSearchParams();
  const queryClient = useQueryClient();
  const [pairingCode] = useState(() => new URLSearchParams(location.hash.slice(1)).get("code"));
  const [kind, setKind] = useState<Kind>(pairingCode ? "code" : "token");
  const [value, setValue] = useState("");
  const next = safeNext(params.get("next"));

  const login = useMutation({
    mutationFn: async ({ kind, value }: { kind: Kind; value: string }) => {
      try {
        // T20 adds this route; until then it has no generated type.
        await request("POST", "/api/auth/login", { [kind]: value });
      } catch (error) {
        if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
          throw new ApiError(error.status, refusal(kind));
        }
        throw error;
      }
    },
    onSuccess: () => {
      queryClient.clear();
      void navigate(next, { replace: true });
    },
  });

  // A code works once, so send it once (effects run twice in development).
  const sent = useRef(false);
  const { mutate } = login;
  useEffect(() => {
    if (!pairingCode || sent.current) return;
    sent.current = true;
    void navigate({ pathname: location.pathname, search: location.search }, { replace: true });
    mutate({ kind: "code", value: pairingCode });
  }, [pairingCode, mutate, navigate, location.pathname, location.search]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (value.trim()) login.mutate({ kind, value: value.trim() });
  };

  const other: Kind = kind === "token" ? "code" : "token";

  return (
    <main className="grid min-h-dvh content-center justify-items-center gap-4 p-4 font-sans text-sm">
      <form
        onSubmit={submit}
        className="grid w-full max-w-sm gap-4 rounded-xl border border-line bg-panel p-5"
      >
        <div>
          <h1 className="text-lg font-semibold">
            Open<span className="text-accent">Data</span>Tagger
          </h1>
          <p className="text-muted">Sign in to this server.</p>
        </div>
        <Field
          label={kind === "token" ? "Admin token" : "Pairing code"}
          hint={
            kind === "token"
              ? "Printed when the server first started, and kept in the file “token” in its data directory."
              : "Shown under “Connect a phone” on a signed-in computer."
          }
        >
          {(control) => (
            <Input
              {...control}
              key={kind}
              type={kind === "token" ? "password" : "text"}
              name={kind}
              autoComplete={kind === "token" ? "current-password" : "one-time-code"}
              autoCapitalize="none"
              spellCheck={false}
              required
              value={value}
              onChange={(event) => setValue(event.target.value)}
              className="font-mono"
            />
          )}
        </Field>
        <InlineError error={login.error} />
        <Button type="submit" variant="primary" size="lg" disabled={login.isPending}>
          {login.isPending ? "Signing in…" : "Sign in"}
        </Button>
        <Button
          variant="ghost"
          onClick={() => {
            setKind(other);
            setValue("");
            login.reset();
          }}
        >
          {other === "code" ? "Use a pairing code instead" : "Use the admin token instead"}
        </Button>
      </form>
      <ThemeSwitch />
    </main>
  );
}
