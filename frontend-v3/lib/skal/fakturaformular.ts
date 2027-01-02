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
import type { Faktura } from "@/lib/skal/betala";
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
  /**
   * Det som står i fakturans kolumn KOMMENTAR. En första rad som är ett
   * datum, en period eller en månad blir radens leverans (`lasKommentar`).
   */
  kommentar: string;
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
  return { nyckel: nyNyckel(), artikelId: null, text: "", antal: "1", enhet: "st", pris: "", moms: "MP1", konto: "3011", kommentar: "" };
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
    kommentar: "",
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

/** Årsmånaden `steg` månader bort: ("2026-12", 1) → "2027-01". */
export function flyttaManad(manad: string, steg: number): string {
  const [ar, m] = manad.split("-").map(Number);
  const n = ar * 12 + (m - 1) + steg;
  return `${Math.floor(n / 12)}-${String((n % 12) + 1).padStart(2, "0")}`;
}

/** Förfallodagen: fakturadatum plus villkoret i dagar. */
export function forfallodag(datum: string, dagar: number): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(datum)) return "";
  const d = new Date(`${datum}T12:00:00`);
  d.setDate(d.getDate() + dagar);
  return d.toLocaleDateString("sv-SE");
}

// ─── Kommentaren ──────────────────────────────────────────────────────────

export interface Leverans {
  from: string | null;
  to: string | null;
  manad: string | null;
}

const MANADER = [
  "januari", "februari", "mars", "april", "maj", "juni",
  "juli", "augusti", "september", "oktober", "november", "december",
];
const DATUM = String.raw`(\d{4}-\d{2}-\d{2})`;
const PERIOD = new RegExp(`^${DATUM}(?:\\s*(?:-+>|→|[-–—]|till)\\s*${DATUM})?$`, "i");

function arDatum(text: string): boolean {
  const d = new Date(`${text}T12:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === text;
}

/**
 * Kommentaren som radens leverans och fria text. Bara den första raden kan
 * vara leveransen, och bara om den inte säger något mer: "2026-06-29 -->
 * 2026-07-02", "2026-07-01", "juli 2026" eller "2026-07".
 */
export function lasKommentar(text: string): { leverans: Leverans | null; text: string | null; fel: string | null } {
  const [forsta = "", ...resten] = text.trim().split(/\r?\n/);
  const rad = forsta.trim();
  const fri = resten.join("\n").trim() || null;

  const period = PERIOD.exec(rad);
  if (period) {
    const from = period[1];
    const to = period[2] ?? from;
    if (!arDatum(from) || !arDatum(to)) return { leverans: null, text: null, fel: "har ett datum som inte finns" };
    if (to < from) return { leverans: null, text: null, fel: "slutar före den börjar" };
    return { leverans: { from, to, manad: null }, text: fri, fel: null };
  }
  const siffror = /^(\d{4})-(0[1-9]|1[0-2])$/.exec(rad);
  if (siffror) return { leverans: { from: null, to: null, manad: rad }, text: fri, fel: null };
  const ord = /^(\p{L}+) (\d{4})$/u.exec(rad);
  const manad = ord ? MANADER.indexOf(ord[1].toLowerCase()) : -1;
  if (ord && manad >= 0) {
    return { leverans: { from: null, to: null, manad: `${ord[2]}-${String(manad + 1).padStart(2, "0")}` }, text: fri, fel: null };
  }
  return { leverans: null, text: text.trim() || null, fel: null };
}

/** Leveransen och texten som de står i fältet; `lasKommentar` läser tillbaka dem. */
export function skrivKommentar(leverans: Leverans | null, text: string | null): string {
  let rad = "";
  if (leverans?.manad) {
    const [ar, manad] = leverans.manad.split("-");
    rad = `${MANADER[Number(manad) - 1]} ${ar}`;
  } else if (leverans) {
    const from = leverans.from ?? leverans.to ?? "";
    const to = leverans.to ?? from;
    rad = from === to ? from : `${from} --> ${to}`;
  }
  return [rad, text ?? ""].filter(Boolean).join("\n");
}

/** Kommentaren med leveransen satt till en månad, eller ingen; den fria texten står kvar. */
export function medManad(kommentar: string, manad: string | null): string {
  return skrivKommentar(manad ? { from: null, to: null, manad } : null, lasKommentar(kommentar).text);
}

/** "2026-12" → "december 2026". */
export function manadsnamn(manad: string): string {
  return skrivKommentar({ from: null, to: null, manad }, null);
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
    const { fel } = lasKommentar(rad.kommentar);
    if (fel) return `Kommentaren${nr} ${fel}.`;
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
    comment: string | null;
  }[];
}

const leveransFalt = (l: Leverans | null) =>
  l ? { delivery_from: l.from, delivery_to: l.to, delivery_month: l.manad } : {};

/** Formuläret som `POST /invoice-drafts`. Anta att `validera` gett null. */
export function tillRequest(form: FakturaForm): UtkastRequest {
  const kommentarer = form.rader.map((r) => lasKommentar(r.kommentar));
  const fakturadatum = kommentarer.some((k) => !k.leverans) ? form.datum : null;
  return {
    customer_id: form.kundId,
    invoice_date: form.datum,
    invoice_number: form.nummer.trim(),
    reference: form.referens.trim() || null,
    due_date: forfallodag(form.datum, villkorDagar(form.villkor) ?? 0),
    delivery_from: fakturadatum,
    delivery_to: fakturadatum,
    status: "draft",
    rows: form.rader.map((r, i) => ({
      article_id: r.artikelId,
      description: r.text.trim(),
      quantity: String((antalCenti(r.antal) ?? 0) / 100),
      unit: r.enhet.trim() || "st",
      unit_price: kronorTillOre(r.pris) ?? 0,
      vat_code: r.moms,
      revenue_account: r.konto.trim(),
      comment: kommentarer[i].text,
      ...leveransFalt(kommentarer[i].leverans),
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
    /** `null` bara ur `fyll`: meningen sa inget antal, eller inget pris. */
    quantity_centi: number | null;
    unit: string;
    unit_price: number | null;
    vat_code: string;
    revenue_account: string;
    delivery_from: string | null;
    delivery_to: string | null;
    delivery_month: string | null;
    comment: string | null;
  }[];
}

/** Ett sparat utkast i formuläret: radernas leverans och text står i kommentaren. */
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
      : null;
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
      antal: r.quantity_centi === null ? "" : oreTillKronorText(r.quantity_centi),
      enhet: r.unit,
      pris: r.unit_price === null ? "" : oreTillKronorText(r.unit_price),
      moms: r.vat_code,
      konto: r.revenue_account,
      kommentar: skrivKommentar(
        r.delivery_from || r.delivery_to || r.delivery_month
          ? { from: r.delivery_from, to: r.delivery_to, manad: r.delivery_month }
          : utkastLeverans,
        r.comment
      ),
    })),
  };
}

/** Ett formulär som någon annan fyllt i, och det människan ska kontrollera. */
export interface IfylltForm {
  form: FakturaForm;
  noteringar: string[];
}

const NAMNER_MANAD = new RegExp(`\\b(${MANADER.join("|")})\\b|\\b\\d{4}-\\d{2}\\b`, "i");

/**
 * `ny likadan`: en utfärdad fakturas utkast som en ny faktura, daterad
 * `datum`. Kund, rader, priser, villkor och referens följer med; numret
 * lämnas tomt och blir nästa i serien. En leveransmånad flyttas lika många
 * månader som fakturadatumet. Ett exakt datum eller en period tas bort: det
 * går inte att veta vad det ska bli, och det gamla vore fel.
 */
export function kopiaFranUtkast(u: UtkastSvar, datum: string = idag()): IfylltForm {
  const gammal = formFranUtkast(u);
  const manader = (d: string) => Number(d.slice(0, 4)) * 12 + Number(d.slice(5, 7));
  const steg = manader(datum) - manader(u.invoice_date);
  const noteringar: string[] = [];
  const rader = gammal.rader.map((r, i) => {
    const rad = gammal.rader.length > 1 ? `Rad ${i + 1}: ` : "";
    const { leverans, text } = lasKommentar(r.kommentar);
    if (NAMNER_MANAD.test(`${r.text} ${text ?? ""}`)) {
      noteringar.push(`${rad}Texten nämner en månad eller ett datum. Kontrollera den.`);
    }
    if (leverans?.manad && steg === 0) {
      noteringar.push(`${rad}Samma månad som på den förra fakturan. Kontrollera perioden.`);
    }
    if (leverans?.manad) return { ...r, kommentar: medManad(r.kommentar, flyttaManad(leverans.manad, steg)) };
    if (leverans) {
      noteringar.push(`${rad}Den förra fakturans leveransdatum är borttaget. Välj det nya.`);
      return { ...r, kommentar: text ?? "" };
    }
    return r;
  });
  return { form: { ...gammal, datum, nummer: "", rader }, noteringar };
}

/**
 * Den senast utfärdade fakturans utkast, för en kund eller för alla: det som
 * en ny faktura förifylls ur. `null` när det inte finns någon.
 */
export function senasteUtkast(fakturor: Faktura[], kundnamn?: string): string | null {
  const ordning = (f: Faktura) => `${f.invoice_date} ${f.issued_at ?? ""}`;
  return (
    fakturor
      .filter((f) => f.source_draft_id && (!kundnamn || f.customer_name === kundnamn))
      .sort((a, b) => ordning(b).localeCompare(ordning(a)))[0]?.source_draft_id ?? null
  );
}

/** Den förra fakturan som förslag: allt utom antalet, som är det nya att skriva. */
export function forslagFranUtkast(u: UtkastSvar, datum: string = idag()): IfylltForm {
  const { form, noteringar } = kopiaFranUtkast(u, datum);
  return { form: { ...form, rader: form.rader.map((r) => ({ ...r, antal: "" })) }, noteringar };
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
  /** Alla års utfärdade fakturor, oberoende av årsväljaren. */
  alla: async (): Promise<Faktura[]> => {
    const { data } = await apiClient.get<{ invoices: Faktura[] }>("/api/v1/invoices");
    return data.invoices;
  },
  /** Den förra fakturan, till kunden eller över huvud taget; `null` utan någon. */
  forra: async (kundnamn?: string): Promise<UtkastSvar | null> => {
    const id = senasteUtkast(await fakturaApi.alla(), kundnamn);
    return id ? fakturaApi.utkast(id) : null;
  },
  utkast: async (id: string): Promise<UtkastSvar> => {
    const { data } = await apiClient.get<UtkastSvar>(`/api/v1/invoice-drafts/${encodeURIComponent(id)}`);
    return data;
  },
  skapa: async (req: UtkastRequest): Promise<UtkastSvar> => {
    const { data } = await apiClient.post<UtkastSvar>("/api/v1/invoice-drafts", req);
    return data;
  },
  /** En mening blir ett ifyllt formulär (`services/invoice_fill.py`). Ingenting sparas. */
  fyll: async (text: string): Promise<IfylltForm> => {
    const { data } = await apiClient.post<UtkastSvar & { notes: string[] }>("/api/v1/invoice-drafts/fill", { text });
    return { form: formFranUtkast(data), noteringar: data.notes };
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

/** Varför agenten inte fyllde i fakturan; formuläret öppnas ändå. */
export function fyllFel(e: unknown): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  const kod = d && typeof d === "object" ? (d as { code?: unknown }).code : undefined;
  if (kod === "not_understood") return "Agenten förstod inte texten. Fyll i fakturan här.";
  if (kod === "agent_disabled") return "Agenten är avstängd. Fyll i fakturan här.";
  if (kod === "budget_exhausted") return "Agentens dagsbudget är slut. Fyll i fakturan här.";
  return "Agenten svarade inte. Fyll i fakturan här.";
}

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
