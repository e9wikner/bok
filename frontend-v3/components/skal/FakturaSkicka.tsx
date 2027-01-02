"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Knapp } from "@/components/skal/Formular";
import { Ruta } from "@/components/skal/RegisterFormular";
import { FAKTUROR_NYCKEL } from "@/lib/chattyta/api";
import { laddaNerPdf, oppnaPdf } from "@/lib/chattyta/pdf";
import { skickaData } from "@/lib/skal/betala";
import { fakturaApi, idag, mailtoLank, serverFel } from "@/lib/skal/fakturaformular";
import { formatBelopp } from "@/lib/skal/format";
import type { VyRadData } from "@/lib/skal/vydata";

/**
 * Nästa steg för en utfärdad faktura, som en knapp: `Skicka` hämtar PDF:en
 * och öppnar mejlet. Webbläsaren kan inte bifoga den, så knappen byts mot det
 * som återstår: bifoga filen, och säg att mejlet är skickat.
 */
export function SkickaKnapp({
  skicka,
  liten = false,
  onSkickad,
}: {
  skicka: NonNullable<VyRadData["skicka"]>;
  /** I en rad; annars i rutan efter utfärdandet. */
  liten?: boolean;
  onSkickad?: () => void;
}) {
  const queryClient = useQueryClient();
  const [lage, setLage] = useState<"redo" | "oppnat" | "markerar">("redo");
  const [fel, setFel] = useState<string | null>(null);

  const oppna = () => {
    setFel(null);
    if (skicka.pdfUrl) void laddaNerPdf(skicka.pdfUrl, skicka.filnamn).catch(() => setFel("PDF:en kunde inte hämtas."));
    if (skicka.epost) window.location.href = mailtoLank(skicka.epost);
    setLage("oppnat");
  };
  const markera = () => {
    setFel(null);
    setLage("markerar");
    fakturaApi
      .markeraSkickad(skicka.invoiceId, idag())
      .then(() => {
        onSkickad?.();
        return queryClient.invalidateQueries({ queryKey: FAKTUROR_NYCKEL });
      })
      .catch((e: unknown) => {
        setFel(serverFel(e, "Fakturan kunde inte markeras som skickad."));
        setLage("oppnat");
      });
  };

  return (
    <span className="flex flex-wrap items-center gap-2 font-sans">
      {lage === "redo" ? (
        <Knapp type="button" liten={liten} onClick={oppna}>
          {!liten && skicka.epost?.to ? `Skicka till ${skicka.epost.to}` : "Skicka"}
        </Knapp>
      ) : (
        <>
          <span className="w-full text-[13px] text-bok-text">Bifoga {skicka.filnamn} i mejlet.</span>
          <Knapp type="button" liten={liten} disabled={lage === "markerar"} onClick={markera}>
            Mejlet är skickat
          </Knapp>
          <Knapp type="button" liten={liten} sekundar disabled={lage === "markerar"} onClick={oppna}>
            Öppna mejlet igen
          </Knapp>
        </>
      )}
      {fel && (
        <span role="status" className="w-full text-[12px] text-bok-fel-meta">
          {fel}
        </span>
      )}
    </span>
  );
}

/** Direkt efter utfärdandet, på formulärets plats: fakturan, och `Skicka`. */
export function FakturaUtfardad({ invoiceId, nummer, onKlar }: { invoiceId: string; nummer: string; onKlar: () => void }) {
  const fakturor = useQuery({ queryKey: [...FAKTUROR_NYCKEL, "alla"], queryFn: fakturaApi.alla, staleTime: 0 });
  const faktura = fakturor.data?.find((f) => f.id === invoiceId);
  const skicka = faktura && skickaData(faktura);
  return (
    <Ruta rubrik={`Faktura ${nummer} är utfärdad`}>
      {faktura && (
        <div className="text-[14px] text-bok-text-2">
          {faktura.customer_name} · <span className="bok-tal">{formatBelopp(faktura.amount_inc_vat)}</span> kr att betala
          senast {faktura.due_date}
        </div>
      )}
      {skicka && <SkickaKnapp skicka={skicka} onSkickad={onKlar} />}
      <div className="flex flex-wrap gap-3">
        {skicka?.pdfUrl && (
          <Knapp type="button" sekundar onClick={() => void oppnaPdf(skicka.pdfUrl!)}>
            Visa PDF
          </Knapp>
        )}
        <Knapp type="button" sekundar onClick={onKlar}>
          Skicka senare
        </Knapp>
      </div>
    </Ruta>
  );
}
