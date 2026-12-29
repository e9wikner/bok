"use client";

/**
 * En vys tråd: läs, prenumerera, skicka.
 *
 * Tillståndet är reducerns (`lib/chattyta/trad.ts`); här bor bara
 * livscykeln — när strömmen öppnas, när den stängs, och vilka frågor en
 * händelse gör inaktuella.
 *
 * Strömmen öppnas på exakt två ställen, båda med serverns `cursor`:
 * GET-svaret när det bär ett `thread_id` (§6.2 punkt 2), och det första
 * POST-svaret i en tom tråd (punkt 3). Aldrig innan: servern svarar `404`
 * på en ström mot en tråd som inte finns (§2 rad 3), och `oppnaStrom`
 * återansluter på `404` — en för tidig ström vore en evig backoff-slinga.
 */

import { useCallback, useEffect, useLayoutEffect, useMemo, useReducer, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAuth } from "@/hooks/useAuth";
import {
  BESLUT_NYCKEL,
  DRAFTS_NYCKEL,
  FAKTUROR_NYCKEL,
  hamtaTrad,
  LONER_NYCKEL,
  nollstallTrad,
  AGENTSTATUS_NYCKEL,
  OVERVIEW_NYCKEL,
  skickaMeddelande,
  VOUCHERS_NYCKEL,
} from "@/lib/chattyta/api";
import { kopplingBorttagen, kopplingKlar, lasFrankoppling, lasKoppling } from "@/lib/chattyta/kopplingar";
import { oppnaStrom, type SseHandelse } from "@/lib/chattyta/strom";
import {
  listaInlagg,
  LOKALT_PREFIX,
  tomTrad,
  tradReducer,
  type Strommande,
} from "@/lib/chattyta/trad";
import type { Inlagg } from "@/lib/chattyta/typer";

/**
 * Inlägg vars ankomst kan ändra ett besluts status (§7): ett nytt beslut,
 * nya alternativ, eller människans fritext som agenten kan ha tolkat som svar.
 */
const BESLUTSTYPER = new Set(["decision", "options", "user_text"]);

/**
 * Inlägg vars ankomst kan ändra ett förslags status (flode-verifikationer
 * §10): ett nytt förslag (det förra blir `superseded`), ett kvitto (postat)
 * och ett felinlägg (`last_error_code`).
 */
const FORSLAGSTYPER = new Set(["draft", "receipt", "error"]);

/** Allt som hör till EN vy. Byts ut hel vid vybyte (§6.2 punkt 5). */
interface Vy {
  viewKey: string;
  /** Trådens räkenskapsår; `null` = innevarande. Ett årsbyte är ett vybyte. */
  fiscalYearId: string | null;
  avbryt: AbortController;
  stromOppen: boolean;
  /** Högsta `seq` vyn sett: var en överlämnad bevakning ska börja. */
  maxSeq: number;
  /**
   * En fråga är ställd och agentens textsvar har inte kommit. Lämnas vyn då
   * får `onLamnadUtanSvar` bevaka svaret i stället (`useOlastaSvar`).
   */
  vantarSvar: boolean;
}

/** Ett textsvar från agenten — inte en status, inte ett kort. */
export function arAgentText(h: SseHandelse): boolean {
  return (
    h.event === "message.completed" &&
    (h.data as { type?: unknown } | null)?.type === "agent_text"
  );
}

function seqAv(h: SseHandelse): number {
  const seq = (h.data as { seq?: unknown } | null)?.seq;
  return typeof seq === "number" && Number.isInteger(seq) ? seq : 0;
}

/** En tråd som lämnats med en obesvarad fråga. */
export interface LamnadTrad {
  viewKey: string;
  fiscalYearId: string | null;
  since: number;
}

export interface UseTradAlternativ {
  /** Ett nytt textsvar från agenten kom i den här tråden (inte en återuppspelning). */
  onAgentSvar?: () => void;
  /** Tråden stängdes (vy- eller årsbyte) medan svaret ännu inte kommit. */
  onLamnadUtanSvar?: (trad: LamnadTrad) => void;
}

export interface UseTrad {
  inlagg: Inlagg[];
  strommande: Strommande | null;
  /**
   * `true` när servern lagrat meddelandet, `false` när POST misslyckades.
   * Vid `false` är det optimistiska inlägget borttaget och `fel` satt —
   * anroparen (C5:s `ChattFalt`) behåller då texten i fältet.
   */
  skicka: (text: string, attachments?: readonly string[]) => Promise<boolean>;
  laddar: boolean;
  /** Senaste felet från GET eller POST; nollställs av nästa lyckade. */
  fel: unknown;
  /**
   * Nollställningsgränsen: inlägg med `seq` ≤ den går inte längre till
   * agenten och fälls ihop ovanför avdelaren. 0 = aldrig nollställd.
   */
  kontextFran: number;
  nollstalldVid: string | null;
  /**
   * Nollställ konversationen. `false` när servern sa nej (t.ex. `409` medan
   * agenten svarar). Rör inte `fel`: den raden säger att tråden inte kunde
   * nås, och knappen säger själv att nollställningen misslyckades.
   * Ingenting försvinner ur tråden.
   */
  nollstall: () => Promise<boolean>;
}

let lopnummer = 0;

/**
 * `fiscalYearId` är årsväljarens år (en tråd per vy och
 * räkenskapsår). `null` = innevarande år, som servern löser själv. Byte av år
 * byter tråd precis som byte av vy: strömmen stängs, den nya tråden läses.
 */
export function useTrad(
  viewKey: string,
  fiscalYearId: string | null = null,
  alternativ: UseTradAlternativ = {}
): UseTrad {
  const [tillstand, dispatch] = useReducer(tradReducer, undefined, tomTrad);
  const [laddar, setLaddar] = useState(true);
  const [fel, setFel] = useState<unknown>(null);
  const qc = useQueryClient();
  // Samma utloggning som resten av appen. Det finns ingen 401-hantering i
  // axios-instansen att återanvända (C2), så strömmen får den härifrån.
  const { logout } = useAuth();
  const vyRef = useRef<Vy | null>(null);
  // Anroparens callbacks byts varje rendering; strömmen ska inte öppnas om
  // för det.
  const alt = useRef(alternativ);
  useLayoutEffect(() => {
    alt.current = alternativ;
  });

  /** Det `useTrad` själv behöver veta om en händelse, före reducern. */
  const notera = useCallback((vy: Vy, h: SseHandelse) => {
    const seq = seqAv(h);
    const ny = seq > vy.maxSeq;
    if (seq > 0) vy.maxSeq = Math.max(vy.maxSeq, seq);
    if (h.event === "message.created" || h.event === "message.delta") vy.vantarSvar = true;
    if (arAgentText(h) && (ny || seq === 0)) {
      vy.vantarSvar = false;
      alt.current.onAgentSvar?.();
    }
  }, []);

  const paHandelse = useCallback(
    (h: SseHandelse) => {
      dispatch({ typ: "handelse", handelse: h });
      // Headerns agentläge tänds och släcks med svaret. Inte vid
      // `message.delta`, som kommer en gång per textbit.
      if (h.event === "message.created" || h.event === "message.completed") {
        void qc.invalidateQueries({ queryKey: AGENTSTATUS_NYCKEL });
      }
      if (h.event === "view.changed") {
        // En koppling (flode-underlag §9.3) blir `Nyss kopplad` i vyn. Före
        // invalideringen: raden tas ur listorna som de ser ut nu.
        const koppling = lasKoppling(h.data);
        if (koppling) kopplingKlar(qc, koppling.voucherId, koppling.sourceId);
        // En frånkoppling (underlag-ersatt): raden är inte längre kopplad.
        const frankoppling = lasFrankoppling(h.data);
        if (frankoppling) kopplingBorttagen(qc, frankoppling.voucherId);
        // Headern, besluten, förslagen och verifikationslistan kan alla ha
        // följt med (§6.3; flode-verifikationer §14.4 testfall 47).
        void qc.invalidateQueries({ queryKey: OVERVIEW_NYCKEL });
        void qc.invalidateQueries({ queryKey: BESLUT_NYCKEL });
        void qc.invalidateQueries({ queryKey: DRAFTS_NYCKEL });
        void qc.invalidateQueries({ queryKey: VOUCHERS_NYCKEL });
        // Ett utfärdande: Fakturerings listor.
        void qc.invalidateQueries({ queryKey: FAKTUROR_NYCKEL });
        // En bokförd lön eller AGI: Löners körningar.
        void qc.invalidateQueries({ queryKey: LONER_NYCKEL });
      } else if (h.event === "message.completed") {
        const typ = (h.data as { type?: unknown } | null)?.type;
        if (typeof typ === "string" && BESLUTSTYPER.has(typ)) {
          void qc.invalidateQueries({ queryKey: BESLUT_NYCKEL });
        }
        if (typeof typ === "string" && FORSLAGSTYPER.has(typ)) {
          void qc.invalidateQueries({ queryKey: DRAFTS_NYCKEL });
        }
      }
    },
    [qc]
  );

  /** En ström per vy; ett andra anrop är en no-op (§6.2 punkt 5). */
  const oppna = useCallback(
    (vy: Vy, since: number) => {
      if (vy.stromOppen || vy.avbryt.signal.aborted) return;
      vy.stromOppen = true;
      void oppnaStrom({
        viewKey: vy.viewKey,
        ...(vy.fiscalYearId ? { fiscalYearId: vy.fiscalYearId } : {}),
        since,
        signal: vy.avbryt.signal,
        onHandelse: (h) => {
          notera(vy, h);
          paHandelse(h);
        },
        onObehorig: logout,
      });
    },
    [paHandelse, logout, notera]
  );

  useEffect(() => {
    const vy: Vy = {
      viewKey,
      fiscalYearId,
      avbryt: new AbortController(),
      stromOppen: false,
      maxSeq: 0,
      vantarSvar: false,
    };
    vyRef.current = vy;
    dispatch({ typ: "nollstall" });
    setLaddar(true);
    setFel(null);

    (fiscalYearId ? hamtaTrad(viewKey, fiscalYearId) : hamtaTrad(viewKey))
      .then((svar) => {
        if (vy.avbryt.signal.aborted) return;
        vy.maxSeq = Math.max(vy.maxSeq, svar.cursor);
        dispatch({
          typ: "hamtad",
          posts: svar.posts,
          cursor: svar.cursor,
          kontextFran: svar.context_from_seq,
          nollstalldVid: svar.context_reset_at,
        });
        // `thread_id: null` = ingen har sagt något här i år; ingen ström
        // förrän första POST skapat tråden (§6.2 punkt 1, testfall 8).
        if (svar.thread_id !== null) oppna(vy, svar.cursor);
      })
      .catch((e: unknown) => {
        if (!vy.avbryt.signal.aborted) setFel(e);
      })
      .finally(() => {
        if (!vy.avbryt.signal.aborted) setLaddar(false);
      });

    // Vybyte och avmontering stänger strömmen och gör varje svar som
    // fortfarande är i flykt för den här vyn verkningslöst.
    return () => {
      vy.avbryt.abort();
      if (vy.vantarSvar) {
        alt.current.onLamnadUtanSvar?.({ viewKey, fiscalYearId, since: vy.maxSeq });
      }
    };
  }, [viewKey, fiscalYearId, oppna]);

  const skicka = useCallback(
    async (text: string, attachments: readonly string[] = []): Promise<boolean> => {
      const vy = vyRef.current;
      if (!vy || vy.avbryt.signal.aborted) return false;
      const lokaltId = `${LOKALT_PREFIX}${++lopnummer}`;
      // Utan text finns inget att visa i förväg: servern skriver då bara
      // `user_file`-inläggen, och klienten hittar
      // inte på en text åt människan. Filkorten kommer med POST-svaret.
      if (text !== "") {
        dispatch({ typ: "optimistisk", id: lokaltId, text, skapad: new Date().toISOString() });
      }

      // Före POST: byter människan vy medan det är i flykt ska svaret ändå
      // bevakas (`onLamnadUtanSvar`).
      vy.vantarSvar = true;
      try {
        // Utan bilagor: samma anrop som före `flode-underlag`.
        // Utan valt år: samma anrop som innan tråden fick sitt år.
        const svar = vy.fiscalYearId
          ? await skickaMeddelande(vy.viewKey, text, attachments, vy.fiscalYearId)
          : attachments.length > 0
            ? await skickaMeddelande(vy.viewKey, text, attachments)
            : await skickaMeddelande(vy.viewKey, text);
        // Svaret hör till vyn som var aktiv när människan tryckte. Har hon
        // bytt vy sedan dess är den nya vyns tråd en annan tråd.
        if (vy.avbryt.signal.aborted) return true;
        vy.maxSeq = Math.max(vy.maxSeq, svar.cursor);
        dispatch({ typ: "skickad", lokaltId, posts: svar.posts, cursor: svar.cursor });
        // Ett bifogat underlag öppnas om på servern (`reopen_for_thread`) och
        // beslutet om det lämnar kön. Utan omläsning står kortet kvar tills
        // nästa `view.changed`, och det ser ut som att svaret saknas.
        if (attachments.length > 0) {
          void qc.invalidateQueries({ queryKey: BESLUT_NYCKEL });
          void qc.invalidateQueries({ queryKey: OVERVIEW_NYCKEL });
        }
        setFel(null);
        oppna(vy, svar.cursor);
        return true;
      } catch (e) {
        if (vy.avbryt.signal.aborted) return false;
        // Det optimistiska tas BORT, det markeras inte. Ett inlägg som står
        // kvar i tråden påstår att servern har det — och tråden är
        // append-only-bokens samtal, där ett påstående om vad som sagts ska
        // vara sant (antagande 2). Texten går inte förlorad: `false` säger
        // till fältet att behålla den, och `fel` bär orsaken.
        vy.vantarSvar = false;
        dispatch({ typ: "misslyckad", lokaltId });
        setFel(e);
        return false;
      }
    },
    [oppna, qc]
  );

  const nollstall = useCallback(async (): Promise<boolean> => {
    const vy = vyRef.current;
    if (!vy || vy.avbryt.signal.aborted) return false;
    try {
      const svar = vy.fiscalYearId
        ? await nollstallTrad(vy.viewKey, vy.fiscalYearId)
        : await nollstallTrad(vy.viewKey);
      if (vy.avbryt.signal.aborted) return true;
      dispatch({
        typ: "kontextNollstalld",
        kontextFran: svar.context_from_seq,
        nollstalldVid: svar.context_reset_at,
      });
      return true;
    } catch {
      return false;
    }
  }, []);

  const inlagg = useMemo(() => listaInlagg(tillstand), [tillstand]);

  return {
    inlagg,
    strommande: tillstand.strommande,
    skicka,
    laddar,
    fel,
    kontextFran: tillstand.kontextFran,
    nollstalldVid: tillstand.nollstalldVid,
    nollstall,
  };
}
