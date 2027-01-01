"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { FALT, Falt, Knapp } from "@/components/skal/Formular";
import { KundFormular, Ruta } from "@/components/skal/RegisterFormular";
import { VyBanner } from "@/components/skal/VyBanner";
import { utfardaFelText } from "@/hooks/useUtfardaFaktura";
import {
  BESLUT_NYCKEL,
  DRAFTS_NYCKEL,
  FAKTUROR_NYCKEL,
  OVERVIEW_NYCKEL,
  VOUCHERS_NYCKEL,
  utfardaFaktura,
} from "@/lib/chattyta/api";
import { startaUtfardande, taBortUtfardande, utfardandeKlart } from "@/lib/chattyta/utfardanden";
import {
  type FakturaForm,
  type FormRad,
  fakturaApi,
  forfallodag,
  formFranUtkast,
  kundVillkor,
  nyttForm,
  radBelopp,
  radFranArtikel,
  serverFel,
  summor,
  tillRequest,
  tomRad,
  validera,
  villkorDagar,
} from "@/lib/skal/fakturaformular";
import { formatBelopp } from "@/lib/skal/format";
import { KUNDER_NYCKEL, MOMSKODER, type Kund, useArtiklar, useKunder } from "@/lib/skal/kunder";

const NY_KUND = "__ny__";
const FRI_RAD = "";

/**
 * Ny faktura, eller ett utkast som ändras (`draftId`): agentens förslag
 * eller ett eget. Så litet som möjligt: kund, rader ur artiklarna,
 * fakturadatum, nummer och betalningsvillkor. Varje rad har en kommentar, som
 * hamnar i fakturans kolumn KOMMENTAR: datumen raden gäller, eller fri text.
 * Utan datum där är fakturadatumet radens leveransdatum.
 * Villkoret förifylls med kundens och kan ändras per faktura. Servern fyller
 * adress och e-post ur kunden.
 *
 * `Spara utkast` lägger fakturan under Att utfärda. `Utfärda` sparar och
 * utfärdar i samma tryck: fakturan bokförs och PDF:en skapas, och den står
 * sedan under Att skicka.
 */
export function FakturaFormular({ draftId, onKlar }: { draftId?: string; onKlar: () => void }) {
  const queryClient = useQueryClient();
  const kunder = useKunder();
  const artiklar = useArtiklar();
  const nummer = useQuery({
    queryKey: [...FAKTUROR_NYCKEL, "nasta-nummer"],
    queryFn: fakturaApi.nastaNummer,
    enabled: !draftId,
    staleTime: 0,
  });
  const utkast = useQuery({
    queryKey: [...FAKTUROR_NYCKEL, "utkast", draftId],
    queryFn: () => fakturaApi.utkast(draftId!),
    enabled: !!draftId,
    staleTime: 0,
  });

  const [form, setForm] = useState<FakturaForm | null>(() => (draftId ? null : nyttForm()));
  // Det utkast som sparats senast; ett ersatt förslag får ett nytt id.
  const [aktuelltId, setAktuelltId] = useState<string | undefined>(draftId);
  const [nyKund, setNyKund] = useState(false);
  const [flerFalt, setFlerFalt] = useState(false);
  const [lage, setLage] = useState<"redo" | "sparar" | "utfardar">("redo");
  const [fel, setFel] = useState<string | null>(null);
  const [klart, setKlart] = useState<string | null>(null);

  useEffect(() => {
    if (draftId && utkast.data && form === null) setForm(formFranUtkast(utkast.data));
  }, [draftId, utkast.data, form]);
  useEffect(() => {
    if (!draftId && nummer.data) setForm((f) => (f && !f.nummer ? { ...f, nummer: nummer.data } : f));
  }, [draftId, nummer.data]);

  const kundLista = useMemo(() => kunder.data ?? [], [kunder.data]);
  const artikelLista = artiklar.data ?? [];

  if (utkast.isError) {
    return (
      <Ruta rubrik="Ändra faktura">
        <VyBanner ton="fel" text="Utkastet kunde inte läsas. Det kan ha utfärdats eller ersatts." />
        <div>
          <Knapp type="button" sekundar onClick={onKlar}>
            Stäng
          </Knapp>
        </div>
      </Ruta>
    );
  }
  if (!form) {
    return (
      <Ruta rubrik="Ändra faktura">
        <div className="bok-mono text-[12px] text-bok-meta">Läser utkastet…</div>
      </Ruta>
    );
  }

  const satt = (andring: Partial<FakturaForm>) => {
    setFel(null);
    setForm((f) => (f ? { ...f, ...andring } : f));
  };
  const sattRad = (nyckel: string, andring: Partial<FormRad>) =>
    satt({ rader: form.rader.map((r) => (r.nyckel === nyckel ? { ...r, ...andring } : r)) });
  const valjArtikel = (rad: FormRad, artikelId: string) => {
    const a = artikelLista.find((x) => x.id === artikelId);
    const ny = a ? radFranArtikel(a, rad.antal) : { ...tomRad(), antal: rad.antal };
    satt({ rader: form.rader.map((r) => (r.nyckel === rad.nyckel ? { ...ny, nyckel: rad.nyckel, kommentar: r.kommentar } : r)) });
  };

  const kund: Kund | undefined = kundLista.find((k) => k.id === form.kundId);
  const villkor = villkorDagar(form.villkor) ?? 0;
  /** Byter kund, och villkoret till kundens. */
  const valjKund = (kundId: string, lista: Kund[] = kundLista) =>
    satt({ kundId, villkor: String(kundVillkor(lista, kundId)) });
  const s = summor(form.rader);
  const upptagen = lage !== "redo";

  const invalidera = (utfardad: boolean) => {
    void queryClient.invalidateQueries({ queryKey: FAKTUROR_NYCKEL });
    void queryClient.invalidateQueries({ queryKey: DRAFTS_NYCKEL });
    if (utfardad) {
      void queryClient.invalidateQueries({ queryKey: OVERVIEW_NYCKEL });
      void queryClient.invalidateQueries({ queryKey: BESLUT_NYCKEL });
      void queryClient.invalidateQueries({ queryKey: VOUCHERS_NYCKEL });
    }
  };

  /** Sparar utkastet och ger dess id, eller null vid fel (som då står i rutan). */
  const sparaUtkast = async (): Promise<string | null> => {
    const problem = validera(form);
    if (problem) {
      setFel(problem);
      return null;
    }
    try {
      const req = tillRequest(form);
      const svar = aktuelltId ? await fakturaApi.ersatt(aktuelltId, req) : await fakturaApi.skapa(req);
      setAktuelltId(svar.id);
      return svar.id;
    } catch (e) {
      setFel(serverFel(e, "Utkastet kunde inte sparas."));
      return null;
    }
  };

  const spara = async () => {
    setLage("sparar");
    setKlart(null);
    const id = await sparaUtkast();
    setLage("redo");
    if (!id) return;
    invalidera(false);
    onKlar();
  };

  const utfarda = async () => {
    setLage("sparar");
    setKlart(null);
    const id = await sparaUtkast();
    if (!id) {
      setLage("redo");
      return;
    }
    setLage("utfardar");
    const forslag = { kund: kund?.name ?? "Faktura", nummer: form.nummer.trim(), belopp: s.attBetala, exkl: s.exklMoms, forfaller: forfallodag(form.datum, villkor) };
    startaUtfardande(queryClient, id, forslag);
    const utfall = await utfardaFaktura(id).catch(() => ({ utfall: "natverk" as const, status: null }));
    setLage("redo");
    if (utfall.utfall === "utfardad") {
      utfardandeKlart(queryClient, id, utfall.invoice_id);
      invalidera(true);
      onKlar();
      return;
    }
    taBortUtfardande(queryClient, id);
    invalidera(false);
    if (utfall.utfall === "fel") setFel(`${utfardaFelText(utfall.kod)} Utkastet är sparat under Att utfärda.`);
    else if (utfall.utfall === "ersatt") setFel("Förslaget hann ersättas. Stäng och öppna det nya.");
    else setFel("Svaret kom inte fram. Utkastet är sparat; försök igen — ett utkast kan bara bli en faktura.");
  };

  return (
    <Ruta rubrik={draftId ? "Ändra faktura" : "Ny faktura"}>
      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          void spara();
        }}
      >
        {/* Kunden */}
        <div className="flex flex-col gap-1">
          <Falt etikett="Kund">
            <select
              value={nyKund ? NY_KUND : form.kundId}
              onChange={(e) => {
                if (e.target.value === NY_KUND) return setNyKund(true);
                setNyKund(false);
                valjKund(e.target.value);
              }}
              className={FALT}
            >
              <option value="">Välj kund…</option>
              {kundLista.map((k) => (
                <option key={k.id} value={k.id}>
                  {k.name}
                </option>
              ))}
              <option value={NY_KUND}>+ Ny kund…</option>
            </select>
          </Falt>
          {kund && !nyKund && (
            <div className="bok-mono text-[12px] leading-[1.5] text-bok-meta" data-testid="faktura-kund">
              {[kund.address?.replace(/\n/g, ", "), kund.email ?? "ingen e-post – lägg till den på kunden"]
                .filter(Boolean)
                .join(" · ")}
            </div>
          )}
        </div>
      </form>

      {nyKund && (
        <div className="rounded-[8px] border border-bok-linje-svag px-3 py-3">
          <KundFormular
            onSparad={(k) => {
              void queryClient.invalidateQueries({ queryKey: KUNDER_NYCKEL });
              setNyKund(false);
              valjKund(k.id, [...kundLista, k]);
            }}
            onAvbryt={() => setNyKund(false)}
          />
        </div>
      )}

      <form
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          void spara();
        }}
      >
        {/* Datum, nummer, leverans */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
          <Falt etikett="Fakturadatum" hjalp="Också leveransdatum för rader utan eget datum">
            <input type="date" value={form.datum} onChange={(e) => satt({ datum: e.target.value })} className={FALT} />
          </Falt>
          <Falt etikett="Fakturanummer" hjalp={!draftId ? "Nästa i serien" : undefined}>
            <input value={form.nummer} onChange={(e) => satt({ nummer: e.target.value })} className={FALT} />
          </Falt>
          <Falt
            etikett="Betalningsvillkor (dagar)"
            hjalp={villkorDagar(form.villkor) !== null ? `Förfaller ${forfallodag(form.datum, villkor)}` : undefined}
          >
            <input
              inputMode="numeric"
              value={form.villkor}
              onChange={(e) => satt({ villkor: e.target.value })}
              className={FALT}
            />
          </Falt>
        </div>

        {/* Raderna */}
        <div className="flex flex-col gap-2" data-testid="faktura-rader">
          {form.rader.map((rad, i) => (
            <RadFalt
              key={rad.nyckel}
              rad={rad}
              nummer={i + 1}
              artiklar={artikelLista}
              visaKonto={flerFalt}
              kanTasBort={form.rader.length > 1}
              onArtikel={(id) => valjArtikel(rad, id)}
              onAndra={(a) => sattRad(rad.nyckel, a)}
              onTaBort={() => satt({ rader: form.rader.filter((r) => r.nyckel !== rad.nyckel) })}
            />
          ))}
          <div>
            <button
              type="button"
              onClick={() => satt({ rader: [...form.rader, tomRad()] })}
              className="bok-mono text-[12px] text-bok-lank underline-offset-2 hover:underline"
            >
              + rad
            </button>
          </div>
        </div>

        {/* Summorna */}
        <div className="flex flex-col items-end gap-[2px] text-[14px]" data-testid="faktura-formular-summor">
          <SummaRad text="Exkl. moms" ore={s.exklMoms} />
          <SummaRad text="Moms" ore={s.moms} />
          <SummaRad text="Att betala" ore={s.attBetala} stark />
        </div>

        {flerFalt ? (
          <Falt etikett="Er referens" hjalp="Står på fakturan. Utan den används kundens kontaktperson.">
            <input value={form.referens} onChange={(e) => satt({ referens: e.target.value })} className={FALT} />
          </Falt>
        ) : (
          <div>
            <button
              type="button"
              onClick={() => setFlerFalt(true)}
              className="bok-mono text-[12px] text-bok-lank underline-offset-2 hover:underline"
            >
              Fler fält (referens, intäktskonto)
            </button>
          </div>
        )}

        {fel && <VyBanner ton="fel" text={fel} />}
        {klart && <VyBanner ton="klart" text={klart} />}

        <div className="flex flex-wrap gap-3">
          <Knapp type="button" disabled={upptagen} onClick={() => void utfarda()}>
            {lage === "utfardar" ? "Utfärdar…" : "Utfärda"}
          </Knapp>
          <Knapp sekundar disabled={upptagen}>
            {lage === "sparar" ? "Sparar…" : "Spara utkast"}
          </Knapp>
          <Knapp type="button" sekundar disabled={upptagen} onClick={onKlar}>
            Avbryt
          </Knapp>
        </div>
        <p className="m-0 text-[12px] leading-[1.5] text-bok-meta">
          Utfärda bokför fakturan (1510 mot intäkt och moms) och skapar PDF:en. Den går inte att ändra efteråt; en
          felaktig faktura rättas med en kreditfaktura.
        </p>
      </form>
    </Ruta>
  );
}

function SummaRad({ text, ore, stark }: { text: string; ore: number; stark?: boolean }) {
  return (
    <div className={`flex w-full max-w-[280px] justify-between gap-4 ${stark ? "font-medium text-bok-text" : "text-bok-text-dampad"}`}>
      <span>{text}</span>
      <span className="bok-mono bok-tal">{formatBelopp(ore)}</span>
    </div>
  );
}

function RadFalt({
  rad,
  nummer,
  artiklar,
  visaKonto,
  kanTasBort,
  onArtikel,
  onAndra,
  onTaBort,
}: {
  rad: FormRad;
  nummer: number;
  artiklar: { id: string; name: string; article_number: string }[];
  visaKonto: boolean;
  kanTasBort: boolean;
  onArtikel: (id: string) => void;
  onAndra: (a: Partial<FormRad>) => void;
  onTaBort: () => void;
}) {
  const belopp = radBelopp(rad);
  const liten = "bok-mono rounded-md border border-bok-linje bg-bok-yta px-2 py-[6px] text-[13px] text-bok-text focus:border-bok-lank focus:outline-none";
  return (
    <div
      data-testid="faktura-formular-rad"
      className="grid grid-cols-2 gap-2 border-b border-bok-linje-svagast pb-2 sm:grid-cols-[minmax(120px,1fr)_minmax(140px,2fr)_70px_60px_90px_80px_auto]"
    >
      <select
        aria-label={`Artikel, rad ${nummer}`}
        value={rad.artikelId ?? FRI_RAD}
        onChange={(e) => onArtikel(e.target.value)}
        className={liten}
      >
        <option value={FRI_RAD}>Fri rad</option>
        {artiklar.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name}
          </option>
        ))}
      </select>
      <input
        aria-label={`Text, rad ${nummer}`}
        placeholder="Vad som faktureras"
        value={rad.text}
        onChange={(e) => onAndra({ text: e.target.value })}
        className={liten}
      />
      <input
        aria-label={`Antal, rad ${nummer}`}
        inputMode="decimal"
        value={rad.antal}
        onChange={(e) => onAndra({ antal: e.target.value })}
        className={`${liten} text-right`}
      />
      <input
        aria-label={`Enhet, rad ${nummer}`}
        value={rad.enhet}
        onChange={(e) => onAndra({ enhet: e.target.value })}
        className={liten}
      />
      <input
        aria-label={`Pris kr, rad ${nummer}`}
        inputMode="decimal"
        placeholder="Pris kr"
        value={rad.pris}
        onChange={(e) => onAndra({ pris: e.target.value })}
        className={`${liten} text-right`}
      />
      <select
        aria-label={`Moms, rad ${nummer}`}
        value={rad.moms}
        onChange={(e) => onAndra({ moms: e.target.value })}
        className={liten}
      >
        {MOMSKODER.map((m) => (
          <option key={m.kod} value={m.kod}>
            {m.text}
          </option>
        ))}
      </select>
      <div className="flex items-center justify-end gap-2">
        <span className="bok-mono bok-tal whitespace-nowrap text-[13px] text-bok-text">
          {belopp === null ? "–" : formatBelopp(belopp)}
        </span>
        {kanTasBort && (
          <button
            type="button"
            aria-label={`Ta bort rad ${nummer}`}
            onClick={onTaBort}
            className="bok-mono text-[13px] text-bok-meta hover:text-bok-text"
          >
            ×
          </button>
        )}
      </div>
      <textarea
        aria-label={`Kommentar, rad ${nummer}`}
        placeholder="Kommentar på fakturan, t.ex. 2026-06-29 --> 2026-07-02 eller fri text"
        rows={2}
        maxLength={200}
        value={rad.kommentar}
        onChange={(e) => onAndra({ kommentar: e.target.value })}
        className={`${liten} col-span-full resize-y`}
      />
      {visaKonto && (
        <label className="col-span-full flex items-center gap-2 text-[12px] text-bok-meta">
          Intäktskonto
          <input
            aria-label={`Intäktskonto, rad ${nummer}`}
            inputMode="numeric"
            value={rad.konto}
            onChange={(e) => onAndra({ konto: e.target.value })}
            className={`${liten} w-[80px]`}
          />
        </label>
      )}
    </div>
  );
}
