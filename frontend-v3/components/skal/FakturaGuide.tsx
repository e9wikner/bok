"use client";

import { useSyncExternalStore, type ReactNode } from "react";

/**
 * `Så fakturerar du`: stegen från tom faktura till betald, överst i Fakturor.
 * Öppen tills användaren döljer den; rubriken står kvar och öppnar den igen.
 * Orden i fetstil är knapparnas, länkarnas och rubrikernas egna i vyn — byter
 * en av dem namn ska den ändras här också.
 */

const NYCKEL = "fakturaguideDold";
const lyssnare = new Set<() => void>();
// Gäller när lagringen är blockerad: valet håller då sidvisningen ut.
let doldUtanLagring = false;

function arDold(): boolean {
  try {
    return localStorage.getItem(NYCKEL) === "true";
  } catch {
    return doldUtanLagring;
  }
}

function sattDold(dold: boolean) {
  doldUtanLagring = dold;
  try {
    localStorage.setItem(NYCKEL, String(dold));
  } catch {
    // Se `doldUtanLagring`.
  }
  lyssnare.forEach((l) => l());
}

function prenumerera(l: () => void) {
  lyssnare.add(l);
  return () => {
    lyssnare.delete(l);
  };
}

export function FakturaGuide() {
  const dold = useSyncExternalStore(prenumerera, arDold, () => false);
  return (
    <section
      aria-label="Så fakturerar du"
      className={dold ? "" : "rounded-[10px] border border-bok-linje bg-bok-yta-svag px-[14px] py-3"}
    >
      <button
        type="button"
        aria-expanded={!dold}
        onClick={() => sattDold(!dold)}
        className="flex w-full items-baseline justify-between gap-3 text-left"
      >
        <span className={dold ? "text-[13px] text-bok-lank" : "text-[14px] font-medium text-bok-text"}>
          Så fakturerar du
        </span>
        <span className="bok-mono shrink-0 text-[12px] text-bok-lank">{dold ? "visa" : "dölj"}</span>
      </button>
      {!dold && (
        <ol className="m-0 flex list-none flex-col gap-3 p-0 pt-3">
          <Steg nummer={1} rubrik="Fyll i fakturan, på ett av tre sätt">
            <ul className="m-0 flex list-disc flex-col gap-1 pl-4">
              <li>
                Skriv kund, antal och period i fältet ovanför och tryck <B>Fyll i</B>. Agenten hämtar priset och
                villkoren ur dina artiklar och kunder.
              </li>
              <li>
                Tryck <B>ny likadan</B> på en tidigare faktura i listan nedanför, om den ska upprepas. Förra
                årets fakturor ser du när du byter räkenskapsår överst på sidan.
              </li>
              <li>
                Tryck <B>Ny faktura</B> för ett tomt formulär.
              </li>
            </ul>
          </Steg>
          <Steg nummer={2} rubrik="Kontrollera och utfärda">
            <B>Utfärda</B> bokför fakturan och skapar PDF:en. Sedan går den inte att ändra. Vill du vänta, tryck{" "}
            <B>Spara utkast</B> i formuläret, så ligger den under <B>Att utfärda</B>. Där står också agentens förslag: tryck <B>utfärda</B> eller{" "}
            <B>ändra</B> på raden.
          </Steg>
          <Steg nummer={3} rubrik="Skicka den själv">
            Bok skickar ingen e-post. Under <B>Att skicka</B> laddar <B>skriv e-post</B> ner PDF:en och öppnar ett mejl
            till kunden. Bifoga PDF:en, skicka, och tryck sedan <B>markera skickad</B>.
          </Steg>
          <Steg nummer={4} rubrik="När kunden har betalat">
            Tryck <B>registrera betalning</B> på fakturan under <B>Obetalda</B>. Det bokför inbetalningen.
          </Steg>
        </ol>
      )}
    </section>
  );
}

function Steg({ nummer, rubrik, children }: { nummer: number; rubrik: string; children: ReactNode }) {
  return (
    <li className="flex gap-3 text-[13px] leading-[1.55] text-bok-text-2">
      <span aria-hidden className="bok-mono shrink-0 text-bok-meta">
        {nummer}
      </span>
      <div className="min-w-0">
        <div className="font-medium text-bok-text">{rubrik}</div>
        {children}
      </div>
    </li>
  );
}

function B({ children }: { children: ReactNode }) {
  return <strong className="font-medium text-bok-text">{children}</strong>;
}
