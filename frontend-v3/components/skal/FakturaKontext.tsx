"use client";

import type { IfylltForm } from "@/lib/skal/fakturaformular";
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

/**
 * Vilket fakturaformulär som står öppet i Fakturor: ett nytt (med `notering`
 * när agenten inte kunde fylla i det), den nyss utfärdade fakturan, ett utkast som
 * ändras, en kopia av en utfärdad faktura (`ny likadan`, `draftId` är utkastet
 * den utfärdades ur) eller ett som agenten fyllt i ur fältet överst. Raderna
 * (`ändra` och `ny likadan`, i `VyRad`) och åtgärderna överst i vyn
 * (`FakturaAtgarder`) delar det, därför en kontext.
 */
export type OppetFormular = 
  | { typ: "ny"; notering?: string }
  | { typ: "utfardad"; invoiceId: string; nummer: string }
  | { typ: "andra" | "kopia"; draftId: string } | { typ: "ifylld"; ifylld: IfylltForm };

interface FakturaKontextVarde {
  oppet: OppetFormular | null;
  oppnaNy: (notering?: string) => void;
  visaUtfardad: (invoiceId: string, nummer: string) => void;
  andra: (draftId: string) => void;
  kopiera: (draftId: string) => void;
  oppnaIfylld: (ifylld: IfylltForm) => void;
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
      oppnaNy: (notering?: string) => visa({ typ: "ny", notering }),
      visaUtfardad: (invoiceId: string, nummer: string) => visa({ typ: "utfardad", invoiceId, nummer }),
      andra: (draftId: string) => visa({ typ: "andra", draftId }),
      kopiera: (draftId: string) => visa({ typ: "kopia", draftId }),
      oppnaIfylld: (ifylld: IfylltForm) => visa({ typ: "ifylld", ifylld }),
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
