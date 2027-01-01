"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { FakturaFormular } from "@/components/skal/FakturaFormular";
import { FakturaGuide } from "@/components/skal/FakturaGuide";
import { FAKTURA_FORMULAR_ID, useFakturaFormular } from "@/components/skal/FakturaKontext";
import { FALT, Knapp, Rubrik } from "@/components/skal/Formular";
import { ArtikelFormular, KundFormular, Ruta } from "@/components/skal/RegisterFormular";
import { fakturaApi, fyllFel } from "@/lib/skal/fakturaformular";
import { VyBanner } from "@/components/skal/VyBanner";
import { formatBelopp } from "@/lib/skal/format";
import { ARTIKLAR_NYCKEL, KUNDER_NYCKEL, artikelMeta, kundMeta, useArtiklar, useKunder } from "@/lib/skal/kunder";

/**
 * Fakturors egna delar runt listan: överst fältet där en mening blir en
 * ifylld faktura, och knapparna `Ny faktura`, `Ny kund` och `Ny artikel`; sist registren (Kunder, Artiklar). Kunder och
 * artiklar låg tidigare under Inställningar; de står här, där fakturorna
 * skrivs ur dem.
 */


type Oppet = "kund" | "artikel" | null;

/** Överst i Fakturor: fältet och tre knappar, och formuläret som de fäller ut. */
export function FakturaAtgarder() {
  const faktura = useFakturaFormular();
  const queryClient = useQueryClient();
  const [oppet, setOppet] = useState<Oppet>(null);
  const fakturaOppen = !!faktura?.oppet;
  // Här och inte i fältet, så att texten står kvar efter `Avbryt`.
  const [mening, setMening] = useState("");

  return (
    <div id={FAKTURA_FORMULAR_ID} className="flex scroll-mt-4 flex-col pt-[14px]">
      {!fakturaOppen && oppet === null && (
        <div className="flex flex-col gap-3" data-testid="faktura-atgarder">
          <FakturaFalt text={mening} onText={setMening} />
          <div className="flex flex-wrap gap-2">
            <Knapp type="button" sekundar onClick={() => faktura?.oppnaNy()}>
              Ny faktura
            </Knapp>
            <Knapp type="button" sekundar onClick={() => setOppet("kund")}>
              Ny kund
            </Knapp>
            <Knapp type="button" sekundar onClick={() => setOppet("artikel")}>
              Ny artikel
            </Knapp>
          </div>
          <FakturaGuide />
        </div>
      )}
      {fakturaOppen && faktura?.oppet && (
        <FakturaFormular
          key={"draftId" in faktura.oppet ? `${faktura.oppet.typ}:${faktura.oppet.draftId}` : faktura.oppet.typ}
          draftId={faktura.oppet.typ === "andra" ? faktura.oppet.draftId : undefined}
          kopiaAv={faktura.oppet.typ === "kopia" ? faktura.oppet.draftId : undefined}
          ifylld={faktura.oppet.typ === "ifylld" ? faktura.oppet.ifylld : undefined}
          onKlar={(sparad) => {
            if (sparad) setMening("");
            faktura.stang();
          }}
        />
      )}
      {!fakturaOppen && oppet === "kund" && (
        <Ruta rubrik="Ny kund">
          <KundFormular
            onSparad={() => {
              void queryClient.invalidateQueries({ queryKey: KUNDER_NYCKEL });
              setOppet(null);
            }}
            onAvbryt={() => setOppet(null)}
          />
        </Ruta>
      )}
      {!fakturaOppen && oppet === "artikel" && (
        <Ruta rubrik="Ny artikel">
          <ArtikelFormular
            onSparad={() => {
              void queryClient.invalidateQueries({ queryKey: ARTIKLAR_NYCKEL });
              setOppet(null);
            }}
            onAvbryt={() => setOppet(null)}
          />
        </Ruta>
      )}
    </div>
  );
}

/**
 * "Acme, 42 timmar i december": agenten fyller i formuläret. Ingenting sparas
 * förrän människan utfärdar eller sparar utkastet.
 */
function FakturaFalt({ text, onText }: { text: string; onText: (t: string) => void }) {
  const faktura = useFakturaFormular();
  const fyll = useMutation({
    mutationFn: (t: string) => fakturaApi.fyll(t),
    onSuccess: (ifylld) => faktura?.oppnaIfylld(ifylld),
  });
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim() && !fyll.isPending) fyll.mutate(text.trim());
      }}
    >
      <label htmlFor="faktura-falt" className="text-[14px] font-medium text-bok-text">
        Vad ska faktureras?
      </label>
      <div className="flex gap-2">
        <input
          id="faktura-falt"
          aria-describedby="faktura-falt-hjalp"
          placeholder="T.ex. Acme, 42 timmar i december"
          maxLength={1000}
          value={text}
          disabled={fyll.isPending}
          onChange={(e) => onText(e.target.value)}
          className={`${FALT} min-w-0 flex-1`}
        />
        <Knapp disabled={fyll.isPending || !text.trim()}>{fyll.isPending ? "Fyller i…" : "Fyll i"}</Knapp>
      </div>
      <p id="faktura-falt-hjalp" className="m-0 text-[12px] leading-[1.5] text-bok-meta">
        Agenten fyller i fakturan och du kontrollerar den. Inget sparas eller bokförs förrän du trycker Utfärda eller
        Spara utkast.
      </p>
      {fyll.isError && <VyBanner ton="fel" text={fyllFel(fyll.error)} />}
    </form>
  );
}

/** Sist i Fakturor: registren, med `ändra` per rad. */
export function FakturaRegisterLista() {
  const kunder = useKunder();
  const artiklar = useArtiklar();
  const queryClient = useQueryClient();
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
      <Rubrik>Kunder</Rubrik>
      {kunder.data.length === 0 && <Tom text="Inga kunder än. Lägg till en med Ny kund." />}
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

      <Rubrik>Artiklar</Rubrik>
      {artiklar.data.length === 0 && <Tom text="Inga artiklar än. Lägg till en med Ny artikel." />}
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

