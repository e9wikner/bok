"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { FALT, Falt, Knapp, Rubrik } from "@/components/skal/Formular";
import { VyBanner } from "@/components/skal/VyBanner";
import { VyHeaderStatus } from "@/components/skal/VyHeaderStatus";
import { VyRadSkelett } from "@/components/skal/VyRad";
import { felText } from "@/lib/skal/anstallda";
import { lageFarg } from "@/lib/skal/lage";
import {
  type Passkey,
  PASSKEYS_NYCKEL,
  arAvbrutet,
  forslagNamn,
  kortDatum,
  passkeyApi,
  passkeyStatus,
  passkeyStod,
} from "@/lib/passkey";

/**
 * Inloggning (`installningar.inloggning`): passkeys, så att Face ID eller
 * Touch ID loggar in i stället för lösenordet (issue #86). Bara en inloggad
 * människa registrerar eller tar bort en; lösenordet finns kvar som reserv.
 * Ingen egen tråd — den chattar i Verifikationers.
 */
export function InloggningVy({ titel, variant }: { titel: string; variant: "desktop" | "mobil" }) {
  const { data, isError } = useQuery({
    queryKey: PASSKEYS_NYCKEL,
    queryFn: passkeyApi.lista,
    staleTime: 60 * 1000,
  });
  const status = passkeyStatus(data, isError);
  const pad = variant === "desktop" ? "px-6" : "px-[18px]";
  const stod = passkeyStod();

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
            <VyBanner ton="fel" text="Passkeys kunde inte läsas. Ladda om sidan." />
          </div>
        ) : !data ? (
          <div className="pt-5">
            <VyRadSkelett />
          </div>
        ) : !data.enabled ? (
          <div className="mt-[14px]">
            <VyBanner
              ton="neutral"
              text="Passkeys är avstängda på servern. De kräver HTTPS: sätt WEBAUTHN_RP_ID och WEBAUTHN_ORIGIN."
            />
          </div>
        ) : (
          <>
            <Rubrik>Passkeys</Rubrik>
            {data.passkeys.length === 0 ? (
              <div className="bok-mono text-[12px] text-bok-meta">Ingen passkey registrerad.</div>
            ) : (
              data.passkeys.map((p) => <Rad key={p.id} p={p} />)
            )}
            {stod ? (
              <NyPasskey />
            ) : (
              <div className="mt-[14px]">
                <VyBanner ton="neutral" text="Den här webbläsaren kan inte skapa en passkey här (kräver HTTPS)." />
              </div>
            )}
          </>
        )}

        <div className="pt-5 text-[13px] leading-[1.55] text-bok-text-svag [text-wrap:pretty]">
          En passkey loggar in med Face ID, Touch ID eller enhetens lås och ger samma inloggning som lösenordet. Bara
          den publika nyckeln sparas. Lösenordet fungerar som förut.
        </div>
      </div>
    </div>
  );
}

function Rad({ p }: { p: Passkey }) {
  const queryClient = useQueryClient();
  const [fel, setFel] = useState<string | null>(null);
  const taBort = useMutation({
    mutationFn: () => passkeyApi.taBort(p.id),
    onMutate: () => setFel(null),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: PASSKEYS_NYCKEL }),
    onError: (e) => setFel(felText(e, "Passkeyn kunde inte tas bort.")),
  });
  return (
    <div data-testid="passkey" className="flex items-center gap-3 border-b border-bok-linje-svagast py-[7px]">
      <div className="min-w-0 flex-1">
        <div className="text-[14px] leading-[1.35] text-bok-text">{p.name}</div>
        <div className="bok-mono pt-[2px] text-[11px] leading-[1.45] text-bok-meta">
          skapad {kortDatum(p.created_at)} · senast använd {kortDatum(p.last_used_at)}
        </div>
        {fel && <div className="pt-1 text-[12px] text-bok-fel-text">{fel}</div>}
      </div>
      <Knapp
        type="button"
        sekundar
        disabled={taBort.isPending}
        onClick={() => {
          if (window.confirm(`Ta bort passkeyn ”${p.name}”? Den kan inte logga in längre.`)) taBort.mutate();
        }}
      >
        {taBort.isPending ? "Tar bort…" : "Ta bort"}
      </Knapp>
    </div>
  );
}

function NyPasskey() {
  const queryClient = useQueryClient();
  const [namn, setNamn] = useState(forslagNamn);
  const [fel, setFel] = useState<string | null>(null);
  const [klar, setKlar] = useState(false);
  const skapa = useMutation({
    mutationFn: () => passkeyApi.registrera(namn),
    onMutate: () => {
      setFel(null);
      setKlar(false);
    },
    onSuccess: () => {
      setKlar(true);
      void queryClient.invalidateQueries({ queryKey: PASSKEYS_NYCKEL });
    },
    onError: (e) => {
      if (!arAvbrutet(e)) setFel(felText(e, e instanceof Error ? e.message : "Passkeyn kunde inte skapas."));
    },
  });

  return (
    <form
      className="flex flex-col"
      onSubmit={(e) => {
        e.preventDefault();
        skapa.mutate();
      }}
    >
      <Rubrik>Lägg till</Rubrik>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Falt etikett="Namn" hjalp="Så att du känner igen den, t.ex. vilken enhet.">
          <input value={namn} onChange={(e) => setNamn(e.target.value)} className={FALT} maxLength={80} />
        </Falt>
      </div>
      {fel && (
        <div className="mt-[14px]">
          <VyBanner ton="fel" text={fel} />
        </div>
      )}
      <div className="flex items-center gap-3 pt-4">
        <Knapp disabled={skapa.isPending}>{skapa.isPending ? "Väntar på enheten…" : "Lägg till passkey"}</Knapp>
        {klar && <span className="bok-mono text-[12px] text-bok-klart-meta">tillagd</span>}
      </div>
    </form>
  );
}
