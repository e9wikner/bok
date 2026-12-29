/**
 * Trådens anrop (modul `chattyta`).
 *
 * Via axios-instansen i `lib/api.ts`, så att bearer-headern kommer ur samma
 * interceptor som resten av appen. Strömmen går inte hit: den är `fetch`
 * (§6.1) och bor i `strom.ts`.
 *
 * Svaren lämnas som råinlägg. `parseInlagg` är det enda stället där de blir
 * typade (§4.1) — den körs i reducern (`trad.ts`), inte här, så att GET,
 * POST och strömmen går genom samma dörr.
 *
 * Beslutssvaret (C7) och postningen (C12) ligger här.
 */

import axios from "axios";
import apiClient from "@/lib/api";
import { nyckelForUtkast } from "@/lib/chattyta/idempotens";
import type { RaInlagg } from "@/lib/chattyta/typer";

/** `api/schemas.py::ThreadResponse`. */
export interface TradSvar {
  view_key: string;
  /** `null` = ingen har sagt något i vyn i år. Då finns ingen ström att öppna (§2 rad 3). */
  thread_id: string | null;
  fiscal_year_id: string | null;
  posts: RaInlagg[];
  /** Högsta `seq`; strömmen öppnas med `since` = den (§6.2 punkt 2). */
  cursor: number;
  archive_fiscal_year_ids: string[];
  /**
   * Nollställningsgränsen (migration 034). Inlägg med `seq` ≤ den finns kvar
   * här men går inte längre till agenten. 0 = aldrig nollställd.
   */
  context_from_seq: number;
  context_reset_at: string | null;
}

/** `api/schemas.py::ThreadResetResponse`. */
export interface NollstallSvar {
  thread_id: string;
  view_key: string;
  context_from_seq: number;
  context_reset_at: string;
}

/**
 * `api/schemas.py::ThreadMessageResponse`. Bär bara människans egna
 * inlägg — agentens svar kommer över strömmen.
 */
export interface MeddelandeSvar {
  thread_id: string;
  view_key: string;
  fiscal_year_id: string;
  posts: RaInlagg[];
  cursor: number;
}

const tradUrl = (viewKey: string) => `/api/v1/threads/${encodeURIComponent(viewKey)}`;

/**
 * En tråd per vy OCH räkenskapsår, och varje års tråd
 * går att skriva i: bokslutet för ett år görs efter att året slutat. Utan år
 * menar servern innevarande år. Samma frågesträng på varje anrop — läsning,
 * meddelande, nollställning och ström — så att de aldrig hamnar i olika
 * trådar.
 */
export function arsFraga(fiscalYearId?: string | null): string {
  return fiscalYearId ? `fiscal_year_id=${encodeURIComponent(fiscalYearId)}` : "";
}

const medAr = (url: string, fiscalYearId?: string | null) => {
  const fraga = arsFraga(fiscalYearId);
  return fraga ? `${url}?${fraga}` : url;
};

export async function hamtaTrad(viewKey: string, fiscalYearId?: string | null): Promise<TradSvar> {
  const { data } = await apiClient.get<TradSvar>(medAr(tradUrl(viewKey), fiscalYearId));
  return data;
}

/**
 * Nollställ vyns konversation: nästa tur börjar utan kontext. Ingenting
 * raderas — servern flyttar en gräns, och allt före den står kvar i tråden.
 * `409 turn_in_progress` medan agenten svarar.
 */
export async function nollstallTrad(
  viewKey: string,
  fiscalYearId?: string | null
): Promise<NollstallSvar> {
  const { data } = await apiClient.post<NollstallSvar>(
    medAr(`${tradUrl(viewKey)}/reset`, fiscalYearId)
  );
  return data;
}

/**
 * Fritextvägen, och samtidigt beslutskanalen (§7): klienten gissar inte om
 * texten är ett svar på ett beslut — agenten tolkar den.
 *
 * `attachments` är id:n för källor som redan laddats upp med
 * `laddaUppUnderlag`, aldrig filinnehåll. Med bilagor
 * får `text` vara tom; servern skriver då inget
 * `user_text`, bara `user_file`-inläggen.
 */
export async function skickaMeddelande(
  viewKey: string,
  text: string,
  attachments: readonly string[] = [],
  fiscalYearId?: string | null
): Promise<MeddelandeSvar> {
  const { data } = await apiClient.post<MeddelandeSvar>(medAr(`${tradUrl(viewKey)}/messages`, fiscalYearId), {
    text,
    attachments: [...attachments],
  });
  return data;
}

// ─── Underlag ─────────────────────────────

/** `api/routes/intake.py::_source_to_dict`, de fält klienten läser. */
export interface UnderlagSvar {
  id: string;
  status: string;
  original_filename: string;
  mime_type: string;
  size_bytes: number;
}

/**
 * `POST /api/v1/intake`, multipart med bara `file`. Klienten säger ingenting
 * om filen (ingen förklaring, ingen typ): agenten läser den i tråden, och
 * ingenting kopplas som en bieffekt av uppladdningen (§10.3). Felen tolkas
 * av `laddaUppChip` (`lib/chattyta/uppladdning.ts`), inte här.
 */
export async function laddaUppUnderlag(fil: File): Promise<UnderlagSvar> {
  const form = new FormData();
  form.append("file", fil);
  const { data } = await apiClient.post<UnderlagSvar>("/api/v1/intake", form, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return data;
}

/** `api/routes/bank_inputs.py::upload_bank_input`, de fält klienten läser. */
export interface KontoutdragSvar {
  id: string;
  status: string;
  imported_count: number;
  skipped_count: number;
  account_code?: string | null;
  linked_voucher_count?: number;
}

/**
 * `POST /api/v1/bank-inputs` med `bank_connection_id=auto`: servern läser
 * kontot ur filnamnet eller formatet. En fil utan typ (vissa webbläsare ger
 * `.csv` en tom typ) skickas som `text/csv`, som servern kräver.
 */
export async function laddaUppKontoutdrag(fil: File): Promise<KontoutdragSvar> {
  const form = new FormData();
  form.append("file", fil.type ? fil : new File([fil], fil.name, { type: "text/csv" }));
  form.append("bank_connection_id", "auto");
  const { data } = await apiClient.post<KontoutdragSvar>("/api/v1/bank-inputs", form, {
    headers: { "Content-Type": "multipart/form-data" },
  });
  return data;
}

/** Hur länge blob-adressen lever efter att fönstret fått den. */
const BLOB_LIVSTID_MS = 60_000;

/**
 * Öppna en källa i intagskön i ett nytt fönster. `GET /intake/{id}/file` kräver bearer, så filen hämtas som blob
 * genom `apiClient` — aldrig en vanlig `href`.
 *
 * Fönstret öppnas i trycket, INNAN något hämtas: ett `window.open` efter en
 * `await` blockeras som popup. Därför kan källan också ges som en funktion
 * som slår upp den (vyns kvittolänk läser `source-context` först, FU23).
 * Svarar `false`, och stänger fönstret, när det inte fanns någon källa; ett
 * fel stänger fönstret och kastas vidare.
 */
export async function oppnaUnderlag(kalla: string | (() => Promise<string | null>)): Promise<boolean> {
  if (typeof kalla === "string") return oppnaFil(underlagsfilSokvag(kalla));
  return oppnaFil(async () => {
    const sourceId = await kalla();
    return sourceId === null ? null : underlagsfilSokvag(sourceId);
  });
}

/**
 * `POST /intake/{id}/retry`: ett underlag agenten avstod från läggs tillbaka
 * i intagskön och läses om med instruktionerna som de är nu. `pass_started`
 * är `false` när agenten är avstängd; då väntar underlaget på nästa pass.
 */
export async function forsokIgenMedUnderlag(
  sourceId: string,
  agentGuidance?: string
): Promise<{ pass_started: boolean }> {
  const { data } = await apiClient.post<{ pass_started: boolean }>(
    `/api/v1/intake/${encodeURIComponent(sourceId)}/retry`,
    agentGuidance ? { agent_guidance: agentGuidance } : {}
  );
  return data;
}

/**
 * `POST /payroll/payslips/{id}/attach`: lönebeskedets lagrade PDF kopplas
 * som underlag till en bokförd verifikation, den lönen redan bokfördes på
 * eller en som bokför den från kontoutdraget. Verifikationen ändras inte.
 * Bara en inloggad människa (API-nyckeln får `403 human_only`).
 */
export async function kopplaLonebesked(payslipId: string, voucherId: string): Promise<void> {
  await apiClient.post(`/api/v1/payroll/payslips/${encodeURIComponent(payslipId)}/attach`, {
    voucher_id: voucherId,
  });
}

/**
 * `POST /payroll/payslips/{id}/book`: lönen bokförs mot utbetalningen på
 * kontoutdraget. Bara en inloggad människa (API-nyckeln får `403 human_only`).
 */
/**
 * `POST /invoices/{id}/payment`: en betalning på en utfärdad faktura. Servern
 * bokför den (debet bankkontot, kredit 1510) i betalningsdagens period.
 */
export async function registreraBetalning(invoiceId: string, belopp: number, datum: string): Promise<void> {
  await apiClient.post(`/api/v1/invoices/${encodeURIComponent(invoiceId)}/payment`, {
    amount: belopp,
    payment_date: datum,
    payment_method: "bank_transfer",
  });
}

export async function bokforLonebesked(payslipId: string, transactionId: string): Promise<void> {
  await apiClient.post(`/api/v1/payroll/payslips/${encodeURIComponent(payslipId)}/book`, {
    bank_transaction_id: transactionId,
  });
}

/**
 * Varför en postad verifikation står utan underlag (migration 051):
 * `later` — underlaget kommer och matchas då; `none` — verifikationen är sitt
 * eget underlag (en periodisering).
 */
export type UtanUnderlag = "later" | "none";

/** `POST /vouchers/{id}/underlag-waiver` — bara en inloggad människa. */
export async function godkannUtanUnderlag(voucherId: string, reason: UtanUnderlag): Promise<void> {
  await apiClient.post(`/api/v1/vouchers/${encodeURIComponent(voucherId)}/underlag-waiver`, { reason });
}

/** `POST /vouchers/{id}/underlag-waiver/revoke` — verifikationen saknar underlag igen. */
export async function angraUtanUnderlag(voucherId: string): Promise<void> {
  await apiClient.post(`/api/v1/vouchers/${encodeURIComponent(voucherId)}/underlag-waiver/revoke`);
}

/** `GET /intake/{id}/file` för en källa i intagskön. */
export function underlagsfilSokvag(sourceId: string): string {
  return `/api/v1/intake/${encodeURIComponent(sourceId)}/file`;
}

/**
 * Som `oppnaUnderlag`, men för vilken skyddad fil som helst: API-sökvägen
 * (t.ex. ett kontoutdrags `/bank-inputs/{id}/file`), eller en funktion som
 * slår upp den och svarar `null` när det inte fanns någon fil.
 */
export async function oppnaFil(sokvag: string | (() => Promise<string | null>)): Promise<boolean> {
  const fonster = window.open("", "_blank");
  try {
    const vag = typeof sokvag === "string" ? sokvag : await sokvag();
    if (vag === null) {
      fonster?.close();
      return false;
    }
    const { data } = await apiClient.get<Blob>(vag, {
      responseType: "blob",
    });
    const url = URL.createObjectURL(data);
    if (fonster) fonster.location.href = url;
    else window.open(url, "_blank");
    setTimeout(() => URL.revokeObjectURL(url), BLOB_LIVSTID_MS);
    return true;
  } catch (fel) {
    fonster?.close();
    throw fel;
  }
}

// ─── Beslut ──────────────

/**
 * `abstention` och `approval` är riktiga beslut (`decisions.kind`, migration
 * 026); `intake` och `correction` är de två syntetiska källorna, vars `id`
 * bär prefixet `intake:`/`correction:`. Servern typar
 * fältet som `str`; värdena här är de fyra den kan ge.
 */
export type BeslutSort = "abstention" | "approval" | "intake" | "correction";

/** `superseded` syns bara vid `status=all` (`DecisionService.list_decisions`). */
export type BeslutStatus = "open" | "answered" | "superseded";

/** Frågans filter, inte ett besluts status: `all` är inget läge ett beslut kan ha. */
export type BeslutFilter = "open" | "answered" | "all";

/** `api/schemas.py::DecisionOptionResponse`. Alltid `[]` för syntetiska beslut. */
export interface BeslutAlternativSvar {
  id: string;
  position: number;
  title: string;
  rationale: string;
  account: string | null;
  amount_ore: number | null;
  recommended: boolean;
  is_exit: boolean;
}

/**
 * `api/schemas.py::DecisionSourceResponse`. `kind` är öppen (`intake_source`,
 * `voucher`, eller vad agenten angav) och lämnas som sträng.
 */
export interface BeslutKallaSvar {
  kind: string;
  id: string;
  /** ISO-datum `YYYY-MM-DD`, eller `null`. */
  date: string | null;
}

/** `api/schemas.py::DecisionResponse`, fält för fält. */
export interface BeslutSvar {
  id: string;
  view_key: string;
  kind: BeslutSort;
  status: BeslutStatus;
  title: string;
  amount_ore: number | null;
  /** För `correction` är det människans text, inte agentens (schemats docstring). */
  reason: string;
  consequence: string;
  /** `null` för ett beslut som togs upp mitt i samtalet. */
  source: BeslutKallaSvar | null;
  /** Serverns tal; färgas med `aldersTon` (`lib/chattyta/alder.ts`). */
  age_days: number;
  /** `null` för syntetiska beslut — de har inget inlägg i någon tråd (§7). */
  thread_id: string | null;
  post_id: string | null;
  options: BeslutAlternativSvar[];
  /**
   * Hur beslutet besvarades — `null` för öppna, ersatta och syntetiska.
   * Valfria i typen: en server från före fälten (2026-09-23) skickar dem inte,
   * och då visar korten bara `Besvarat` utan att gissa.
   */
  answered_at?: string | null;
  answered_by?: string | null;
  answer_option_id?: string | null;
  /** Människans ord, ordagrant. */
  answer_text?: string | null;
}

/**
 * `api/schemas.py::DecisionListResponse`. `total` är unionens antal FÖRE
 * `limit`/`offset` — därför räcker `limit=1` för märket (§10).
 */
export interface BeslutListSvar {
  decisions: BeslutSvar[];
  total: number;
}

/**
 * `GET /decisions` — unionen av de tre källorna, äldst först. Utelämnade
 * parametrar lämnas åt serverns standard (`status=open`, `limit=50`); axios
 * skickar inte `undefined`.
 */
export async function hamtaBeslut({
  viewKey,
  status,
  limit,
  offset,
  fiscalYearId,
}: {
  viewKey?: string;
  status?: BeslutFilter;
  limit?: number;
  offset?: number;
  /** Bara det som hör till räkenskapsåret (underlagets datum, annars trådens år). */
  fiscalYearId?: string;
}): Promise<BeslutListSvar> {
  const { data } = await apiClient.get<BeslutListSvar>("/api/v1/decisions", {
    params: { view_key: viewKey, status, limit, offset, fiscal_year_id: fiscalYearId },
  });
  return data;
}

// ─── Svar på beslut ──────────

/** `api/schemas.py::DecisionAnswerResponse` — kroppen i `202`. */
export interface BeslutSvarSvar {
  decision: BeslutSvar;
  /** Människans `user_text`-inlägg som servern skrev för svaret. */
  answer_post_id: string;
  answer_post_seq: number;
}

/**
 * Hur ett svar slutade, så som kortet behöver veta det. Två utfall, inte
 * tre: `202` och `409 decision_already_answered` är samma sak för
 * människan — beslutet är besvarat (§7). Skillnaden är bara VILKET svar som
 * gäller: vid `409` är det serverns, som kan vara ett annat alternativ än
 * det som trycktes, eller fritext (`answer_option_id: null`).
 */
export type BeslutSvarUtfall =
  | { utfall: "besvarat"; svar: BeslutSvarSvar }
  | {
      utfall: "redan_besvarat";
      answered_at: string | null;
      answer_post_id: string | null;
      answer_option_id: string | null;
      answer_text: string | null;
    };

/** `409`-kroppens `detail` (`api/routes/decisions.py::answer_decision`). */
interface RedanBesvaratDetalj {
  code: "decision_already_answered";
  answered_at?: string | null;
  answer_post_id?: string | null;
  answer_option_id?: string | null;
  answer_text?: string | null;
}

function arRedanBesvarat(fel: unknown): RedanBesvaratDetalj | null {
  if (!axios.isAxiosError(fel) || fel.response?.status !== 409) return null;
  // FastAPIs `HTTPException(detail={...})` → `{"detail": {...}}`.
  const detalj = (fel.response.data as { detail?: unknown } | undefined)?.detail;
  if (typeof detalj !== "object" || detalj === null) return null;
  return (detalj as { code?: unknown }).code === "decision_already_answered"
    ? (detalj as RedanBesvaratDetalj)
    : null;
}

/**
 * `POST /decisions/{id}/answer {option_id}` — knappvägen. Fritexten går
 * aldrig hit utan via `skickaMeddelande` (§7: agenten tolkar den, klienten
 * gissar inte vilket beslut en text svarar på).
 *
 * Allt annat än `202` och `409 decision_already_answered` kastas vidare:
 * `409 decision_not_answerable` (syntetiska beslut, som inte har något
 * `options`-inlägg att trycka i), `404`, `400`, `5xx` och nätverksfel. För
 * kortet är de samma sak — svaret kom inte fram.
 */
export async function svaraBeslut(decisionId: string, optionId: string): Promise<BeslutSvarUtfall> {
  try {
    const { data } = await apiClient.post<BeslutSvarSvar>(
      `/api/v1/decisions/${encodeURIComponent(decisionId)}/answer`,
      { option_id: optionId }
    );
    return { utfall: "besvarat", svar: data };
  } catch (fel) {
    const redan = arRedanBesvarat(fel);
    if (!redan) throw fel;
    return {
      utfall: "redan_besvarat",
      answered_at: redan.answered_at ?? null,
      answer_post_id: redan.answer_post_id ?? null,
      answer_option_id: redan.answer_option_id ?? null,
      answer_text: redan.answer_text ?? null,
    };
  }
}

/**
 * `POST /decisions/{id}/dismiss` — `Avfärda`: beslutet lämnar kön utan svar,
 * inget skrivs i tråden och ingen tur startar. Ett underlag beslutet gäller
 * blir `skipped`. `409 decision_not_open` betyder att beslutet redan lämnat
 * kön; det är samma sak för kortet. Allt annat kastas vidare.
 */
export async function avfardaBeslut(decisionId: string): Promise<void> {
  try {
    await apiClient.post(`/api/v1/decisions/${encodeURIComponent(decisionId)}/dismiss`);
  } catch (fel) {
    if (axios.isAxiosError(fel) && fel.response?.status === 409) return;
    throw fel;
  }
}

// ─── Postning ───────────────

/**
 * `api/schemas.py::VoucherResponse`, de fält klienten läser. Kortets klara
 * läge är `{series}-{number}` (§8); resten lämnas åt `flode-verifikationer`.
 */
export interface VerifikationSvar {
  id: string;
  series: string;
  number: number;
  date: string;
  period_id: string;
  status: string;
  posted_at?: string | null;
  /** Serverns hela `VoucherResponse` har dem; vyns nyss postade rad läser dem (F14). */
  description?: string;
  total_debit?: number;
}

/**
 * Hur en postning slutade, så som kortet behöver veta det — en rad per rad i
 * §8:s tabell. Två saker är avsiktligt INTE fel:
 * - `redan_postad` (`409 already_posted`) är samma sak som `postad` för
 *   människan: verifikationen finns, med det nummer servern säger.
 *   `verifikation` är `null` bara om servern inte hittade den att bifoga
 *   (`_posting_http_error`); då vet klienten att den är postad men inte som vad.
 * - `pagar` (`409 request_in_flight`) är ett "fråga igen strax", inte ett slut.
 */
export type PostaUtfall =
  | { utfall: "postad"; verifikation: VerifikationSvar; uppspelad: boolean }
  | { utfall: "redan_postad"; verifikation: VerifikationSvar | null }
  | { utfall: "pagar"; retry_after_ms: number }
  | { utfall: "nyckel_ateranvand" }
  | {
      utfall: "period_last";
      /** Serverns id — ett UUID, inte en etikett. Det är allt `detail` bär om perioden. */
      period_id: string | null;
      /** ISO, utan tidszon (`period.locked_at.isoformat()`). */
      locked_at: string | null;
      /** Servern ersätter redan `null` med `"okänd"`, men kontraktet (§2) tillåter `null`. */
      locked_by: string | null;
    }
  /**
   * Servern vägrade just det här utkastet på ett sätt som inte ändras av ett
   * nytt försök (flode-verifikationer §9): `409 source_already_booked`,
   * `409 source_not_linkable` och de kända valideringsfelen i `400`
   * (`AVVISANDE_400`). Servern skriver ett `error`-inlägg i tråden; kortet
   * visar bara en kort sammanfattning. `bokford_pa` är `booked_by.voucher_number`
   * (t.ex. `A-1`) när servern angav den.
   */
  | { utfall: "avvisad"; kod: string; bokford_pa: string | null }
  /** `status: null` = inget svar alls (nätverket). */
  | { utfall: "natverk"; status: number | null };

/**
 * `400`-koderna som `on_posting_failed` skriver ett felinlägg för och som
 * kortet har en egen mening för. Andra `400` kastas vidare som förut.
 */
const AVVISANDE_400 = new Set(["inactive_account", "account_not_found", "correction_note_mismatch"]);

/** Servern har ingen `retry_after_ms` att ge i något känt fall; 500 ms är vad den skickar i dag. */
const STANDARD_VANTAN_MS = 500;

/** FastAPIs `HTTPException(detail={...})` → `{"detail": {...}}`; annars `null`. */
function feldetalj(fel: unknown): Record<string, unknown> | null {
  if (!axios.isAxiosError(fel)) return null;
  const detalj = (fel.response?.data as { detail?: unknown } | undefined)?.detail;
  return typeof detalj === "object" && detalj !== null ? (detalj as Record<string, unknown>) : null;
}

const strangEllerNull = (v: unknown): string | null => (typeof v === "string" ? v : null);

/**
 * `POST /vouchers/{draftId}/post` med `Idempotency-Key` härledd ur utkastet
 * (C11). **Nyckeln görs bara här, bara med `nyckelForUtkast`** — ett andra
 * tryck, en annan flik, en omladdning och `FelKort`s `Försök igen` går alla
 * genom den här funktionen och får samma nyckel (§8 steg 1, testfall 25).
 *
 * Det här är det ENDA anropsstället för en postning från chattytan. §15.1
 * lämnar öppet om människan ska posta direkt eller via tråden; byts vägen
 * byts den här, och kortet märker inget. `PUT /vouchers/{id}` anropas aldrig
 * härifrån: förslag ändras i samtalet (§8 steg 4).
 *
 * Allt som inte står i §8:s tabell kastas vidare (t.ex. `400
 * voucher_date_outside_period`, `404`): det är inte kortets sak att gissa
 * vad de betyder.
 */
export async function postaUtkast(draftId: string): Promise<PostaUtfall> {
  const nyckel = await nyckelForUtkast(draftId);
  try {
    const svar = await apiClient.post<VerifikationSvar>(
      `/api/v1/vouchers/${encodeURIComponent(draftId)}/post`,
      undefined,
      { headers: { "Idempotency-Key": nyckel } }
    );
    // axios gemenar headernamnen. En uppspelning är samma verifikation (§8).
    const replay = (svar.headers as Record<string, unknown> | undefined)?.["idempotent-replay"];
    return { utfall: "postad", verifikation: svar.data, uppspelad: replay === "true" };
  } catch (fel) {
    if (!axios.isAxiosError(fel)) throw fel;
    const status = fel.response?.status;
    // Inget svar, eller servern föll: ingenting vet vi är bokfört, och samma
    // nyckel gör ett nytt försök ofarligt.
    if (status === undefined || status >= 500) return { utfall: "natverk", status: status ?? null };

    const detalj = feldetalj(fel);
    const kod = detalj?.code;
    if (status === 409 && kod === "already_posted") {
      const v = detalj?.voucher;
      return {
        utfall: "redan_postad",
        verifikation: typeof v === "object" && v !== null ? (v as VerifikationSvar) : null,
      };
    }
    if (status === 409 && kod === "request_in_flight") {
      const ms = detalj?.retry_after_ms;
      return {
        utfall: "pagar",
        retry_after_ms: typeof ms === "number" && ms >= 0 ? ms : STANDARD_VANTAN_MS,
      };
    }
    if (status === 422 && kod === "idempotency_key_reuse") return { utfall: "nyckel_ateranvand" };
    if (status === 409 && kod === "source_already_booked") {
      const bokfordAv = detalj?.booked_by;
      const nummer =
        typeof bokfordAv === "object" && bokfordAv !== null
          ? strangEllerNull((bokfordAv as Record<string, unknown>).voucher_number)
          : null;
      return { utfall: "avvisad", kod, bokford_pa: nummer };
    }
    if (
      (status === 409 && kod === "source_not_linkable") ||
      (status === 400 && typeof kod === "string" && AVVISANDE_400.has(kod))
    ) {
      return { utfall: "avvisad", kod: kod as string, bokford_pa: null };
    }
    if (status === 409 && kod === "period_locked") {
      return {
        utfall: "period_last",
        period_id: strangEllerNull(detalj?.period_id),
        locked_at: strangEllerNull(detalj?.locked_at),
        locked_by: strangEllerNull(detalj?.locked_by),
      };
    }
    throw fel;
  }
}

// ─── Utfärda ett fakturaförslag ────────────

/** `201` ur `POST /invoice-drafts/{id}/issue`. */
export interface UtfardadFaktura {
  invoice_id: string;
  invoice_number: string;
  voucher_id: string;
  pdf_url: string;
}

/**
 * Utfallen i §7.1:s tabell. Ingen nyckel (beslut 5): det unika indexet på
 * `source_draft_id` gör ett andra tryck till `draft_already_issued`, som
 * klienten läser som klart.
 */
export type UtfardaUtfall =
  | { utfall: "utfardad"; faktura: UtfardadFaktura | null; invoice_id: string | null }
  | { utfall: "ersatt" }
  | { utfall: "fel"; kod: string; kvar: boolean }
  | { utfall: "natverk"; status: number | null };

/**
 * Fel där `Utfärda` står kvar (beslut 8): människan löser dem utan att
 * utkastet ändras och trycker igen.
 */
export const UTFARDA_KVAR = new Set(["period_locked", "company_info_incomplete"]);

export async function utfardaFaktura(draftId: string): Promise<UtfardaUtfall> {
  try {
    const svar = await apiClient.post<UtfardadFaktura>(
      `/api/v1/invoice-drafts/${encodeURIComponent(draftId)}/issue`
    );
    return { utfall: "utfardad", faktura: svar.data, invoice_id: svar.data.invoice_id };
  } catch (fel) {
    if (!axios.isAxiosError(fel)) throw fel;
    const status = fel.response?.status;
    if (status === undefined || status >= 500) return { utfall: "natverk", status: status ?? null };
    const detalj = feldetalj(fel);
    const kod = typeof detalj?.code === "string" ? detalj.code : `status ${status}`;
    if (kod === "draft_already_issued") {
      return { utfall: "utfardad", faktura: null, invoice_id: strangEllerNull(detalj?.invoice_id) };
    }
    // Förslaget hann ersättas (§5.4): det gamla utkastet är förkastat.
    if (kod === "draft_rejected") return { utfall: "ersatt" };
    return { utfall: "fel", kod, kvar: UTFARDA_KVAR.has(kod) };
  }
}

// ─── Frågenycklar ─────────────────────────────────────────────────────────

/**
 * Skalets `useOverview` (`hooks/useSkal.ts`). Står här och inte där för att
 * `useTrad` ska kunna invalidera den utan att skalets hook rörs; ett test
 * håller de två lika.
 */
export const OVERVIEW_NYCKEL = ["overview"] as const;

/** Headerns `useAgentStatus`. `useTrad` invaliderar den när ett svar börjar och slutar. */
export const AGENTSTATUS_NYCKEL = ["agent-status"] as const;

/**
 * Roten för varje beslutsfråga: C6:s status per vy (`status=all`) och C8:s
 * märke (`status=open`). De lägger sina nycklar UNDER den här roten, t.ex.
 * `[...BESLUT_NYCKEL, viewKey, "all"]`, så att en invalidering här (§7:
 * `view.changed`, `message.completed` av vissa typer) träffar alla på en gång.
 * Ett beslut i en vy kan ändra märket i en annan — syntetiska beslut räknas
 * i unionen (§10) — så roten invalideras hel, inte per vy.
 */
export const BESLUT_NYCKEL = ["decisions"] as const;

/**
 * `useVouchers` (`hooks/useData.ts`) lägger sina nycklar under `["vouchers", …]`.
 * `view.changed` invaliderar roten (flode-verifikationer §14.4, testfall 47).
 */
export const VOUCHERS_NYCKEL = ["vouchers"] as const;

/**
 * Roten för förslagens status (flode-verifikationer §10). `useForslag` lägger
 * vyns fråga under den, `[...DRAFTS_NYCKEL, viewKey]`. Invalideras hel av
 * `useTrad` (`view.changed`, `message.completed` av typerna
 * `draft`/`receipt`/`error`) och av `usePostaUtkast` efter varje svar.
 */
export const DRAFTS_NYCKEL = ["drafts"] as const;

/**
 * Fakturorna och fakturautkasten i vyn Fakturering.
 * Invalideras av ett utfärdande och av `view.changed`.
 */
export const FAKTUROR_NYCKEL = ["invoices"] as const;

/**
 * Lönekörningarna i vyn Löner. Invalideras av `view.changed`: en bokförd
 * lön eller AGI (`services/payroll_proposal.py`).
 */
export const LONER_NYCKEL = ["payroll"] as const;

// ─── Förslagens status (flode-verifikationer §10, F13) ───────────────────

/**
 * `thread_drafts.status`, och för fakturaförslag `thread_invoice_drafts.status`:
 * `issued` finns bara där. `rejected` är ett kastat förslag i båda.
 */
export type ForslagStatus = "pending" | "posted" | "superseded" | "issued" | "rejected";

/** Frågans filter; `all` är inget läge ett förslag kan ha. */
export type ForslagFilter = ForslagStatus | "all";

/** Vad ett utfärdat fakturaförslag blev. */
export interface ForslagFaktura {
  invoice_id: string;
  invoice_number: string;
  voucher_id: string | null;
  /** `A-120`, eller `null`. */
  voucher: string | null;
  pdf_url: string | null;
}

/** En rad ur `GET /drafts`, fält för fält (`api/routes/drafts.py`). */
export interface ForslagStatusSvar {
  /**
   * `voucher` eller `invoice`. Valfri: en
   * server från före F1 skickar den inte, och då är raden en verifikation.
   */
  kind?: "voucher" | "invoice";
  /** `vouchers.id` eller `invoice_drafts.id` — samma som `draft`-inläggets `body.draft_id`. */
  draft_id: string;
  /** `draft`-inläggets `id`. */
  post_id: string;
  decision_id: string | null;
  /** Originalets `vouchers.id` när förslaget är en rättelse. */
  correction_of: string | null;
  /**
   * Noteringen rättelsen svarar på (F14). Vyn viker förslaget in i det
   * syntetiska beslutet `correction:{id}`, som `count_waiting` gör (§11.3).
   * Valfri: en server från före F14 skickar den inte.
   */
  correction_note_id?: string | null;
  status: ForslagStatus;
  /** Det nya förslagets `draft_id` när det här är `superseded`. */
  replaced_by: string | null;
  posted_at: string | null;
  /** Bara när `status='posted'` — enda stället klienten får ett nummer ifrån. */
  voucher: { series: string; number: number } | null;
  /** Senaste postningsfelets kod (§9), eller `null`. */
  last_error_code: string | null;
  created_at: string;
  /** Bara när ett fakturaförslag är `issued`. */
  invoice?: ForslagFaktura | null;
}

export interface ForslagListSvar {
  /** Äldst först. */
  drafts: ForslagStatusSvar[];
  /** Antalet före `limit`. */
  total: number;
}

/**
 * `Kasta` på ett väntande verifikationsförslag (`POST /drafts/{id}/reject`,
 * migration 052): utkastet tas bort och kortet blir `rejected`. Bara en
 * inloggad människa. `409 draft_not_pending` betyder att förslaget redan har
 * postats, ersatts eller kastats — då visar `GET /drafts` vilket, och det är
 * inget fel att visa här.
 */
export async function kastaForslag(draftId: string): Promise<void> {
  try {
    await apiClient.post(`/api/v1/drafts/${encodeURIComponent(draftId)}/reject`);
  } catch (fel) {
    if (axios.isAxiosError(fel) && fel.response?.status === 409) return;
    throw fel;
  }
}

/**
 * `Kasta utkast` på utkastets sida (`POST /vouchers/{id}/discard`): vilket
 * utkast som helst, i en tråd eller inte. Bara en inloggad människa.
 * Ger `null` när det gick, annars en mening om varför inte.
 */
export async function kastaUtkast(voucherId: string): Promise<string | null> {
  try {
    await apiClient.post(`/api/v1/vouchers/${encodeURIComponent(voucherId)}/discard`);
    return null;
  } catch (fel) {
    const kod = axios.isAxiosError(fel)
      ? (fel.response?.data as { detail?: { code?: string } } | undefined)?.detail?.code
      : undefined;
    if (kod === "draft_has_attachments") return "Utkastet har bifogade filer. Ta bort dem först.";
    if (kod === "draft_not_pending") return "Det är inte längre ett utkast — det har postats eller kastats.";
    if (kod === "draft_not_found") return "Utkastet finns inte längre.";
    if (kod === "draft_referenced") return "Något annat pekar på utkastet, så det kan inte kastas.";
    if (kod === "human_only") return "Bara en inloggad användare kan kasta ett utkast.";
    return "Gick inte att kasta. Försök igen.";
  }
}

/** `GET /drafts?view_key=…` — `view_key` krävs av servern. */
export async function hamtaForslag({
  viewKey,
  status,
  limit,
}: {
  viewKey: string;
  status?: ForslagFilter;
  limit?: number;
}): Promise<ForslagListSvar> {
  const { data } = await apiClient.get<ForslagListSvar>("/api/v1/drafts", {
    params: { view_key: viewKey, status, limit },
  });
  return data;
}
