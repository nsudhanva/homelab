import type { Account, TrackerCard } from "./api";

const money0 = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const money2 = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

export function money(value: number): string {
  return Number.isInteger(value) ? money0.format(value) : money2.format(value);
}

export function signedMoney(value: number): string {
  return `${value > 0 ? "+" : value < 0 ? "−" : ""}${money2.format(Math.abs(value))}`;
}

export function shortDate(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

export function relativeTime(iso: string): string {
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (seconds < 90) return "just now";
  const minutes = seconds / 60;
  if (minutes < 60) return `${Math.round(minutes)}m ago`;
  const hours = minutes / 60;
  if (hours < 36) return `${Math.round(hours)}h ago`;
  return `${Math.round(hours / 24)}d ago`;
}

export function holderLabel(account: Account): string {
  const parts = [account.holder, account.last4 ? `•• ${account.last4}` : null].filter(Boolean);
  return parts.join(" · ") || account.name;
}

/** Credits captured in the card's fee year, or in this calendar year when the fee year is unknown. */
export function feeYearCaptured(card: TrackerCard): number {
  return card.fee.year_start ? card.fee.year_captured : card.year_captured;
}

/** "Annual fee $795 + Authorized user card $195" when the yearly cost has more than the annual fee. */
export function feeBreakdown(card: TrackerCard): string | null {
  const fees = card.fees ?? [];
  if (fees.length === 0 || (fees.length === 1 && fees[0].name === "Annual fee")) return null;
  return fees.map((f) => `${f.name} ${money(f.amount)}`).join(" + ");
}

/** The name of the fee whose posting date sets the fee year. */
export function feeName(card: TrackerCard): string {
  const fees = card.fees ?? [];
  return fees.length === 0 || fees.some((f) => f.name === "Annual fee") ? "Annual fee" : fees[0].name;
}

const ISSUER_ACCENT: Record<string, string> = {
  "American Express": "from-amber-400 to-yellow-600",
  Chase: "from-sky-500 to-blue-700",
  Discover: "from-orange-400 to-orange-600",
};

export function issuerAccent(issuer: string): string {
  return ISSUER_ACCENT[issuer] ?? "from-zinc-400 to-zinc-600";
}

export function shortCard(name: string): string {
  return name
    .replace(/^American Express /, "Amex ")
    .replace(/ Card$/, "")
    .replace(/^Chase /, "")
    .replace(/ Cash Back$/, "");
}

export function longDate(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

export function monthYear(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", year: "numeric" });
}

/** The last month inside a half-open range that ends on ``endIso``. */
export function monthBefore(endIso: string): string {
  const d = new Date(`${endIso}T00:00:00`);
  d.setDate(0);
  return d.toLocaleDateString("en-US", { month: "short", year: "numeric" });
}

export const MONTH_NAMES = [
  "January", "February", "March", "April", "May", "June",
  "July", "August", "September", "October", "November", "December",
];
