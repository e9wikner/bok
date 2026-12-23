/**
 * Agentens kostnad och träffsäkerhet (modul `skal`, vyn `installningar.agent`).
 *
 * Per månad: vad agenten kostade, totalt och per underlag, hur underlagen i
 * passet gick (bokförda utan människa, kopplade, beslutskort, avstådda), hur många av
 * agentens verifikationer som rättats senare, och vilka modeller som körde.
 * Servern räknar varje siffra (`GET /api/v1/agent/stats`,
 * `services/agent_stats.py`); här formateras de bara.
 */

import apiClient from "@/lib/api";
import { formatBelopp } from "@/lib/skal/format";
import type { VyLage } from "@/lib/skal/vydata";

export const AGENTKOSTNAD_NYCKEL = ["skal", "agentkostnad"] as const;

export interface Modellrad {
  model: string;
  kind: "pass" | "thread" | string;
  runs: number;
  cost_ore: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
}

export interface Manad {
  month: string;
  cost_ore: number;
  pass_cost_ore: number;
  thread_cost_ore: number;
  passes: number;
  thread_turns: number;
  source_cost_ore: number;
  statement_cost_ore: number;
  statement_sessions: number;
  sources: number;
  cost_per_source_ore: number | null;
  cost_per_source_estimated: boolean;
  posted_without_human: number;
  linked: number;
  abstained: number;
  card: number;
  other: number;
  posted_without_human_share: number | null;
  linked_share: number | null;
  abstained_share: number | null;
  card_share: number | null;
  agent_vouchers: number;
  corrected_vouchers: number;
  models: Modellrad[];
}

export const agentkostnadApi = {
  manader: async (): Promise<Manad[]> => {
    const { data } = await apiClient.get<{ months: Manad[] }>(
      "/api/v1/agent/stats",
    );
    return data?.months ?? [];
  },
};

/** Öre → "12,34 kr". Agentens belopp är små, så örena syns. */
export function kronor(ore: number): string {
  return `${formatBelopp(ore)} kr`;
}

/** "2026-11" → "november 2026". */
export function manadText(month: string): string {
  const [ar, man] = month.split("-").map(Number);
  if (!ar || !man) return month;
  return new Date(ar, man - 1, 1).toLocaleDateString("sv-SE", {
    month: "long",
    year: "numeric",
  });
}

/** Andel 0..1 → "25 %"; ingen andel → "–". */
export function procent(andel: number | null): string {
  if (andel === null || andel === undefined) return "–";
  return `${Math.round(andel * 100)} %`;
}

/** "25 % (1 av 4)". */
export function andelText(
  antal: number,
  andel: number | null,
  av: number,
): string {
  if (!av) return "–";
  return `${procent(andel)} (${antal} av ${av})`;
}

/**
 * "3,00 kr (4 underlag)". Passets kostnad för kontoutdragsrader räknas inte
 * in. "≈" när servern fick fördela en äldre körnings kostnad efter antal.
 */
export function perUnderlagText(m: Manad): string {
  if (m.cost_per_source_ore === null) return "–";
  const ungefar = m.cost_per_source_estimated ? "≈ " : "";
  return `${ungefar}${kronor(m.cost_per_source_ore)} (${m.sources} underlag)`;
}

/** "1 av 2". */
export function rattadeText(m: Manad): string {
  if (!m.agent_vouchers) return "inga verifikationer";
  return `${m.corrected_vouchers} av ${m.agent_vouchers}`;
}

/** "claude-x · 3 pass · 12,34 kr" eller "… · 2 trådsvar · …". */
export function modellText(r: Modellrad): string {
  const vad = r.kind === "thread" ? "trådsvar" : "pass";
  return `${r.model} · ${r.runs} ${vad} · ${kronor(r.cost_ore)}`;
}

export function agentkostnadStatus(
  manader: Manad[] | undefined,
  isError: boolean,
  idag: Date = new Date(),
): { text: string; lage: VyLage } {
  if (isError) return { text: "kunde inte läsas", lage: "fel" };
  if (!manader) return { text: "hämtar…", lage: "normal" };
  if (manader.length === 0) return { text: "inga körningar", lage: "tomt" };
  const nu = `${idag.getFullYear()}-${String(idag.getMonth() + 1).padStart(2, "0")}`;
  const denna = manader.find((m) => m.month === nu);
  return {
    text: `${kronor(denna?.cost_ore ?? 0)} denna månad`,
    lage: "normal",
  };
}
