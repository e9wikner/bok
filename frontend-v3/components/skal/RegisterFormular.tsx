"use client";

import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { FALT, Falt, Knapp } from "@/components/skal/Formular";
import { VyBanner } from "@/components/skal/VyBanner";
import { serverFel } from "@/lib/skal/fakturaformular";
import { type Artikel, type Kund, MOMSKODER, kronorTillOre, kunderApi } from "@/lib/skal/kunder";

/** Kund- och artikelformulären i Fakturor: nya, och befintliga som ändras. */

/** En ram runt ett utfällt formulär, så att det skiljer sig från listan. */
export function Ruta({ rubrik, children }: { rubrik: string; children: React.ReactNode }) {
  return (
    <section
      aria-label={rubrik}
      className="flex flex-col gap-3 rounded-[12px] border border-bok-kant bg-bok-yta px-[18px] pb-[16px] pt-[12px]"
    >
      <div className="text-[15px] font-medium text-bok-text">{rubrik}</div>
      {children}
    </section>
  );
}

/** Ny kund, eller en befintlig som ändras (`kund`). */
export function KundFormular({
  kund,
  onSparad,
  onAvbryt,
}: {
  kund?: Kund;
  onSparad: (k: Kund) => void;
  onAvbryt: () => void;
}) {
  const [namn, setNamn] = useState(kund?.name ?? "");
  const [orgnr, setOrgnr] = useState(kund?.org_number ?? "");
  const [epost, setEpost] = useState(kund?.email ?? "");
  const [adress, setAdress] = useState(kund?.address ?? "");
  const [dagar, setDagar] = useState(String(kund?.payment_terms_days ?? 30));
  const [fel, setFel] = useState<string | null>(null);
  const spara = useMutation({
    mutationFn: (k: Omit<Kund, "id">) => (kund ? kunderApi.andraKund(kund.id, k) : kunderApi.skapaKund(k)),
    onMutate: () => setFel(null),
    onSuccess: onSparad,
    onError: (e) => setFel(serverFel(e, "Kunden kunde inte sparas.")),
  });
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        e.stopPropagation();
        const villkor = Number(dagar);
        if (!namn.trim()) return setFel("Kunden behöver ett namn.");
        if (!Number.isInteger(villkor) || villkor < 0) return setFel("Betalningsvillkoret är ett antal dagar.");
        spara.mutate({
          name: namn.trim(),
          org_number: orgnr.trim() || null,
          email: epost.trim() || null,
          address: adress.trim() || null,
          payment_terms_days: villkor,
        });
      }}
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Falt etikett="Namn">
          <input value={namn} onChange={(e) => setNamn(e.target.value)} className={FALT} />
        </Falt>
        <Falt etikett="Organisationsnummer">
          <input value={orgnr} onChange={(e) => setOrgnr(e.target.value)} className={FALT} />
        </Falt>
        <Falt etikett="E-post för fakturor">
          <input type="email" value={epost} onChange={(e) => setEpost(e.target.value)} className={FALT} />
        </Falt>
        <Falt etikett="Betalningsvillkor (dagar)">
          <input inputMode="numeric" value={dagar} onChange={(e) => setDagar(e.target.value)} className={FALT} />
        </Falt>
      </div>
      <Falt etikett="Adress" hjalp="Som på fakturan, en rad per rad.">
        <textarea value={adress} onChange={(e) => setAdress(e.target.value)} rows={3} className={FALT} />
      </Falt>
      {fel && <VyBanner ton="fel" text={fel} />}
      <div className="flex gap-3">
        <Knapp disabled={spara.isPending}>{spara.isPending ? "Sparar…" : "Spara kund"}</Knapp>
        <Knapp type="button" sekundar onClick={onAvbryt}>
          Avbryt
        </Knapp>
      </div>
    </form>
  );
}

/** Ny artikel, eller en befintlig som ändras (`artikel`). `forslag` fyller i en ny ur en fakturarad. */
export function ArtikelFormular({
  artikel,
  forslag,
  onSparad,
  onAvbryt,
}: {
  artikel?: Artikel;
  forslag?: { namn: string; enhet: string; pris: string; moms: string; konto: string };
  onSparad: (a: Artikel) => void;
  onAvbryt: () => void;
}) {
  const [nummer, setNummer] = useState(artikel?.article_number ?? "");
  const [namn, setNamn] = useState(artikel?.name ?? forslag?.namn ?? "");
  const [enhet, setEnhet] = useState(artikel?.unit ?? forslag?.enhet ?? "h");
  const [pris, setPris] = useState(artikel ? String(artikel.unit_price / 100).replace(".", ",") : forslag?.pris ?? "");
  const [moms, setMoms] = useState(artikel?.vat_code ?? forslag?.moms ?? "MP1");
  const [konto, setKonto] = useState(artikel?.revenue_account ?? forslag?.konto ?? "3011");
  const [fel, setFel] = useState<string | null>(null);
  const spara = useMutation({
    mutationFn: (a: Omit<Artikel, "id">) => (artikel ? kunderApi.andraArtikel(artikel.id, a) : kunderApi.skapaArtikel(a)),
    onMutate: () => setFel(null),
    onSuccess: onSparad,
    onError: (e) => setFel(serverFel(e, "Artikeln kunde inte sparas.")),
  });
  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        e.stopPropagation();
        const ore = kronorTillOre(pris);
        if (!nummer.trim() || !namn.trim()) return setFel("Artikeln behöver ett nummer och ett namn.");
        if (ore === null) return setFel("Priset är ett belopp i kronor, t.ex. 950 eller 950,50.");
        if (!/^\d{4}$/.test(konto.trim())) return setFel("Intäktskontot är ett kontonummer med fyra siffror.");
        spara.mutate({
          article_number: nummer.trim(),
          name: namn.trim(),
          unit: enhet.trim() || "st",
          unit_price: ore,
          vat_code: moms,
          revenue_account: konto.trim(),
        });
      }}
    >
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Falt etikett="Artikelnummer">
          <input value={nummer} onChange={(e) => setNummer(e.target.value)} className={FALT} />
        </Falt>
        <Falt etikett="Namn">
          <input value={namn} onChange={(e) => setNamn(e.target.value)} className={FALT} />
        </Falt>
        <Falt etikett="Pris exkl. moms (kr)">
          <input inputMode="decimal" value={pris} onChange={(e) => setPris(e.target.value)} className={FALT} />
        </Falt>
        <Falt etikett="Enhet">
          <input value={enhet} onChange={(e) => setEnhet(e.target.value)} className={FALT} />
        </Falt>
        <Falt etikett="Moms">
          <select value={moms} onChange={(e) => setMoms(e.target.value)} className={FALT}>
            {MOMSKODER.map((m) => (
              <option key={m.kod} value={m.kod}>
                {m.text}
              </option>
            ))}
          </select>
        </Falt>
        <Falt etikett="Intäktskonto">
          <input inputMode="numeric" value={konto} onChange={(e) => setKonto(e.target.value)} className={FALT} />
        </Falt>
      </div>
      {fel && <VyBanner ton="fel" text={fel} />}
      <div className="flex gap-3">
        <Knapp disabled={spara.isPending}>{spara.isPending ? "Sparar…" : "Spara artikel"}</Knapp>
        <Knapp type="button" sekundar onClick={onAvbryt}>
          Avbryt
        </Knapp>
      </div>
    </form>
  );
}
