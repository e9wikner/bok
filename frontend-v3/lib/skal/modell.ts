/**
 * Modell och leverantör (modul `skal`, vyn `installningar.modell`).
 *
 * Vilken modell agenten kör på väljs här, inte i `bok.env`. Leverantören är
 * modellens gateway (OpenCode Zen eller Go); servern lagrar ett modell-id och
 * räknar ut leverantören ur det (`GET`/`PUT /api/v1/agent/model`,
 * `services/llm_selection.py`). Nycklarna ligger kvar i miljön och visas
 * aldrig, bara om leverantörens nyckel är satt.
 */

import apiClient from "@/lib/api";
import type { VyLage } from "@/lib/skal/vydata";

export const MODELL_NYCKEL = ["skal", "modell"] as const;

export interface Modellval {
  model: string;
  name: string;
  provider: string;
  provider_label: string;
  protocol: string;
  input_ore_per_million_tokens: number;
  output_ore_per_million_tokens: number;
  key_configured: boolean;
}

/** Var listan över valbara modeller kommer ifrån (migration 062). */
export interface Modellista {
  /** `builtin`: tabellen i koden, ingen uppdatering har gjorts än. Annars adressen den hämtades från. */
  source: string;
  refreshed_at: string | null;
  refreshed_by: string | null;
}

/** Vad en uppdatering av modellistan ändrade. */
export interface Listandring {
  models: number;
  added: string[];
  removed: string[];
  repriced: string[];
  fallback_missing: boolean;
}

export interface Modellstatus {
  catalog: Modellista;
  model: string;
  /** `retired`: den sparade modellen finns inte längre i prislistan, så servern kör reservmodellen (`model`). */
  source: "chosen" | "default" | "retired";
  retired_model: string | null;
  set_by: string | null;
  set_at: string | null;
  runtime_enabled: boolean;
  options: Modellval[];
}

export const modellApi = {
  hamta: async (): Promise<Modellstatus> => {
    const { data } = await apiClient.get<Modellstatus>("/api/v1/agent/model");
    return data;
  },
  spara: async (model: string): Promise<Modellstatus> => {
    const { data } = await apiClient.put<Modellstatus>("/api/v1/agent/model", { model });
    return data;
  },
  uppdateraLista: async (): Promise<Modellstatus & { changes: Listandring }> => {
    const { data } = await apiClient.post<Modellstatus & { changes: Listandring }>("/api/v1/agent/models/refresh");
    return data;
  },
};

/** "Hämtad 15 dec 2026 av stefan" eller att den inbyggda listan gäller. */
export function listaText(l: Modellista | undefined): string {
  if (!l || l.source === "builtin" || !l.refreshed_at) {
    return "Den inbyggda listan gäller. Den har inte uppdaterats från leverantörerna än.";
  }
  const dag = new Date(l.refreshed_at).toLocaleDateString("sv-SE", { day: "numeric", month: "short", year: "numeric" });
  return `Hämtad från leverantörernas katalog ${dag} av ${l.refreshed_by}.`;
}

/** Vad uppdateringen gjorde, i en mening. */
export function andringText(c: Listandring): string {
  const delar: string[] = [];
  if (c.added.length) delar.push(`${c.added.length} nya (${c.added.map(kortNamn).join(", ")})`);
  if (c.removed.length) delar.push(`${c.removed.length} borttagna (${c.removed.map(kortNamn).join(", ")})`);
  if (c.repriced.length) delar.push(`${c.repriced.length} med nytt pris`);
  const text = delar.length
    ? `Listan har ${c.models} modeller: ${delar.join(", ")}.`
    : `Listan är oförändrad: ${c.models} modeller.`;
  return c.fallback_missing ? `${text} Serverns reservmodell finns inte längre, så välj en modell.` : text;
}

/** "opencode-go/glm-5.3" → "glm-5.3". */
export function kortNamn(model: string): string {
  return model.slice(model.indexOf("/") + 1);
}

// --- Jämförelsen (scripts/model_eval.py, GET/POST /api/v1/agent/model-eval) ---

export const JAMFORELSE_NYCKEL = ["skal", "modell", "jamforelse"] as const;

export type Utfall =
  | "correct"
  | "right_rows_wrong_date"
  | "right_accounts_wrong_amounts"
  | "wrong"
  | "no_booking"
  | "error";

export interface Jamforelsemodell {
  model: string;
  runs: number;
  counts: Record<Utfall, number>;
  seconds_per_case: number;
  input_tokens_per_case: number;
  output_tokens_per_case: number;
  reasoning_tokens_per_case: number;
  cost_ore_per_case: number;
  gateway_cost_ore_per_case: number;
  verdicts: Record<string, Utfall>;
}

export interface Ogonblicksbild {
  name: string;
  frozen_at: string | null;
  repo_commit: string | null;
  instructions_version: number | null;
  cases: { id: string; filename: string; verified: boolean }[];
  models: Jamforelsemodell[];
  input_tokens_per_case: number;
  output_tokens_per_case: number;
}

export interface Jamforelsekorning {
  id: string;
  snapshot: string;
  models: string[];
  started_by: string;
  started_at: string;
  finished_at: string | null;
  running: boolean;
  failed: boolean;
  log_tail: string | null;
  done: number;
  total: number;
}

export interface Jamforelse {
  snapshots: string[];
  snapshot: Ogonblicksbild | null;
  run: Jamforelsekorning | null;
}

export const jamforelseApi = {
  hamta: async (snapshot?: string): Promise<Jamforelse> => {
    const { data } = await apiClient.get<Jamforelse>("/api/v1/agent/model-eval", {
      params: snapshot ? { snapshot } : undefined,
    });
    return data;
  },
  starta: async (b: { models: string[]; snapshot?: string; force: boolean }): Promise<Jamforelsekorning> => {
    const { data } = await apiClient.post<Jamforelsekorning>("/api/v1/agent/model-eval/runs", b);
    return data;
  },
};

export const UTFALL_TECKEN: Record<Utfall, string> = {
  correct: "✓",
  right_rows_wrong_date: "≈d",
  right_accounts_wrong_amounts: "≈b",
  wrong: "✗",
  no_booking: "–",
  error: "E",
};

/** Fall som en körning av `model` skulle köra: de utan resultat eller med fel, eller alla med `omKor`. */
export function kvarAttKora(snap: Ogonblicksbild, model: string, omKor: boolean): number {
  if (omKor) return snap.cases.length;
  const m = snap.models.find((x) => x.model === model);
  const klara = m ? Object.values(m.verdicts).filter((v) => v !== "error").length : 0;
  return Math.max(snap.cases.length - klara, 0);
}

/**
 * Uppskattad kostnad i öre för att köra `model` på `fall` fall: modellens egen
 * snittkostnad om den körts förut, annars ögonblicksbildens snittokens gånger
 * modellens pris.
 */
export function uppskattadKostnad(snap: Ogonblicksbild, val: Modellval, fall: number): number {
  const m = snap.models.find((x) => x.model === val.model);
  const perFall =
    m && m.cost_ore_per_case > 0
      ? m.cost_ore_per_case
      : (snap.input_tokens_per_case * val.input_ore_per_million_tokens +
          snap.output_tokens_per_case * val.output_ore_per_million_tokens) /
        1_000_000;
  return perFall * fall;
}

/** Öre → "ca 3 kr" / "under 1 kr". */
export function kronorUngefar(ore: number): string {
  if (ore < 100) return "under 1 kr";
  return `ca ${Math.round(ore / 100)} kr`;
}

export interface Leverantor {
  key: string;
  etikett: string;
}

/** Leverantörerna i den ordning modellerna står i tabellen, utan dubbletter. */
export function leverantorer(options: Modellval[]): Leverantor[] {
  const sedda = new Map<string, string>();
  for (const o of options) if (!sedda.has(o.provider)) sedda.set(o.provider, o.provider_label);
  return [...sedda].map(([key, etikett]) => ({ key, etikett }));
}

export function modellerFor(options: Modellval[], leverantor: string): Modellval[] {
  return options.filter((o) => o.provider === leverantor);
}

/** Öre per miljon tokens → "20 kr". Priserna är hela eller halva kronor. */
function perMiljon(ore: number): string {
  const kr = ore / 100;
  return `${Number.isInteger(kr) ? kr : kr.toFixed(2).replace(".", ",")} kr`;
}

/** "in 20 kr · ut 100 kr per miljon tokens". */
export function prisText(v: Modellval): string {
  return `in ${perMiljon(v.input_ore_per_million_tokens)} · ut ${perMiljon(v.output_ore_per_million_tokens)} per miljon tokens`;
}

/** Det som är fel med ett val, eller null: nyckeln saknas hos leverantören. */
export function valVarning(v: Modellval | undefined): string | null {
  if (v && !v.key_configured) {
    return "Leverantörens nyckel är inte satt i servern, så agenten kan inte köra på den här modellen än.";
  }
  return null;
}

export function modellStatus(
  s: Modellstatus | undefined,
  isError: boolean,
): { text: string; lage: VyLage } {
  if (isError) return { text: "kunde inte läsas", lage: "fel" };
  if (!s) return { text: "hämtar…", lage: "normal" };
  if (s.source === "retired") return { text: "välj en ny modell", lage: "fel" };
  const val = s.options.find((o) => o.model === s.model);
  return { text: val ? val.name : s.model, lage: "normal" };
}
