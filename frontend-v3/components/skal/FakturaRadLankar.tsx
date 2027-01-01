"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useFakturaFormular } from "@/components/skal/FakturaKontext";
import { useBeslutFokus } from "@/components/skal/BeslutFokus";
import { useUtfardaFaktura, utfardaFelText } from "@/hooks/useUtfardaFaktura";
import apiClient from "@/lib/api";
import { DRAFTS_NYCKEL, FAKTUROR_NYCKEL, UTFARDA_KVAR } from "@/lib/chattyta/api";
import { oppnaPdf } from "@/lib/chattyta/pdf";
import { fakturaApi, idag, mailtoLank, serverFel } from "@/lib/skal/fakturaformular";
import type { VyRadData } from "@/lib/skal/vydata";

/**
 * Fakturors länkar i radens metarad (`VyRad`): stegen från utkast till
 * skickad faktura, var och en ett tryck.
 */

const LANK = "text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline disabled:no-underline disabled:opacity-70";

function Lank({
  text,
  titel,
  forsta,
  onTryck,
  disabled,
}: {
  text: string;
  titel?: string;
  forsta: boolean;
  onTryck: () => void;
  disabled?: boolean;
}) {
  return (
    <>
      {!forsta && " · "}
      <button type="button" title={titel} disabled={disabled} onClick={onTryck} className={LANK}>
        {text}
      </button>
    </>
  );
}

function Fel({ text }: { text: string }) {
  return (
    <span role="status" className="bok-mono block w-full pt-[2px] text-[11px] text-bok-fel-meta">
      {text}
    </span>
  );
}

/** Att utfärda: `utfärda` · `ändra` · `ta bort` · `visa i chatten`. */
export function UtkastLankar({ utkast, forsta }: { utkast: NonNullable<VyRadData["utkast"]>; forsta: boolean }) {
  const queryClient = useQueryClient();
  const formular = useFakturaFormular();
  const { visaInlagg } = useBeslutFokus();
  const { lage, langsam, utfarda } = useUtfardaFaktura(utkast.draftId, utkast.forslag);
  const [tarBort, setTarBort] = useState<"redo" | "fraga" | "tar" | "fel">("redo");

  const serverFel = lage.lage === "redo" ? utkast.serverFel : null;
  const felText =
    lage.lage === "fel"
      ? utfardaFelText(lage.kod)
      : lage.lage === "natverk"
        ? "Svaret kom inte fram. Försök igen — ett utkast kan bara bli en faktura."
        : serverFel
          ? utfardaFelText(serverFel)
          : null;
  const kanUtfarda =
    lage.lage === "redo" ? !serverFel || UTFARDA_KVAR.has(serverFel) : lage.lage === "natverk" || (lage.lage === "fel" && lage.kvar);

  if (lage.lage === "utfardar") {
    return <>{!forsta && " · "}{langsam ? "utfärdar fortfarande…" : "utfärdar…"}</>;
  }
  if (lage.lage === "utfardad") return <>{!forsta && " · "}utfärdad</>;
  if (lage.lage === "ersatt") return <>{!forsta && " · "}ersatt av ett nytt förslag</>;

  const taBort = () => {
    setTarBort("tar");
    fakturaApi
      .taBort(utkast.draftId)
      .then(() =>
        Promise.all([
          queryClient.invalidateQueries({ queryKey: FAKTUROR_NYCKEL }),
          queryClient.invalidateQueries({ queryKey: DRAFTS_NYCKEL }),
        ])
      )
      .catch(() => setTarBort("fel"));
  };

  return (
    <>
      {kanUtfarda && (
        <Lank text={lage.lage === "natverk" ? "försök igen" : "utfärda"} titel="Utfärda: bokför fakturan och skapa PDF:en" forsta={forsta} onTryck={utfarda} />
      )}
      {formular && (
        <Lank text="ändra" titel="Öppna i formuläret" forsta={forsta && !kanUtfarda} onTryck={() => formular.andra(utkast.draftId)} />
      )}
      {tarBort === "fraga" ? (
        <>
          {" · ta bort? "}
          <button type="button" onClick={taBort} className={LANK}>
            ja
          </button>
          {" / "}
          <button type="button" onClick={() => setTarBort("redo")} className={LANK}>
            nej
          </button>
        </>
      ) : (
        <Lank
          text={tarBort === "tar" ? "tar bort…" : "ta bort"}
          titel="Förkasta utkastet. Det raderas inte; det står kvar som förkastat."
          forsta={false}
          disabled={tarBort === "tar"}
          onTryck={() => setTarBort("fraga")}
        />
      )}
      {utkast.postId && (
        <Lank
          text="visa i chatten"
          titel="Kortet i Fakturerings tråd"
          forsta={false}
          onTryck={() => visaInlagg("betala.fakturering", utkast.postId!)}
        />
      )}
      {felText && <Fel text={felText} />}
      {tarBort === "fel" && <Fel text="Utkastet kunde inte tas bort. Ladda om och försök igen." />}
    </>
  );
}

/** Hämtar PDF:en som blob och sparar den med fakturans namn. */
async function laddaNerPdf(pdfUrl: string, filnamn: string): Promise<void> {
  const { data } = await apiClient.get<Blob>(pdfUrl, { responseType: "blob" });
  const url = URL.createObjectURL(data);
  const a = document.createElement("a");
  a.href = url;
  a.download = filnamn;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** Att skicka och skickade: `pdf` · `skriv e-post` · `markera skickad` / `ångra skickad`. */
export function SkickaLankar({ skicka, forsta }: { skicka: NonNullable<VyRadData["skicka"]>; forsta: boolean }) {
  const queryClient = useQueryClient();
  const [markerar, setMarkerar] = useState(false);
  const [datum, setDatum] = useState(idag);
  const [lage, setLage] = useState<"redo" | "skickar">("redo");
  const [fel, setFel] = useState<string | null>(null);

  const uppdatera = () => queryClient.invalidateQueries({ queryKey: FAKTUROR_NYCKEL });
  const markera = () => {
    setLage("skickar");
    setFel(null);
    fakturaApi
      .markeraSkickad(skicka.invoiceId, datum)
      .then(() => {
        setMarkerar(false);
        return uppdatera();
      })
      .catch((e: unknown) => setFel(serverFel(e, "Fakturan kunde inte markeras som skickad.")))
      .finally(() => setLage("redo"));
  };
  const angra = () => {
    setLage("skickar");
    setFel(null);
    fakturaApi
      .angraSkickad(skicka.invoiceId)
      .then(uppdatera)
      .catch((e: unknown) => setFel(serverFel(e, "Det gick inte att ångra.")))
      .finally(() => setLage("redo"));
  };
  const skrivEpost = () => {
    setFel(null);
    if (skicka.pdfUrl) {
      void laddaNerPdf(skicka.pdfUrl, skicka.filnamn).catch(() => setFel("PDF:en kunde inte hämtas."));
    }
    if (skicka.epost) window.location.href = mailtoLank(skicka.epost);
  };

  const falt =
    "bok-mono rounded-md border border-bok-linje bg-bok-yta px-2 py-[3px] text-[12px] text-bok-text focus:border-bok-lank focus:outline-none";

  return (
    <>
      {skicka.pdfUrl && (
        <Lank text="pdf" titel="Öppna den sparade PDF:en" forsta={forsta} onTryck={() => void oppnaPdf(skicka.pdfUrl!)} />
      )}
      {!skicka.skickad && skicka.epost && (
        <Lank
          text="skriv e-post"
          titel={
            skicka.epost.to
              ? `Laddar ner PDF:en och öppnar ett mejl till ${skicka.epost.to}. Bifoga PDF:en.`
              : "Laddar ner PDF:en och öppnar ett mejl. Kunden saknar e-post."
          }
          forsta={forsta && !skicka.pdfUrl}
          onTryck={skrivEpost}
        />
      )}
      {!skicka.skickad && !markerar && (
        <Lank
          text="markera skickad"
          titel="När du har skickat fakturan"
          forsta={forsta && !skicka.pdfUrl && !skicka.epost}
          onTryck={() => setMarkerar(true)}
        />
      )}
      {skicka.skickad && (
        <Lank
          text={lage === "skickar" ? "ångrar…" : "ångra skickad"}
          titel={`Markerad som skickad ${skicka.skickad}`}
          forsta={forsta && !skicka.pdfUrl}
          disabled={lage === "skickar"}
          onTryck={angra}
        />
      )}
      {!skicka.skickad && skicka.epost && !skicka.epost.to && (
        <Fel text="Kunden saknar e-post. Lägg till den under Kunder längre ner." />
      )}
      {markerar && (
        <span className="flex flex-wrap items-center gap-2 pt-1">
          <input
            type="date"
            aria-label="Skickad"
            value={datum}
            min={skicka.fakturadatum}
            max={idag()}
            onChange={(e) => setDatum(e.target.value)}
            className={falt}
          />
          <button
            type="button"
            disabled={lage === "skickar" || !/^\d{4}-\d{2}-\d{2}$/.test(datum)}
            onClick={markera}
            className="bok-mono text-[12px] text-bok-lank hover:underline disabled:opacity-60"
          >
            {lage === "skickar" ? "markerar…" : "markera"}
          </button>
          <button type="button" onClick={() => setMarkerar(false)} className="bok-mono text-[12px] text-bok-meta hover:underline">
            avbryt
          </button>
        </span>
      )}
      {fel && <Fel text={fel} />}
    </>
  );
}

/** `ny likadan`: en ny faktura ifylld som den här. Ingenting sparas förrän i formuläret. */
export function LikadanLank({ draftId, forsta }: { draftId: string; forsta: boolean }) {
  const formular = useFakturaFormular();
  if (!formular) return null;
  return (
    <Lank
      text="ny likadan"
      titel="Ny faktura med samma kund, rader och priser"
      forsta={forsta}
      onTryck={() => formular.kopiera(draftId)}
    />
  );
}

/** En betald faktura: bara `pdf`. */
export function PdfLank({ pdfUrl, forsta }: { pdfUrl: string; forsta: boolean }) {
  return <Lank text="pdf" titel="Öppna den sparade PDF:en" forsta={forsta} onTryck={() => void oppnaPdf(pdfUrl)} />;
}
