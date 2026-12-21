/**
 * Fakturaformuläret i Fakturor (modul `skal`).
 *
 * Människan skriver en faktura direkt i vyn: kund, rader ur artiklarna,
 * datum och nummer. Formuläret sparar bara ett **utkast**
 * (`POST /invoice-drafts`, eller `POST /invoice-drafts/{id}/replace` för ett
 * som finns). Att utfärda är samma tryck som i kortet
 * (`POST /invoice-drafts/{id}/issue`), och bara en inloggad människa kan
 * göra det. Agentens förslag öppnas i samma formulär; sparat ersätter det
 * förslaget i tråden (servern), aldrig i stället för det.
 *
 * Summorna här är en förhandsvisning. Servern räknar om vid sparningen, och
 * det är serverns belopp som står på raden efteråt.
 */

import apiClient from "@/lib/api";
import { type Artikel, type Kund, kronorTillOre } from "@/lib/skal/kunder";

export { kronorTillOre };

// ─── Formulärets data ─────────────────────────────────────────────────────

export interface FormRad {
  /** Klientens nyckel för React, aldrig till servern. */
  nyckel: string;
  artikelId: string | null;
  text: string;
  /** Antal som text, "7,5". */
  antal: string;
  enhet: string;
  /** Pris per enhet i kronor, som text, exkl. moms. */
  pris: string;
  moms: string;
  konto: string;
  /** Radens egen leverans, ur ett befintligt utkast; följer med oförändrad. */
  leverans?: { from: string | null; to: string | null; manad: string | null };
}

export interface FakturaForm {
  kundId: string;
  /** YYYY-MM-DD. */
  datum: string;
  nummer: string;
  referens: string;
  /**
   * Betalningsvillkor i dagar, som text. Förifyllt med kundens; kan ändras
   * per faktura. Förfallodagen är fakturadatum plus villkoret.
   */
  villkor: string;
  rader: FormRad[];
}

let raknare = 0;
const nyNyckel = () => `rad-${++raknare}`;

export function tomRad(): FormRad {
  return { nyckel: nyNyckel(), artikelId: null, text: "", antal: "1", enhet: "st", pris: "", moms: "MP1", konto: "3011" };
}

export function radFranArtikel(a: Artikel, antal = "1"): FormRad {
  return {
    nyckel: nyNyckel(),
    artikelId: a.id,
    text: a.name,
    antal,
    enhet: a.unit,
    pris: oreTillKronorText(a.unit_price),
    moms: a.vat_code,
    konto: a.revenue_account,
  };
}

export function idag(): string {
  return new Date().toLocaleDateString("sv-SE");
}

export function nyttForm(nummer = ""): FakturaForm {
  return { kundId: "", datum: idag(), nummer, referens: "", villkor: "30", rader: [tomRad()] };
}

// ─── Tal ──────────────────────────────────────────────────────────────────

/** "7,5" → 750 (hundradelar), eller null. Högst två decimaler, större än noll. */
export function antalCenti(text: string): number | null {
  const t = text.replace(/\s/g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(t)) return null;
  const centi = Math.round(Number(t) * 100);
  return centi > 0 ? centi : null;
}

/** 95050 → "950,50"; 95000 → "950". */
export function oreTillKronorText(ore: number): string {
  return ore % 100 === 0 ? String(ore / 100) : (ore / 100).toFixed(2).replace(".", ",");
}

const MOMSSATS: Record<string, number> = { MP1: 0.25, MP2: 0.12, MP3: 0.06, MF: 0 };

/** Radens belopp exkl. moms i öre, eller null om antal eller pris saknas. */
export function radBelopp(rad: FormRad): number | null {
  const centi = antalCenti(rad.antal);
  const pris = kronorTillOre(rad.pris);
  if (centi === null || pris === null) return null;
  return Math.round((centi * pris) / 100);
}

export interface Summor {
  exklMoms: number;
  moms: number;
  attBetala: number;
}

export function summor(rader: FormRad[]): Summor {
  let exklMoms = 0;
  let moms = 0;
  for (const rad of rader) {
    const belopp = radBelopp(rad);
    if (belopp === null) continue;
    exklMoms += belopp;
    moms += Math.round(belopp * (MOMSSATS[rad.moms] ?? 0));
  }
  return { exklMoms, moms, attBetala: exklMoms + moms };
}

/** Förfallodagen: fakturadatum plus villkoret i dagar. */
export function forfallodag(datum: string, dagar: number): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(datum)) return "";
  const d = new Date(`${datum}T12:00:00`);
  d.setDate(d.getDate() + dagar);
  return d.toLocaleDateString("sv-SE");
}

// ─── Kontroll och request ─────────────────────────────────────────────────

/** Första felet att visa, eller null. Servern kontrollerar resten. */
export function validera(form: FakturaForm): string | null {
  if (!form.kundId) return "Välj en kund.";
  if (!/^\d{4}-\d{2}-\d{2}$/.test(form.datum)) return "Fakturadatum är ett datum.";
  if (!form.nummer.trim()) return "Fakturan behöver ett nummer.";
  if (!/^[A-Za-z0-9-]{1,32}$/.test(form.nummer.trim())) {
    return "Fakturanumret får bara ha bokstäver, siffror och bindestreck.";
  }
  if (form.rader.length === 0) return "Fakturan behöver minst en rad.";
  for (const [i, rad] of form.rader.entries()) {
    const nr = form.rader.length > 1 ? ` på rad ${i + 1}` : "";
    if (!rad.text.trim()) return `Skriv vad som faktureras${nr}.`;
    if (antalCenti(rad.antal) === null) return `Antalet${nr} är ett tal större än noll, t.ex. 7,5.`;
    if (kronorTillOre(rad.pris) === null) return `Priset${nr} är ett belopp i kronor, t.ex. 950 eller 950,50.`;
    if (!/^\d{4}$/.test(rad.konto.trim())) return `Intäktskontot${nr} har fyra siffror.`;
  }
  if (villkorDagar(form.villkor) === null) return "Betalningsvillkoret är ett antal dagar, 0 eller fler.";
  return null;
}

/** "30" → 30, eller null om det inte är ett heltal ≥ 0. */
export function villkorDagar(text: string): number | null {
  const t = text.trim();
  return /^\d{1,3}$/.test(t) ? Number(t) : null;
}

export interface UtkastRequest {
  customer_id: string;
  invoice_date: string;
  invoice_number: string;
  reference: string | null;
  due_date: string;
  /** Leveransen är fakturadatumet, för rader utan egen leverans. */
  delivery_from: string | null;
  delivery_to: string | null;
  status: "draft";
  rows: {
    article_id: string | null;
    description: string;
    quantity: string;
    unit: string;
    unit_price: number;
    vat_code: string;
    revenue_account: string;
    delivery_from?: string | null;
    delivery_to?: string | null;
    delivery_month?: string | null;
  }[];
}

/** Formuläret som `POST /invoice-drafts`. Anta att `validera` gett null. */
export function tillRequest(form: FakturaForm): UtkastRequest {
  return {
    customer_id: form.kundId,
    invoice_date: form.datum,
    invoice_number: form.nummer.trim(),
    reference: form.referens.trim() || null,
    due_date: forfallodag(form.datum, villkorDagar(form.villkor) ?? 0),
    delivery_from: form.rader.some((r) => !r.leverans) ? form.datum : null,
    delivery_to: form.rader.some((r) => !r.leverans) ? form.datum : null,
    status: "draft",
    rows: form.rader.map((r) => ({
      article_id: r.artikelId,
      description: r.text.trim(),
      quantity: String((antalCenti(r.antal) ?? 0) / 100),
      unit: r.enhet.trim() || "st",
      unit_price: kronorTillOre(r.pris) ?? 0,
      vat_code: r.moms,
      revenue_account: r.konto.trim(),
      ...(r.leverans
        ? { delivery_from: r.leverans.from, delivery_to: r.leverans.to, delivery_month: r.leverans.manad }
        : {}),
    })),
  };
}

// ─── Ett utkast ur servern ────────────────────────────────────────────────

export interface UtkastSvar {
  id: string;
  customer_id: string | null;
  customer_name: string;
  invoice_number: string | null;
  invoice_date: string;
  due_date: string;
  reference: string | null;
  delivery_month: string | null;
  delivery_from: string | null;
  delivery_to: string | null;
  status: string;
  rows: {
    article_id: string | null;
    description: string;
    quantity_centi: number;
    unit: string;
    unit_price: number;
    vat_code: string;
    revenue_account: string;
    delivery_from: string | null;
    delivery_to: string | null;
    delivery_month: string | null;
  }[];
}

/** Ett sparat utkast i formuläret: radernas egen leverans följer med. */
export function formFranUtkast(u: UtkastSvar): FakturaForm {
  // Utkastets egen leverans på utkastnivå följer med raderna utan egen, så
  // att en ändring i formuläret inte flyttar den till fakturadatumet.
  // Leverans samma dag som fakturadatumet är formulärets egen: den följer
  // fakturadatumet om det ändras.
  const foljerDatum =
    !u.delivery_month && u.delivery_from === u.invoice_date && (u.delivery_to ?? u.delivery_from) === u.invoice_date;
  const utkastLeverans =
    !foljerDatum && (u.delivery_from || u.delivery_to || u.delivery_month)
      ? { from: u.delivery_from, to: u.delivery_to, manad: u.delivery_month }
      : undefined;
  const dagar = Math.round(
    (Date.parse(`${u.due_date}T12:00:00`) - Date.parse(`${u.invoice_date}T12:00:00`)) / 86_400_000
  );
  return {
    kundId: u.customer_id ?? "",
    datum: u.invoice_date,
    nummer: u.invoice_number ?? "",
    referens: u.reference ?? "",
    villkor: Number.isFinite(dagar) && dagar >= 0 ? String(dagar) : "30",
    rader: u.rows.map((r) => ({
      nyckel: nyNyckel(),
      artikelId: r.article_id,
      text: r.description,
      antal: oreTillKronorText(r.quantity_centi),
      enhet: r.unit,
      pris: oreTillKronorText(r.unit_price),
      moms: r.vat_code,
      konto: r.revenue_account,
      leverans:
        r.delivery_from || r.delivery_to || r.delivery_month
          ? { from: r.delivery_from, to: r.delivery_to, manad: r.delivery_month }
          : utkastLeverans,
    })),
  };
}

/** Kundens förfallovillkor, eller 30 dagar. */
export function kundVillkor(kunder: Kund[], kundId: string): number {
  return kunder.find((k) => k.id === kundId)?.payment_terms_days ?? 30;
}

// ─── API ──────────────────────────────────────────────────────────────────

export const fakturaApi = {
  nastaNummer: async (): Promise<string> => {
    const { data } = await apiClient.get<{ invoice_number: string }>("/api/v1/invoice-drafts/next-number");
    return data.invoice_number;
  },
  utkast: async (id: string): Promise<UtkastSvar> => {
    const { data } = await apiClient.get<UtkastSvar>(`/api/v1/invoice-drafts/${encodeURIComponent(id)}`);
    return data;
  },
  skapa: async (req: UtkastRequest): Promise<UtkastSvar> => {
    const { data } = await apiClient.post<UtkastSvar>("/api/v1/invoice-drafts", req);
    return data;
  },
  /** Ett eget utkast ändras på plats; agentens förslag ersätts i tråden. Svarets `id` gäller. */
  ersatt: async (id: string, req: UtkastRequest): Promise<UtkastSvar> => {
    const { data } = await apiClient.post<UtkastSvar>(`/api/v1/invoice-drafts/${encodeURIComponent(id)}/replace`, req);
    return data;
  },
  taBort: async (id: string): Promise<void> => {
    await apiClient.post(`/api/v1/invoice-drafts/${encodeURIComponent(id)}/discard`);
  },
  markeraSkickad: async (invoiceId: string, datum: string): Promise<void> => {
    await apiClient.post(`/api/v1/invoices/${encodeURIComponent(invoiceId)}/sent`, { sent_on: datum });
  },
  angraSkickad: async (invoiceId: string): Promise<void> => {
    await apiClient.post(`/api/v1/invoices/${encodeURIComponent(invoiceId)}/sent/undo`);
  },
};

/** Serverns felmeddelande ur ett axios-fel, annars `reserv`. */
export function serverFel(e: unknown, reserv: string): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof d === "string") return d;
  if (d && typeof d === "object") {
    const o = d as { error?: unknown; code?: unknown };
    if (o.code === "number_taken") return "Numret är redan använt. Välj nästa.";
    if (o.code === "duplicate_customer") return "Det finns redan en kund med det organisationsnumret.";
    if (o.code === "duplicate_article") return "Det finns redan en artikel med det numret.";
    if (typeof o.error === "string") return o.error;
  }
  return reserv;
}

/** `mailto:` med serverns mottagare, ämne och text. */
export function mailtoLank(epost: { to: string | null; subject: string; body: string }): string {
  const q = `subject=${encodeURIComponent(epost.subject)}&body=${encodeURIComponent(epost.body)}`;
  return `mailto:${epost.to ? encodeURIComponent(epost.to) : ""}?${q}`;
}
