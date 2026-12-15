"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { FALT, Falt, Knapp, Rubrik } from "@/components/skal/Formular";
import { ModellJamforelse } from "@/components/skal/ModellJamforelse";
import { VyBanner } from "@/components/skal/VyBanner";
import { VyHeaderStatus } from "@/components/skal/VyHeaderStatus";
import { VyRadSkelett } from "@/components/skal/VyRad";
import { felText } from "@/lib/skal/anstallda";
import { lageFarg } from "@/lib/skal/lage";
import {
  MODELL_NYCKEL,
  type Modellstatus,
  andringText,
  leverantorer,
  listaText,
  modellApi,
  modellStatus,
  modellerFor,
  prisText,
  valVarning,
} from "@/lib/skal/modell";

/**
 * Modell (`installningar.modell`): vilken leverantör och modell agenten kör på,
 * för passet och för trådarna. Valet sparas av en inloggad människa; en tråd
 * som redan finns byter modell från nästa tur. Ingen egen tråd.
 *
 * Under valet: listan över valbara modeller, som en människa uppdaterar från
 * leverantörernas katalog, och jämförelsen av modellerna på underlagspasset.
 */
export function ModellVy({ titel, variant }: { titel: string; variant: "desktop" | "mobil" }) {
  const { data, isError } = useQuery({
    queryKey: MODELL_NYCKEL,
    queryFn: modellApi.hamta,
    staleTime: 30 * 1000,
  });
  const status = modellStatus(data, isError);
  const pad = variant === "desktop" ? "px-6" : "px-[18px]";
  // Här och inte i formuläret: ett sparat svar byter nyckel på formuläret.
  const [sparat, setSparat] = useState(false);

  return (
    <div
      className={
        variant === "desktop"
          ? "flex min-h-0 flex-col bg-bok-yta"
          : "bok-dold-skroll flex min-h-0 flex-1 flex-col overflow-auto"
      }
    >
      <VyHeaderStatus titel={titel} status={status.text} fg={lageFarg(status.lage)} variant={variant} />

      <div
        className={
          variant === "desktop"
            ? `bok-dold-skroll flex min-h-0 flex-1 flex-col overflow-auto pb-[136px] pt-1 ${pad}`
            : `flex flex-col bok-mobil-botten ${pad}`
        }
      >
        {isError ? (
          <div className="mt-[14px]">
            <VyBanner ton="fel" text="Modellvalet kunde inte läsas. Ladda om sidan." />
          </div>
        ) : !data ? (
          <div className="pt-5">
            <VyRadSkelett />
          </div>
        ) : (
          <Val
            key={`${data.model}|${data.catalog?.refreshed_at ?? ""}`}
            status={data}
            sparat={sparat}
            setSparat={setSparat}
          />
        )}

        <div className="pt-5 text-[13px] leading-[1.55] text-bok-text-svag [text-wrap:pretty]">
          Valet gäller agentens pass och alla trådar. Körningar som redan gjorts behåller den modell som svarade.
          Nycklarna till leverantörerna ligger i serverns inställningar och visas inte här.
        </div>

        {data && (
          <>
            <Lista status={data} />
            <ModellJamforelse status={data} />
          </>
        )}
      </div>
    </div>
  );
}

function Val({
  status,
  sparat,
  setSparat,
}: {
  status: Modellstatus;
  sparat: boolean;
  setSparat: (v: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const start = status.options.find((o) => o.model === status.model);
  const [leverantor, setLeverantor] = useState(start?.provider ?? status.options[0]?.provider ?? "");
  const [modell, setModell] = useState(status.model);
  const [fel, setFel] = useState<string | null>(null);

  const lista = leverantorer(status.options);
  const modeller = modellerFor(status.options, leverantor);
  const valt = status.options.find((o) => o.model === modell);
  // En pensionerad modell ska ersättas: att spara reservmodellen är också ett val.
  const andrat = modell !== status.model || status.source === "retired";
  const varning = valVarning(valt);

  useEffect(() => {
    if (andrat) setSparat(false);
  }, [andrat, setSparat]);

  const spara = useMutation({
    mutationFn: modellApi.spara,
    onMutate: () => setFel(null),
    onSuccess: (svar) => {
      queryClient.setQueryData(MODELL_NYCKEL, svar);
      setSparat(true);
    },
    onError: (e) => setFel(felText(e, "Modellen kunde inte sparas.")),
  });

  return (
    <form
      className="flex flex-col"
      onSubmit={(e) => {
        e.preventDefault();
        spara.mutate(modell);
      }}
    >
      {!status.runtime_enabled && (
        <div className="mt-[14px]">
          <VyBanner
            ton="varning"
            text="Agenten är avstängd i servern (AGENT_RUNTIME_ENABLED), så valet träder inte i kraft förrän den slås på."
          />
        </div>
      )}
      {status.source === "retired" && (
        <div className="mt-[14px]">
          <VyBanner
            ton="fel"
            text={`Den sparade modellen ${status.retired_model} finns inte längre i prislistan. Agenten kör på serverns reservmodell tills du sparar ett nytt val.`}
          />
        </div>
      )}
      {status.source === "default" && (
        <div className="mt-[14px]">
          <VyBanner ton="varning" text="Ingen modell är vald än. Servern använder sin reservmodell tills du sparar ett val." />
        </div>
      )}

      <Rubrik>Leverantör och modell</Rubrik>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Falt etikett="Leverantör">
          <select
            className={FALT}
            value={leverantor}
            onChange={(e) => {
              const ny = e.target.value;
              setLeverantor(ny);
              // Behåll modellen om den finns hos leverantören, annars den första.
              const finns = modellerFor(status.options, ny);
              if (!finns.some((o) => o.model === modell)) setModell(finns[0]?.model ?? modell);
            }}
          >
            {lista.map((l) => (
              <option key={l.key} value={l.key}>
                {l.etikett}
              </option>
            ))}
          </select>
        </Falt>
        <Falt etikett="Modell" hjalp={valt ? prisText(valt) : undefined}>
          <select className={FALT} value={modell} onChange={(e) => setModell(e.target.value)}>
            {modeller.map((o) => (
              <option key={o.model} value={o.model}>
                {o.name}
              </option>
            ))}
          </select>
        </Falt>
      </div>
      {valt && <div className="bok-mono pt-2 text-[12px] text-bok-meta">protokoll: {valt.protocol}</div>}

      {varning && (
        <div className="mt-[14px]">
          <VyBanner ton="varning" text={varning} />
        </div>
      )}
      {fel && (
        <div className="mt-[14px]">
          <VyBanner ton="fel" text={fel} />
        </div>
      )}
      <div className="flex items-center gap-3 pt-4">
        <Knapp disabled={!andrat || spara.isPending}>{spara.isPending ? "Sparar…" : "Spara"}</Knapp>
        {modell !== status.model && (
          <Knapp
            type="button"
            sekundar
            onClick={() => {
              setModell(status.model);
              setLeverantor(start?.provider ?? leverantor);
            }}
          >
            Ångra
          </Knapp>
        )}
        {sparat && !andrat && <span className="bok-mono text-[12px] text-bok-klart-meta">sparat</span>}
        {status.set_by && !andrat && (
          <span className="bok-mono text-[12px] text-bok-meta">vald av {status.set_by}</span>
        )}
      </div>
    </form>
  );
}

/**
 * Listan över valbara modeller: hämtas från leverantörernas katalog när en
 * människa ber om det. Nya modeller blir valbara och de som leverantören
 * tagit bort försvinner (en vald modell som försvinner visas som pensionerad).
 */
function Lista({ status }: { status: Modellstatus }) {
  const queryClient = useQueryClient();
  const [resultat, setResultat] = useState<string | null>(null);
  const [fel, setFel] = useState<string | null>(null);
  const uppdatera = useMutation({
    mutationFn: modellApi.uppdateraLista,
    onMutate: () => {
      setFel(null);
      setResultat(null);
    },
    onSuccess: ({ changes, ...svar }) => {
      queryClient.setQueryData(MODELL_NYCKEL, svar);
      setResultat(andringText(changes));
    },
    onError: (e) => setFel(felText(e, "Modellistan kunde inte uppdateras.")),
  });

  return (
    <section aria-label="Modellista">
      <Rubrik>Modellista</Rubrik>
      <div className="text-[13px] leading-[1.55] text-bok-text-2 [text-wrap:pretty]">
        {listaText(status.catalog)} {status.options.length} modeller kan väljas. Modeller som Bok inte kan köra, som
        är gratis eller som leverantören fasat ut tas inte med.
      </div>
      {resultat && (
        <div className="mt-3">
          <VyBanner ton="klart" text={resultat} />
        </div>
      )}
      {fel && (
        <div className="mt-3">
          <VyBanner ton="fel" text={fel} />
        </div>
      )}
      <div className="pt-3">
        <Knapp type="button" sekundar disabled={uppdatera.isPending} onClick={() => uppdatera.mutate()}>
          {uppdatera.isPending ? "Hämtar…" : "Uppdatera modellistan"}
        </Knapp>
      </div>
    </section>
  );
}
