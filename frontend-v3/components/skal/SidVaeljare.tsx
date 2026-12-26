"use client";

import { useEffect, useRef, useState } from "react";
import { TemaVaxel, type Tema } from "@/components/skal/TemaVaxel";
import { SIDOR, type Sidnyckel, type ViewKey, type Vynyckel } from "@/lib/skal/vyer";

/**
 * `SidVaeljare` (komponenter.md): sidtiteln ÄR knappen.
 *
 * `SidTabbar` byggs inte. Omgång 10 har väljaren på båda breddarna, och
 * kapabilitetskartan (ANALYS.md §8) räknar upp `SidVaeljare` men inte
 * tabbarna. Beslutet togs en gång.
 *
 * Knappen bär bara sidtiteln, så att headerraden hålls låg, och en
 * väntar-prick när något väntar på den aktiva sidan. Sidornas metarader
 * (väntar-färgen) visas i den utfällda listan.
 *
 * Under varje sida står dess vyer med namn, så att man når Kontoplan eller
 * Löner med ett tryck. Prickarna i headern har inga synliga namn.
 */

export interface SidMeta {
  waiting: boolean;
  meta: string;
}

export function SidVaeljare({
  aktiv,
  aktivVy,
  metaPerSida,
  antalPerVy = {},
  onValj,
  onValjVy,
  variant,
  tema,
}: {
  aktiv: Sidnyckel;
  aktivVy: Vynyckel;
  /** Serverns `waiting`/`meta` per sida. Klienten räknar ingenting. */
  metaPerSida: Partial<Record<Sidnyckel, SidMeta>>;
  /** Serverns antal som väntar per vy, i året som visas. */
  antalPerVy?: Partial<Record<ViewKey, number>>;
  onValj: (sida: Sidnyckel) => void;
  onValjVy: (key: Vynyckel) => void;
  variant: "desktop" | "mobil";
  tema?: Tema;
}) {
  const [oppen, setOppen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!oppen) return;
    const vidTangent = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOppen(false);
    };
    document.addEventListener("keydown", vidTangent);
    return () => document.removeEventListener("keydown", vidTangent);
  }, [oppen]);

  const aktivSida = SIDOR.find((s) => s.key === aktiv)!;
  const vantar = metaPerSida[aktiv]?.waiting ?? false;

  const valj = (sida: Sidnyckel) => {
    setOppen(false);
    onValj(sida);
  };
  const valjVy = (key: Vynyckel) => {
    setOppen(false);
    onValjVy(key);
  };

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-haspopup="menu"
        aria-expanded={oppen}
        aria-label="Välj sida"
        onClick={() => setOppen((v) => !v)}
        className={
          variant === "desktop"
            ? "flex min-h-[44px] items-center gap-4 rounded-[10px] border border-bok-kant bg-bok-yta px-[14px] py-[4px] text-left hover:bg-bok-yta-svag"
            : "flex min-h-[44px] min-w-0 flex-1 items-center gap-2 rounded-[10px] px-2 text-left"
        }
      >
        <span className="flex min-w-0 items-center gap-[6px]">
          <span className="truncate text-[15px] font-medium text-bok-text">{aktivSida.titel}</span>
          {vantar && (
            <span
              data-testid="sidvaljare-vantar"
              aria-hidden="true"
              className="h-[7px] w-[7px] shrink-0 rounded-full bg-bok-vantar-prick"
            />
          )}
        </span>
        <span aria-hidden="true" className="shrink-0 text-[10px] text-bok-text-svag">
          {oppen ? "▲" : "▼"}
        </span>
      </button>

      {oppen && (
        <>
          {/* Klick utanför stänger. På mobilen är det dessutom ett överlägg. */}
          <div
            data-testid="sidvaljare-utanfor"
            onClick={() => setOppen(false)}
            className="fixed inset-0 z-[1]"
            style={variant === "mobil" ? { background: "rgba(10,15,26,0.28)" } : undefined}
          />
          <div
            role="menu"
            aria-label="Sidor"
            className={
              variant === "desktop"
                ? "absolute left-0 top-[calc(100%+6px)] z-[2] flex max-h-[calc(100dvh-72px)] w-[430px] overflow-y-auto flex-col gap-[2px] rounded-[12px] border border-bok-kant bg-bok-yta p-[6px] shadow-bok-meny"
                : "fixed left-2 right-2 top-[calc(56px+env(safe-area-inset-top))] z-[2] flex max-h-[calc(100dvh-64px-env(safe-area-inset-top)-env(safe-area-inset-bottom))] flex-col overflow-y-auto gap-[2px] rounded-b-[14px] border border-bok-kant bg-bok-yta p-[6px] shadow-bok-meny"
            }
          >
            {SIDOR.map((sida) => {
              const m = metaPerSida[sida.key];
              const arAktiv = sida.key === aktiv;
              return (
                <div key={sida.key} role="group" aria-label={sida.titel} className="flex shrink-0 flex-col">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => valj(sida.key)}
                    className="flex min-h-[44px] items-center justify-between gap-3 rounded-lg px-3 py-[6px] text-left hover:bg-bok-linje-svagast"
                  >
                    <span className="flex min-w-0 flex-col gap-[2px]">
                      <span className="truncate text-[15px] text-bok-text">{sida.titel}</span>
                      {m?.meta && (
                        <span
                          className={`bok-mono truncate text-[11px] ${
                            m.waiting ? "text-bok-vantar-meta" : "text-bok-meta"
                          }`}
                        >
                          {m.meta}
                        </span>
                      )}
                    </span>
                    <span className="bok-mono shrink-0 text-[12px] text-bok-text">
                      {arAktiv ? "✓" : ""}
                    </span>
                  </button>
                  <div className="flex flex-wrap gap-x-[6px] px-2 pb-[4px]">
                    {sida.vyer.map((vy) => {
                      const vald = vy.key === aktivVy;
                      // Antalet är trådens, som i `SidNav`: bara vyn som äger tråden bär det.
                      const antal = vy.key === vy.trad ? (antalPerVy[vy.trad] ?? 0) : 0;
                      return (
                        // Träffytan är 44 hög; brickan inuti är 34.
                        <button
                          key={vy.key}
                          type="button"
                          role="menuitem"
                          aria-current={vald ? "page" : undefined}
                          aria-label={antal > 0 ? `${vy.titel}, ${antal} väntar på dig` : undefined}
                          onClick={() => valjVy(vy.key)}
                          className="flex min-h-[44px] items-center"
                        >
                          <span
                            className={`flex h-[34px] items-center gap-[6px] rounded-full border px-3 text-[13px] ${
                              vald
                                ? "border-bok-text bg-bok-linje-svagast font-medium text-bok-text"
                                : "border-bok-linje text-bok-text-2"
                            }`}
                          >
                            {vy.titel}
                            {antal > 0 && (
                              <span aria-hidden="true" className="bok-mono text-[11px] text-bok-vantar-meta">
                                {antal}
                              </span>
                            )}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              );
            })}
            {tema && (
              <div className="mt-[4px] border-t border-bok-linje-svag pt-[4px]">
                <TemaVaxel tema={tema} className="min-h-[44px] w-full" />
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
