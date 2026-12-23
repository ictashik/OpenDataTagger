/** Hours and start times as the screens write them (DESIGN §24). */
import type { components } from "@/api/client";

export type HoursWindow = components["schemas"]["WindowOut"];

export const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const EVERY_DAY = [0, 1, 2, 3, 4, 5, 6];

/** A window as the form holds it. */
export interface Draft {
  from: string;
  to: string;
  days: number[];
}

export const NIGHT: Draft = { from: "22:00", to: "07:00", days: EVERY_DAY };

export function toDraft({ from, to, days }: HoursWindow): Draft {
  return { from, to: to === "24:00" ? "00:00" : to, days: days ?? EVERY_DAY };
}

export function fromDraft({ from, to, days }: Draft): HoursWindow {
  return {
    days: days.length === 7 ? null : [...days].sort(),
    from,
    // A time field cannot say 24:00; as an end, 00:00 means the same.
    to: to === "00:00" ? "24:00" : to,
  };
}

/** Why the server would refuse the window; null when it would not. */
export function problemOf({ from, to, days }: Draft): string | null {
  if (!from || !to) return "Give both times.";
  if (from === to && from !== "00:00") return "It starts and ends at the same time.";
  if (days.length === 0) return "Tick at least one day.";
  return null;
}

/** "Mon–Fri", "Sat, Sun". */
function daysInWords(days: number[]): string {
  const spans: [number, number][] = [];
  for (const day of days) {
    const last = spans.at(-1);
    if (last && last[1] === day - 1) last[1] = day;
    else spans.push([day, day]);
  }
  return spans
    .map(([a, b]) => (b - a > 1 ? `${DAYS[a]}–${DAYS[b]}` : DAYS.slice(a, b + 1).join(", ")))
    .join(", ");
}

export function windowInWords({ from, to, days }: HoursWindow): string {
  return days ? `${daysInWords(days)} ${from}–${to}` : `${from}–${to}`;
}

/** The server's clock, from its own words, not moved to this computer's zone. */
export const clockOf = (now: string) => `${now.slice(11, 16)} (UTC${now.slice(-6)})`;

/** Why a machine is closed, shorter: the date only when it is another day's. */
export function closedInWords(closed: string, now: string): string {
  return closed
    .replace(/^outside its hours/, "closed")
    .replace(
      /(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})(?::\d{2})?[+-]\d{2}:\d{2}/,
      (_, day: string, time: string) => (day === now.slice(0, 10) ? time : `${day} ${time}`),
    );
}

const two = (n: number) => String(n).padStart(2, "0");

/** What a `datetime-local` field holds for an instant, on this computer's clock. */
export function fieldValue(at: Date): string {
  const day = `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())}`;
  return `${day}T${two(at.getHours())}:${two(at.getMinutes())}`;
}

/** 22:00 today, or tomorrow when that has passed. */
export function tonight(now = new Date()): string {
  const at = new Date(now);
  at.setHours(22, 0, 0, 0);
  if (at <= now) at.setDate(at.getDate() + 1);
  return fieldValue(at);
}

/** The field's time as the server takes it, or why not. null: start now. */
export function startAfter(
  value: string | null,
  now = new Date(),
): { start: string | null; problem: string | null } {
  if (value === null) return { start: null, problem: null };
  const at = new Date(value);
  if (!value || Number.isNaN(at.getTime())) return { start: null, problem: "Give a date and time." };
  if (at <= now) return { start: null, problem: "That time has passed." };
  return { start: at.toISOString(), problem: null };
}
