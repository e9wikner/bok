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

export interface Modellstatus {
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
};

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
