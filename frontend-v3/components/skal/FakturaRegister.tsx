"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { FakturaFormular } from "@/components/skal/FakturaFormular";
import { FakturaUtfardad } from "@/components/skal/FakturaSkicka";
import { FAKTURA_FORMULAR_ID, useFakturaFormular } from "@/components/skal/FakturaKontext";
import { FALT, Knapp, Rubrik } from "@/components/skal/Formular";
import { ArtikelFormular, KundFormular } from "@/components/skal/RegisterFormular";
import { fakturaApi, fyllFel } from "@/lib/skal/fakturaformular";
import { VyBanner } from "@/components/skal/VyBanner";
import { formatBelopp } from "@/lib/skal/format";
import { ARTIKLAR_NYCKEL, KUNDER_NYCKEL, artikelMeta, kundMeta, useArtiklar, useKunder } from "@/lib/skal/kunder";

/**
 * Fakturors egna delar runt listan: överst fältet och `Ny faktura`, sist
 * registren (Kunder, Artiklar), där fakturorna skrivs ur dem.
 */

/** Överst i Fakturor: fältet, och formuläret som det öppnar. */
export function FakturaAtgarder() {
  const faktura = useFakturaFormular();
  const oppet = faktura?.oppet;
  // Här och inte i fältet, så att texten står kvar efter `Avbryt`.
  const [mening, setMening] = useState("");

  return (
    <div id={FAKTURA_FORMULAR_ID} className="flex scroll-mt-4 flex-col pt-[14px]">
      {!oppet && <FakturaFalt text={mening} onText={setMening} />}
      {oppet?.typ === "utfardad" && (
        <FakturaUtfardad invoiceId={oppet.invoiceId} nummer={oppet.nummer} onKlar={() => faktura?.stang()} />
      )}
      {oppet && oppet.typ !== "utfardad" && (
        <FakturaFormular
          key={"draftId" in oppet ? `${oppet.typ}:${oppet.draftId}` : oppet.typ}
          draftId={oppet.typ === "andra" ? oppet.draftId : undefined}
          kopiaAv={oppet.typ === "kopia" ? oppet.draftId : undefined}
          ifylld={oppet.typ === "ifylld" ? oppet.ifylld : undefined}
          notering={oppet.typ === "ny" ? oppet.notering : undefined}
          onKlar={(sparad) => {
            if (sparad) setMening("");
            faktura?.stang();
          }}
          onUtfardad={(invoiceId, nummer) => {
            setMening("");
            faktura?.visaUtfardad(invoiceId, nummer);
          }}
        />
      )}
    </div>
  );
}

/**
 * En väg in: `Ny faktura`. Med text i fältet ("Acme, 42 timmar i december")
 * fyller agenten i formuläret, utan text den förra fakturan. Kan agenten inte
 * öppnas formuläret ändå, med orsaken. Ingenting sparas här.
 */
function FakturaFalt({ text, onText }: { text: string; onText: (t: string) => void }) {
  const faktura = useFakturaFormular();
  const fyll = useMutation({
    mutationFn: (t: string) => fakturaApi.fyll(t),
    onSuccess: (ifylld) => faktura?.oppnaIfylld(ifylld),
    onError: (e) => faktura?.oppnaNy(fyllFel(e)),
  });
  return (
    <form
      className="flex gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (fyll.isPending) return;
        if (text.trim()) fyll.mutate(text.trim());
        else faktura?.oppnaNy();
      }}
    >
      <input
        aria-label="Vad ska faktureras?"
        placeholder="T.ex. Acme, 42 h i december"
        maxLength={1000}
        value={text}
        disabled={fyll.isPending}
        onChange={(e) => onText(e.target.value)}
        className={`${FALT} min-w-0 flex-1`}
      />
      <Knapp disabled={fyll.isPending}>{fyll.isPending ? "Fyller i…" : "Ny faktura"}</Knapp>
    </form>
  );
}

const NY_KUND = "__ny-kund__";
const NY_ARTIKEL = "__ny-artikel__";

/** Sist i Fakturor: registren, med `ändra` per rad. */
export function FakturaRegisterLista() {
  const kunder = useKunder();
  const artiklar = useArtiklar();
  const queryClient = useQueryClient();
  // Raden som ändras, eller `NY_KUND`/`NY_ARTIKEL`.
  const [andrar, setAndrar] = useState<string | null>(null);

  if (kunder.isError || artiklar.isError) {
    return (
      <div className="mt-[14px]">
        <VyBanner ton="fel" text="Kunderna och artiklarna kunde inte läsas. Ladda om sidan." />
      </div>
    );
  }
  if (!kunder.data || !artiklar.data) return null;

  return (
    <div data-testid="faktura-register">
      <RegisterRubrik text="Kunder" ny="Ny kund" onNy={() => setAndrar(NY_KUND)} />
      {andrar === NY_KUND && (
        <div className="py-3">
          <KundFormular
            onSparad={() => {
              void queryClient.invalidateQueries({ queryKey: KUNDER_NYCKEL });
              setAndrar(null);
            }}
            onAvbryt={() => setAndrar(null)}
          />
        </div>
      )}
      {kunder.data.length === 0 && <Tom text="Inga kunder än." />}
      {kunder.data.map((k) =>
        andrar === k.id ? (
          <div key={k.id} className="py-3">
            <KundFormular
              kund={k}
              onSparad={() => {
                void queryClient.invalidateQueries({ queryKey: KUNDER_NYCKEL });
                setAndrar(null);
              }}
              onAvbryt={() => setAndrar(null)}
            />
          </div>
        ) : (
          <RegisterRad key={k.id} titel={k.name} meta={kundMeta(k)} hoger="" onAndra={() => setAndrar(k.id)} />
        )
      )}

      <RegisterRubrik text="Artiklar" ny="Ny artikel" onNy={() => setAndrar(NY_ARTIKEL)} />
      {andrar === NY_ARTIKEL && (
        <div className="py-3">
          <ArtikelFormular
            onSparad={() => {
              void queryClient.invalidateQueries({ queryKey: ARTIKLAR_NYCKEL });
              setAndrar(null);
            }}
            onAvbryt={() => setAndrar(null)}
          />
        </div>
      )}
      {artiklar.data.length === 0 && <Tom text="Inga artiklar än." />}
      {artiklar.data.map((a) =>
        andrar === a.id ? (
          <div key={a.id} className="py-3">
            <ArtikelFormular
              artikel={a}
              onSparad={() => {
                void queryClient.invalidateQueries({ queryKey: ARTIKLAR_NYCKEL });
                setAndrar(null);
              }}
              onAvbryt={() => setAndrar(null)}
            />
          </div>
        ) : (
          <RegisterRad
            key={a.id}
            titel={a.name}
            meta={artikelMeta(a)}
            hoger={formatBelopp(a.unit_price)}
            onAndra={() => setAndrar(a.id)}
          />
        )
      )}
    </div>
  );
}

function RegisterRubrik({ text, ny, onNy }: { text: string; ny: string; onNy: () => void }) {
  return (
    <div className="flex items-end justify-between gap-3">
      <Rubrik>{text}</Rubrik>
      <button
        type="button"
        onClick={onNy}
        className="pb-[6px] text-[13px] text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline"
      >
        {ny}
      </button>
    </div>
  );
}

function Tom({ text }: { text: string }) {
  return <div className="py-[7px] text-[13px] text-bok-meta">{text}</div>;
}

function RegisterRad({
  titel,
  meta,
  hoger,
  onAndra,
}: {
  titel: string;
  meta: string;
  hoger: string;
  onAndra: () => void;
}) {
  return (
    <div data-testid="registerrad" className="flex items-baseline gap-3 border-b border-bok-linje-svagast py-[7px]">
      <div className="min-w-0 flex-1">
        <div className="text-[14px] leading-[1.35] text-bok-text">{titel}</div>
        <div className="bok-mono pt-[2px] text-[11px] leading-[1.45] text-bok-meta">
          {meta}
          {meta && " · "}
          <button
            type="button"
            onClick={onAndra}
            aria-label={`Ändra ${titel}`}
            className="text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline"
          >
            ändra
          </button>
        </div>
      </div>
      {hoger && <span className="bok-mono bok-tal shrink-0 text-[14px]">{hoger}</span>}
    </div>
  );
}

