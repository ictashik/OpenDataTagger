import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { api, unwrap } from "@/api/client";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { pairingLink, onlyThisComputer } from "./pairing";
import { QrCode } from "./QrCode";

function useSecondsLeft(until: string | undefined): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1_000);
    return () => clearInterval(timer);
  }, []);
  return until ? Math.max(0, Math.round((Date.parse(until) - now) / 1_000)) : 0;
}

function Pairing() {
  const [address, setAddress] = useState(window.location.origin);
  const pair = useMutation({ mutationFn: () => unwrap(api.POST("/api/auth/pair")) });
  const { mutate } = pair;
  // One code per opening, also when effects run twice in development.
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current) return;
    asked.current = true;
    mutate();
  }, [mutate]);
  const left = useSecondsLeft(pair.data?.expires_at);

  if (pair.isError) return <ErrorState error={pair.error} onRetry={() => mutate()} />;
  if (!pair.data) return <LoadingState label="Making a code…" />;

  const link = pairingLink(address, pair.data.code);
  return (
    <div className="grid gap-3">
      <Field
        label="Address the phone can reach"
        error={link ? undefined : "An address starts with http:// or https://."}
      >
        {(control) => (
          <Input {...control} value={address} onChange={(e) => setAddress(e.target.value)} />
        )}
      </Field>
      {onlyThisComputer(address) && (
        <p className="text-attention">
          A phone cannot open this address. Start the server with{" "}
          <code>odt serve --host 0.0.0.0</code> and put this computer’s network address here. Over
          plain HTTP, others on the network can read what is sent.
        </p>
      )}
      {left > 0 ? (
        <>
          {link && <QrCode text={link} label="QR code of the sign-in link" />}
          <p className="text-center">
            Scan it, or open the address on the phone and enter the code
          </p>
          <p className="text-center font-mono text-xl font-semibold tracking-widest">
            {pair.data.code}
          </p>
          <p className="text-center text-muted tabular-nums">
            Works once, for another {Math.floor(left / 60)}:{String(left % 60).padStart(2, "0")}
          </p>
          {link && <p className="text-center text-[11px] break-all text-muted">{link}</p>}
        </>
      ) : (
        <p className="text-center">This code has expired.</p>
      )}
      <Button onClick={() => mutate()} disabled={pair.isPending} className="justify-self-center">
        Make a new code
      </Button>
    </div>
  );
}

/** Opened from the top bar of the computer layout. */
export default function ConnectPhoneDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title="Connect a phone"
        description="The phone shows run status and can pause, resume and stop."
      >
        {open && <Pairing />}
      </DialogContent>
    </Dialog>
  );
}
