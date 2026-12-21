"use client";

import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

/**
 * Vilket fakturaformulär som står öppet i Fakturor: ett nytt, eller ett
 * utkast som ändras. Raden i Att utfärda (`ändra`, i `VyRad`) och
 * åtgärdsraden överst i vyn (`FakturaAtgarder`) delar det, därför en kontext.
 */
export type OppetFormular = { typ: "ny" } | { typ: "andra"; draftId: string };

interface FakturaKontextVarde {
  oppet: OppetFormular | null;
  oppnaNy: () => void;
  andra: (draftId: string) => void;
  stang: () => void;
}

const Kontext = createContext<FakturaKontextVarde | null>(null);

export const FAKTURA_FORMULAR_ID = "faktura-formular";

export function FakturaKontext({ children }: { children: ReactNode }) {
  const [oppet, setOppet] = useState<OppetFormular | null>(null);
  const visa = useCallback((f: OppetFormular) => {
    setOppet(f);
    // Formuläret står överst i vyn; raden kan stå långt ner.
    if (typeof window !== "undefined") {
      window.requestAnimationFrame(() =>
        document.getElementById(FAKTURA_FORMULAR_ID)?.scrollIntoView?.({ block: "start", behavior: "smooth" })
      );
    }
  }, []);
  const varde = useMemo(
    () => ({
      oppet,
      oppnaNy: () => visa({ typ: "ny" }),
      andra: (draftId: string) => visa({ typ: "andra", draftId }),
      stang: () => setOppet(null),
    }),
    [oppet, visa]
  );
  return <Kontext.Provider value={varde}>{children}</Kontext.Provider>;
}

/** `null` utanför Fakturor: raden visar då inte `ändra`. */
export function useFakturaFormular(): FakturaKontextVarde | null {
  return useContext(Kontext);
}
