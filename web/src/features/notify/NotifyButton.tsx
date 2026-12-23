/**
 * "Tell me when a run finishes, fails or waits." While it is on, the page asks
 * for the run statuses every few seconds, in a background tab too.
 */
import { useQuery } from "@tanstack/react-query";
import { Bell, BellOff } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api, unwrap } from "@/api/client";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { newsOf, type News, type Seen } from "./news";

const KEY = "odt.notify";
export const POLL_MS = 5_000;

function useWatch(on: boolean, show: (news: News) => void): void {
  const status = useQuery({
    queryKey: ["notify", "status"],
    queryFn: () => unwrap(api.GET("/api/status")),
    enabled: on,
    refetchInterval: POLL_MS,
    refetchIntervalInBackground: true,
    staleTime: 0,
    gcTime: 0,
  });
  const seen = useRef<{ runs: Seen; since: number } | null>(null);
  const latest = useRef(show);
  useEffect(() => {
    latest.current = show;
  });
  useEffect(() => {
    if (!on) seen.current = null;
  }, [on]);
  useEffect(() => {
    if (!on || !status.data) return;
    const held = seen.current;
    // The first answer is how things stand, not news.
    if (held) newsOf(held.runs, status.data.runs, held.since).forEach(latest.current);
    seen.current = {
      runs: new Map(status.data.runs.map((run) => [run.id, run.status])),
      since: held?.since ?? Date.now(),
    };
  }, [on, status.data]);
}

export function NotifyButton() {
  const supported = "Notification" in window;
  const [wanted, setWanted] = useState(() => window.localStorage.getItem(KEY) === "on");
  const [refused, setRefused] = useState(false);
  const navigate = useNavigate();
  const on = supported && wanted && window.Notification.permission === "granted";

  useWatch(on, ({ runId, title, body }) => {
    // A second notice about a run replaces the first.
    const shown = new window.Notification(title, { body, tag: runId });
    shown.onclick = () => {
      window.focus();
      void navigate(`/runs/${runId}`);
      shown.close();
    };
  });

  if (!supported) return null;

  const set = (value: boolean) => {
    window.localStorage.setItem(KEY, value ? "on" : "off");
    setWanted(value);
  };
  const toggle = async () => {
    if (on) return set(false);
    const permission = await window.Notification.requestPermission();
    if (permission === "granted") set(true);
    else setRefused(true);
  };
  const label = on ? "Stop notifying me about runs" : "Notify me about runs";
  const Icon = on ? Bell : BellOff;

  return (
    <>
      <Button
        variant="ghost"
        size="sm"
        title={label}
        aria-label="Notify me about runs"
        aria-pressed={on}
        onClick={() => void toggle()}
        className="py-1"
      >
        <Icon aria-hidden className={on ? "size-3.5 text-accent" : "size-3.5"} />
      </Button>
      <Dialog open={refused} onOpenChange={setRefused}>
        <DialogContent
          title="Notifications are blocked"
          description="This browser does not allow notifications for this page. Browsers allow them only on localhost or over HTTPS; you may also have refused them before, which the browser's site settings can change."
        />
      </Dialog>
    </>
  );
}
