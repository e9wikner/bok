"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import { FALT, Falt, Knapp } from "@/components/skal/Formular";
import { ArtikelFormular, KundFormular, Ruta } from "@/components/skal/RegisterFormular";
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
  type IfylltForm,
  type UtkastSvar,
  fakturaApi,
  forfallodag,
  formFranUtkast,
  forslagFranUtkast,
  flyttaManad,
  kopiaFranUtkast,
  kundVillkor,
  lasKommentar,
  manadsnamn,
  medManad,
  nyttForm,
  skrivKommentar,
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
import { ARTIKLAR_NYCKEL, KUNDER_NYCKEL, MOMSKODER, type Artikel, type Kund, kronorTillOre, momsText, useArtiklar, useKunder } from "@/lib/skal/kunder";

const NY_KUND = "__ny__";
const FRI_RAD = "";

const LANK = "bok-mono text-[12px] text-bok-lank underline-offset-2 hover:underline";

/**
 * Ny faktura, eller ett utkast som ändras (`draftId`): agentens förslag eller
 * ett eget. En ny är alltid förifylld: ur den förra fakturan (allt utom
 * antalet), ur en vald faktura (`kopiaAv`) eller ur det agenten läst ut ur
 * fältet (`ifylld`). Oftast återstår att skriva antalet och trycka.
 *
 * Det som redan är ifyllt ur serien, kunden eller artikeln står som en rad
 * text med `ändra`. Radens leverans är ett val där det som gäller alltid är
 * markerat: en månad, eller fakturadatumet. Annan text på raden, eller en
 * period, skrivs under `+ kommentar`.
 *
 * `Utfärda och bokför` sparar och utfärdar i samma tryck; sedan visas
 * fakturan med `Skicka` (`onUtfardad`).
 */
export function FakturaFormular({
  draftId,
  kopiaAv,
  ifylld,
  notering,
  onKlar,
  onUtfardad,
}: {
  draftId?: string;
  kopiaAv?: string;
  ifylld?: IfylltForm;
  /** Varför agenten inte kunde fylla i formuläret. */
  notering?: string;
  /** `sparad`: fakturan är utfärdad eller utkastet sparat, inte avbrutet. */
  onKlar: (sparad?: boolean) => void;
  onUtfardad: (invoiceId: string, nummer: string) => void;
}) {
  const kallId = draftId ?? kopiaAv;
  const tomStart = !kallId && !ifylld;
  const rubrik = draftId ? "Ändra faktura" : "Ny faktura";
  const queryClient = useQueryClient();
  const kunder = useKunder();
  const artiklar = useArtiklar();
  // Inget sparat svar: formuläret tar det första det får, och efter en
  // utfärdad faktura vore det förra numret upptaget.
  const nummer = useQuery({
    queryKey: [...FAKTUROR_NYCKEL, "nasta-nummer"],
    queryFn: fakturaApi.nastaNummer,
    enabled: !draftId,
    staleTime: 0,
    gcTime: 0,
  });
  const utkast = useQuery({
    queryKey: [...FAKTUROR_NYCKEL, "utkast", kallId],
    queryFn: () => fakturaApi.utkast(kallId!),
    enabled: !!kallId,
    staleTime: 0,
    gcTime: 0,
  });

  const forra = useQuery({
    queryKey: [...FAKTUROR_NYCKEL, "forra"],
    queryFn: () => fakturaApi.forra(),
    enabled: tomStart,
    staleTime: 0,
    gcTime: 0,
    retry: false,
  });

  const [form, setForm] = useState<FakturaForm | null>(ifylld?.form ?? null);
  const [noteringar, setNoteringar] = useState<string[]>(ifylld?.noteringar ?? (notering ? [notering] : []));
  // Raderna är ännu bara förslaget ur den förra fakturan: ett kundbyte får
  // byta dem mot den kundens.
  const radernaOrorda = useRef(tomStart);
  // Det utkast som sparats senast; ett ersatt förslag får ett nytt id.
  const [aktuelltId, setAktuelltId] = useState<string | undefined>(draftId);
  const [nyKund, setNyKund] = useState(false);
  const [visaHuvud, setVisaHuvud] = useState(false);
  const [visaRader, setVisaRader] = useState(false);
  // Raden vars innehåll sparas som artikel.
  const [blirArtikel, setBlirArtikel] = useState<string | null>(null);
  const [lage, setLage] = useState<"redo" | "sparar" | "utfardar">("redo");
  const [fel, setFel] = useState<string | null>(null);

  useEffect(() => {
    if (!utkast.data || form !== null) return;
    if (draftId) return setForm(formFranUtkast(utkast.data));
    const kopia = kopiaFranUtkast(utkast.data);
    setForm({ ...kopia.form, nummer: nummer.data ?? "" });
    setNoteringar(kopia.noteringar);
  }, [draftId, utkast.data, form, nummer.data]);
  useEffect(() => {
    if (!tomStart || form !== null || forra.isPending) return;
    // Ingen förra faktura, eller den gick inte att läsa: ett tomt formulär.
    const forslag = forra.data ? forslagFranUtkast(forra.data) : { form: nyttForm(), noteringar: [] };
    setForm({ ...forslag.form, nummer: nummer.data ?? "" });
    setNoteringar((n) => [...n, ...forslag.noteringar]);
  }, [tomStart, form, forra.isPending, forra.data, nummer.data]);
  useEffect(() => {
    if (!draftId && nummer.data) setForm((f) => (f && !f.nummer ? { ...f, nummer: nummer.data } : f));
  }, [draftId, nummer.data]);

  const kundLista = useMemo(() => kunder.data ?? [], [kunder.data]);
  const artikelLista = artiklar.data ?? [];

  if (utkast.isError) {
    return (
      <Ruta rubrik={rubrik}>
        <VyBanner
          ton="fel"
          text={
            kopiaAv
              ? "Den förra fakturan kunde inte läsas. Skriv fakturan med Ny faktura."
              : "Utkastet kunde inte läsas. Det kan ha utfärdats eller ersatts."
          }
        />
        <div>
          <Knapp type="button" sekundar onClick={() => onKlar()}>
            Stäng
          </Knapp>
        </div>
      </Ruta>
    );
  }
  if (!form) {
    return (
      <Ruta rubrik={rubrik}>
        <div className="bok-mono text-[12px] text-bok-meta">{draftId ? "Läser utkastet…" : "Läser den förra fakturan…"}</div>
      </Ruta>
    );
  }

  const satt = (andring: Partial<FakturaForm>) => {
    setFel(null);
    setForm((f) => (f ? { ...f, ...andring } : f));
  };
  const sattRader = (rader: FormRad[]) => {
    radernaOrorda.current = false;
    satt({ rader });
  };
  const sattRad = (nyckel: string, andring: Partial<FormRad>) =>
    sattRader(form.rader.map((r) => (r.nyckel === nyckel ? { ...r, ...andring } : r)));
  const valjArtikel = (rad: FormRad, artikelId: string) => {
    const a = artikelLista.find((x) => x.id === artikelId);
    const ny = a ? radFranArtikel(a, rad.antal) : { ...tomRad(), antal: rad.antal };
    sattRader(form.rader.map((r) => (r.nyckel === rad.nyckel ? { ...ny, nyckel: rad.nyckel, kommentar: r.kommentar } : r)));
  };

  const kund: Kund | undefined = kundLista.find((k) => k.id === form.kundId);
  const villkor = villkorDagar(form.villkor) ?? 0;
  /** Byter kund, och villkoret till kundens. Orörda rader blir den kundens förra. */
  const valjKund = (kundId: string, lista: Kund[] = kundLista) => {
    satt({ kundId, villkor: String(kundVillkor(lista, kundId)), ...(radernaOrorda.current ? { referens: "" } : {}) });
    const namn = lista.find((k) => k.id === kundId)?.name;
    if (!radernaOrorda.current || !namn) return;
    // Det som gällde den förra kundens rader.
    setNoteringar([]);
    const byt = (u: UtkastSvar | null) => {
      if (!radernaOrorda.current) return;
      const forslag = u ? forslagFranUtkast(u) : null;
      setForm((f) =>
        f?.kundId === kundId
          ? { ...f, rader: forslag?.form.rader ?? [tomRad()], referens: forslag?.form.referens ?? "" }
          : f
      );
      setNoteringar(forslag?.noteringar ?? []);
    };
    fakturaApi.forra(namn).then(byt, () => byt(null));
  };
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
      // Felet kan gälla ett fält som står som text.
      if (/nummer|datum|villkor/i.test(problem)) setVisaHuvud(true);
      if (/^(Priset|Intäktskontot|Skriv vad)/.test(problem)) setVisaRader(true);
      return null;
    }
    try {
      const req = tillRequest(form);
      const svar = aktuelltId ? await fakturaApi.ersatt(aktuelltId, req) : await fakturaApi.skapa(req);
      setAktuelltId(svar.id);
      return svar.id;
    } catch (e) {
      setFel(serverFel(e, "Utkastet kunde inte sparas."));
      setVisaHuvud(true);
      return null;
    }
  };

  const spara = async () => {
    setLage("sparar");
    const id = await sparaUtkast();
    setLage("redo");
    if (!id) return;
    invalidera(false);
    onKlar(true);
  };

  const utfarda = async () => {
    setLage("sparar");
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
      if (utfall.invoice_id) onUtfardad(utfall.invoice_id, form.nummer.trim());
      else onKlar(true);
      return;
    }
    taBortUtfardande(queryClient, id);
    invalidera(false);
    if (utfall.utfall === "fel") setFel(`${utfardaFelText(utfall.kod)} Utkastet är sparat under Att utfärda.`);
    else if (utfall.utfall === "ersatt") setFel("Förslaget hann ersättas. Stäng och öppna det nya.");
    else setFel("Svaret kom inte fram. Utkastet är sparat; försök igen — ett utkast kan bara bli en faktura.");
  };

  const artikelRad = form.rader.find((r) => r.nyckel === blirArtikel);

  return (
    <Ruta rubrik={rubrik}>
      <Noteringar noteringar={noteringar} />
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
        {/* Datum, nummer, villkor, referens: redan ifyllda, ändras vid behov */}
        {!visaHuvud && (
          <div className="bok-mono text-[12px] leading-[1.5] text-bok-meta" data-testid="faktura-huvud">
            {[
              form.nummer ? `Faktura ${form.nummer}` : "Fakturanummer saknas",
              form.datum,
              `${form.villkor} dagar, förfaller ${forfallodag(form.datum, villkor)}`,
              form.referens ? `er referens ${form.referens}` : null,
            ]
              .filter(Boolean)
              .join(" · ")}
            {" · "}
            <button type="button" aria-label="Ändra datum, nummer och villkor" onClick={() => setVisaHuvud(true)} className={LANK}>
              ändra
            </button>
          </div>
        )}
        {visaHuvud && <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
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
          <Falt etikett="Er referens" hjalp="Utan den används kundens kontaktperson">
            <input value={form.referens} onChange={(e) => satt({ referens: e.target.value })} className={FALT} />
          </Falt>
        </div>}

        {/* Raderna */}
        <div className="flex flex-col gap-2" data-testid="faktura-rader">
          {form.rader.map((rad, i) => (
            <RadFalt
              key={rad.nyckel}
              rad={rad}
              nummer={i + 1}
              artiklar={artikelLista}
              visaAllt={visaRader}
              datum={form.datum}
              kanTasBort={form.rader.length > 1}
              onArtikel={(id) => valjArtikel(rad, id)}
              onAndra={(a) => sattRad(rad.nyckel, a)}
              onBlirArtikel={() => setBlirArtikel(rad.nyckel)}
              onTaBort={() => sattRader(form.rader.filter((r) => r.nyckel !== rad.nyckel))}
            />
          ))}
          <div>
            <button
              type="button"
              onClick={() => sattRader([...form.rader, tomRad()])}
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

        {fel && <VyBanner ton="fel" text={fel} />}

        <div className="flex flex-wrap gap-3">
          <Knapp type="button" disabled={upptagen} onClick={() => void utfarda()}>
            {lage === "utfardar" ? "Utfärdar…" : "Utfärda och bokför"}
          </Knapp>
          <Knapp sekundar disabled={upptagen}>
            {lage === "sparar" ? "Sparar…" : "Spara utkast"}
          </Knapp>
          <Knapp type="button" sekundar disabled={upptagen} onClick={() => onKlar()}>
            Avbryt
          </Knapp>
        </div>
      </form>

      {/* Ett eget formulär, därför utanför fakturans. */}
      {artikelRad && (
        <div className="rounded-[8px] border border-bok-linje-svag px-3 py-3">
          <ArtikelFormular
            key={artikelRad.nyckel}
            forslag={{
              namn: artikelRad.text,
              enhet: artikelRad.enhet,
              pris: artikelRad.pris,
              moms: artikelRad.moms,
              konto: artikelRad.konto,
            }}
            onSparad={(a) => {
              queryClient.setQueryData<Artikel[]>(ARTIKLAR_NYCKEL, (lista) => [...(lista ?? []), a]);
              void queryClient.invalidateQueries({ queryKey: ARTIKLAR_NYCKEL });
              setBlirArtikel(null);
              sattRad(artikelRad.nyckel, {
                ...radFranArtikel(a, artikelRad.antal),
                nyckel: artikelRad.nyckel,
                kommentar: artikelRad.kommentar,
              });
            }}
            onAvbryt={() => setBlirArtikel(null)}
          />
        </div>
      )}
    </Ruta>
  );
}

/** Det som ska kontrolleras i ett ifyllt formulär. */
function Noteringar({ noteringar }: { noteringar: string[] }) {
  if (noteringar.length === 0) return null;
  return <VyBanner ton="varning" text={noteringar.join(" ")} />;
}

function SummaRad({ text, ore, stark }: { text: string; ore: number; stark?: boolean }) {
  return (
    <div className={`flex w-full max-w-[280px] justify-between gap-4 ${stark ? "font-medium text-bok-text" : "text-bok-text-dampad"}`}>
      <span>{text}</span>
      <span className="bok-mono bok-tal">{formatBelopp(ore)}</span>
    </div>
  );
}

/**
 * En rad: artikel, antal och kommentar. Det artikeln redan säger (text, enhet,
 * pris, moms, konto) står som text med `ändra`; en fri rad visar alla fält.
 */
function RadFalt({
  rad,
  nummer,
  artiklar,
  visaAllt,
  datum,
  kanTasBort,
  onArtikel,
  onAndra,
  onBlirArtikel,
  onTaBort,
}: {
  rad: FormRad;
  nummer: number;
  artiklar: Artikel[];
  visaAllt: boolean;
  datum: string;
  kanTasBort: boolean;
  onArtikel: (id: string) => void;
  onAndra: (a: Partial<FormRad>) => void;
  onBlirArtikel: () => void;
  onTaBort: () => void;
}) {
  // Utan pris finns inget att visa som text. Läses en gång, så att fälten
  // inte fälls ihop medan priset skrivs.
  const [utfalld, setUtfalld] = useState(() => kronorTillOre(rad.pris) === null);
  const artikel = artiklar.find((a) => a.id === rad.artikelId);
  const oppen = utfalld || visaAllt || !rad.artikelId;
  const belopp = radBelopp(rad);
  const pris = kronorTillOre(rad.pris);
  const { leverans, text: friText } = lasKommentar(rad.kommentar);
  const vald = leverans?.manad ?? null;
  const [visaKommentar, setVisaKommentar] = useState(() => !!friText || (!!leverans && !vald));
  const valjLeverans = (m: string | null) => onAndra({ kommentar: medManad(rad.kommentar, m) });
  const denna = /^\d{4}-\d{2}-\d{2}$/.test(datum) ? datum.slice(0, 7) : null;
  const manader = [...new Set([...(denna ? [flyttaManad(denna, -1), denna] : []), ...(vald ? [vald] : [])])].sort();
  const liten =
    "bok-mono rounded-md border border-bok-linje bg-bok-yta px-2 py-[6px] text-[13px] text-bok-text focus:border-bok-lank focus:outline-none";
  return (
    <div data-testid="faktura-formular-rad" className="flex flex-col gap-2 border-b border-bok-linje-svagast pb-3">
      <div className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
        <select
          aria-label={`Artikel, rad ${nummer}`}
          value={rad.artikelId ?? FRI_RAD}
          onChange={(e) => {
            setUtfalld(false);
            onArtikel(e.target.value);
          }}
          className={`${liten} w-full min-w-0 sm:w-auto sm:flex-1`}
        >
          <option value={FRI_RAD}>Fri rad</option>
          {rad.artikelId && !artikel && <option value={rad.artikelId}>{rad.text}</option>}
          {artiklar.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name}
            </option>
          ))}
        </select>
        <input
          aria-label={`Antal, rad ${nummer}`}
          inputMode="decimal"
          placeholder="Antal"
          // Det enda som återstår i en förifylld faktura.
          autoFocus={nummer === 1 && rad.antal === ""}
          value={rad.antal}
          onChange={(e) => onAndra({ antal: e.target.value })}
          className={`${liten} w-[70px] text-right`}
        />
        {!oppen && <span className="bok-mono text-[13px] text-bok-meta">{rad.enhet}</span>}
        <span className="bok-mono bok-tal ml-auto min-w-[80px] whitespace-nowrap text-right text-[13px] text-bok-text">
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

      {!oppen && (
        <div className="bok-mono text-[12px] leading-[1.5] text-bok-meta">
          {[
            artikel && artikel.name !== rad.text ? rad.text : null,
            `${rad.pris} kr per ${rad.enhet}${artikel && pris !== artikel.unit_price ? ` (artikeln har ${formatBelopp(artikel.unit_price)})` : ""}`,
            `moms ${momsText(rad.moms)}`,
          ]
            .filter(Boolean)
            .join(" · ")}
          {" · "}
          <button type="button" aria-label={`Ändra rad ${nummer}`} onClick={() => setUtfalld(true)} className={LANK}>
            ändra
          </button>
        </div>
      )}

      {oppen && (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-[minmax(140px,1fr)_60px_90px_90px_70px]">
          <input
            aria-label={`Text, rad ${nummer}`}
            placeholder="Vad som faktureras"
            value={rad.text}
            onChange={(e) => onAndra({ text: e.target.value })}
            className={`${liten} col-span-2 min-w-0 sm:col-span-1`}
          />
          <input
            aria-label={`Enhet, rad ${nummer}`}
            value={rad.enhet}
            onChange={(e) => onAndra({ enhet: e.target.value })}
            className={`${liten} min-w-0`}
          />
          <input
            aria-label={`Pris kr, rad ${nummer}`}
            inputMode="decimal"
            placeholder="Pris kr"
            value={rad.pris}
            onChange={(e) => onAndra({ pris: e.target.value })}
            className={`${liten} min-w-0 text-right`}
          />
          <select
            aria-label={`Moms, rad ${nummer}`}
            value={rad.moms}
            onChange={(e) => onAndra({ moms: e.target.value })}
            className={`${liten} min-w-0`}
          >
            {MOMSKODER.map((m) => (
              <option key={m.kod} value={m.kod}>
                {m.text}
              </option>
            ))}
          </select>
          <input
            aria-label={`Intäktskonto, rad ${nummer}`}
            title="Intäktskonto"
            inputMode="numeric"
            value={rad.konto}
            onChange={(e) => onAndra({ konto: e.target.value })}
            className={`${liten} min-w-0`}
          />
        </div>
      )}
      {!rad.artikelId && rad.text.trim() && pris !== null && (
        <div>
          <button type="button" onClick={onBlirArtikel} className={LANK}>
            spara som artikel
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <span className="text-[12px] text-bok-meta">Levererat</span>
        {manader.map((m) => (
          <Val key={m} text={manadsnamn(m)} vald={vald === m} onValj={() => valjLeverans(m)} />
        ))}
        {leverans && !vald ? (
          <Val text={skrivKommentar(leverans, null)} vald onValj={() => undefined} />
        ) : null}
        {denna && <Val text={datum} vald={!leverans} onValj={() => valjLeverans(null)} />}
        {!visaKommentar && (
          <button type="button" onClick={() => setVisaKommentar(true)} className={LANK}>
            + kommentar
          </button>
        )}
      </div>
      {visaKommentar && (
        <textarea
          aria-label={`Kommentar, rad ${nummer}`}
          placeholder="Kommentar på fakturan"
          rows={2}
          maxLength={200}
          value={rad.kommentar}
          onChange={(e) => onAndra({ kommentar: e.target.value })}
          className={`${liten} resize-y`}
        />
      )}
    </div>
  );
}

/** Ett val bland flera, där det valda är ifyllt. */
function Val({ text, vald, onValj }: { text: string; vald: boolean; onValj: () => void }) {
  return (
    <button
      type="button"
      aria-pressed={vald}
      onClick={onValj}
      className={`rounded-full border px-3 py-[3px] text-[12px] ${
        vald ? "border-bok-black bg-bok-black text-bok-yta" : "border-bok-linje text-bok-text-2 hover:bg-bok-yta-svag"
      }`}
    >
      {text}
    </button>
  );
}
