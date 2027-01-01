"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { LasKnapp } from "@/components/skal/LasKnapp";
import { KOLUMN_BREDD, MOBIL_KOLUMN_BREDD, kolumnerPaMobil } from "@/components/skal/VySektion";
import { useBeslutFokus } from "@/components/skal/BeslutFokus";
import { useDetalj } from "@/components/skal/DetaljKontext";
import { LikadanLank, PdfLank, SkickaLankar, UtkastLankar } from "@/components/skal/FakturaRadLankar";
import { aldersTon } from "@/lib/chattyta/alder";
import {
  BESLUT_NYCKEL,
  FAKTUROR_NYCKEL,
  LONER_NYCKEL,
  VOUCHERS_NYCKEL,
  angraUtanUnderlag,
  forsokIgenMedUnderlag,
  godkannUtanUnderlag,
  bokforLonebesked,
  kopplaLonebesked,
  registreraBetalning,
  type BeslutSvar,
  type UtanUnderlag,
} from "@/lib/chattyta/api";
import { oppnaKvitto } from "@/lib/skal/bocker";
import type { RadMal } from "@/lib/skal/detalj";
import type { LasData } from "@/lib/skal/las";
import type { RadVariant, VyRadData } from "@/lib/skal/vydata";

/**
 * `VyRad` (komponenter.md): padding 9/8, margin 0 -8, radius 6,
 * border-bottom 1px #f4f4f5. Vänster titel 14 + metarad mono 11.
 * Höger mono 14 tabular.
 *
 * OBS namnkrock: det här är EN RAD I VYN. Raden AV VYER heter `VySvep`.
 */

/**
 * `ny`-markeringen är kortvarig. Annars färgas listan grön över tiden och
 * grönt slutar betyda "postat och låst" — en av de två toner som bär
 * betydelse. Varaktigheten står på ETT ställe.
 *
 * Talet självt är inte taget: designen säger "kortvarig" och inget mer.
 */
export const NY_MARKERING_MS = 6000;

/** Radens luft på desktop, samma i skelettraden så att listan inte hoppar. */
export const RAD_PY = "py-[8px]";

const MAL_TITEL: Record<RadMal["typ"], string> = {
  konto: "Öppna huvudboken",
  ver: "Öppna verifikationen",
  vy: "Gå till vyn",
};

const META_FARG: Record<RadVariant, string> = {
  normal: "var(--bok-meta)",
  saknar: "var(--bok-vantar-meta)",
  vantar: "var(--bok-vantar-meta)",
  pagaende: "var(--bok-meta)",
  ny: "var(--bok-klart-meta)",
  fel: "var(--bok-fel-meta)",
  paverkad: "var(--bok-vantar-meta)",
};

/**
 * `saknar` och `vantar` är de två raderna som väntar på människan; bara de
 * blir röda med åldern. Utan `ageDays` gäller
 * tabellen ovan, så en rad som inte vet sin ålder aldrig gissas röd.
 */
const ALDRANDE = new Set<RadVariant>(["saknar", "vantar"]);
const TON_FARG = { vantar: "var(--bok-vantar-meta)", forfallen: "var(--bok-fel-meta)" } as const;

function metaFarg(variant: RadVariant, ageDays: number | undefined): string {
  if (ageDays === undefined || !ALDRANDE.has(variant)) return META_FARG[variant];
  return TON_FARG[aldersTon(ageDays)];
}

export function VyRad({
  titel,
  meta,
  nummer,
  hoger,
  variant = "normal",
  summa = false,
  struken = false,
  hogerFore,
  kolumner,
  kolumnRubriker,
  storlek = "desktop",
  ageDays,
  kvitto,
  forsokIgen,
  kopplaLonebesked: koppla,
  bokforLon,
  betalning,
  utkast,
  skicka,
  pdf,
  likadan,
  beslut,
  fraga,
  underlagsval,
  lankar,
  inlagg,
  las,
  mal,
  traff,
}: {
  titel: string;
  meta?: string;
  /** Kontonumret: en egen kolumn före titeln på desktop, först i metaraden på mobilen. */
  nummer?: string;
  hoger: string;
  variant?: RadVariant;
  summa?: boolean;
  /** Raden gäller inte längre: titel och belopp stryks över. */
  struken?: boolean;
  /** Beloppet före en rättelse, överstruket framför `hoger`. */
  hogerFore?: string;
  /** Beloppskolumner före `hoger` (Balansräkningen). */
  kolumner?: string[];
  /** Kolumnernas etiketter i mobilens metarad; en tom etikett ger bara talet. */
  kolumnRubriker?: string[];
  storlek?: "desktop" | "mobil";
  /** Serverns `age_days`; färgar metaraden för `saknar`/`vantar` (§10). */
  ageDays?: number;
  /** Länken till verifikationens kvitto (FU23). */
  kvitto?: { voucherId: string; nummer: string };
  /** Ett underlag agenten avstod från: länken `försök igen` i metaraden. */
  forsokIgen?: { sourceId: string };
  /** Ett lönebesked som inte är underlag än: länken `koppla lönebesked till A-11`. */
  kopplaLonebesked?: VyRadData["kopplaLonebesked"];
  /** En obokad lön med entydig utbetalning: länken `bokför`, ett tryck. */
  bokforLon?: VyRadData["bokforLon"];
  /** En obetald faktura: länken `registrera betalning` och dess fält. */
  betalning?: VyRadData["betalning"];
  /** Ett fakturautkast i Fakturor: `utfärda` · `ändra` · `ta bort`. */
  utkast?: VyRadData["utkast"];
  /** En utfärdad faktura: `pdf` · `skriv e-post` · `markera skickad`. */
  skicka?: VyRadData["skicka"];
  /** En betald fakturas PDF. */
  pdf?: VyRadData["pdf"];
  likadan?: VyRadData["likadan"];
  /** Ett öppet beslut: titeln tar upp det i chatten. */
  beslut?: BeslutSvar;
  /** `be agenten` (eller `etikett`) i metaraden fyller vyns chattfält. */
  fraga?: VyRadData["fraga"];
  /** Postad utan underlag: `kommer senare` · `inget underlag`, eller `ångra`. */
  underlagsval?: VyRadData["underlagsval"];
  /** Kedjans andra steg, som länkar i metaraden. */
  lankar?: VyRadData["lankar"];
  /** Inlägget i målvyns tråd som visas när titeln följer `mal`. */
  inlagg?: VyRadData["inlagg"];
  /** Ett lås sist på raden, efter högerkolumnen. */
  las?: LasData;
  /**
   * Vart titeln leder: huvudboken, verifikationen eller en annan vy. Bara
   * titeln är knappen, så att `kvitto` och `försök igen` i metaraden förblir
   * egna tryck.
   */
  mal?: RadMal;
  /** Sökrutans träff: de matchade tecknen markeras. */
  traff?: VyRadData["traff"];
}) {
  // Markeringen tas bort av sig själv; raden ligger kvar.
  const [nyAktiv, setNyAktiv] = useState(variant === "ny");
  useEffect(() => {
    if (variant !== "ny") return;
    setNyAktiv(true);
    const t = setTimeout(() => setNyAktiv(false), NY_MARKERING_MS);
    return () => clearTimeout(t);
  }, [variant]);

  const { valt, valj, fyll, visaInlagg } = useBeslutFokus();
  const detalj = useDetalj();
  const pagaende = variant === "pagaende";
  const yta = nyAktiv ? "var(--bok-klart-yta)" : pagaende ? "var(--bok-yta-svag)" : undefined;
  const textFarg = pagaende || struken ? "var(--bok-meta)" : undefined;
  const streck = struken ? "line-through" : undefined;
  const iKolumner = !!kolumner && (storlek === "desktop" || kolumnerPaMobil(kolumner.length + 1));
  const kolumnBredd = storlek === "desktop" ? KOLUMN_BREDD : MOBIL_KOLUMN_BREDD;
  // Balansräkningens ingående och förändring är dämpade bredvid saldot; debet
  // och kredit väger lika och står i samma färg.
  const dampad = !!kolumner && kolumner.length > 1;
  // En rapportrad (kontonummer eller beloppskolumner) står på en rad och kan
  // packas tätare; en rad med metarad behöver luften.
  const nummerKolumn = storlek === "desktop" && nummer !== undefined;
  const tabell = nummerKolumn || iKolumner;
  // Mobilen har inte bredd för fler än två kolumner: de står i metaraden i stället.
  const kolumnMeta =
    kolumner && !iKolumner
      ? kolumner
          .map((k, i) => (k ? `${kolumnRubriker?.[i] ?? ""} ${k}`.trim() : ""))
          .filter(Boolean)
          .join(" · ")
      : undefined;
  const metaText = [nummerKolumn ? undefined : nummer, meta, kolumnMeta].filter(Boolean).join(" · ") || undefined;
  const [betalar, setBetalar] = useState(false);

  return (
    <div
      data-variant={variant}
      data-ny={nyAktiv ? "true" : undefined}
      className={`flex items-baseline justify-between gap-[14px] border-b border-bok-linje-svagast ${
        storlek === "desktop" ? `-mx-2 rounded-md px-2 ${tabell ? "py-[6px]" : RAD_PY}` : "py-[10px]"
      }`}
      style={{ background: yta }}
    >
      {nummerKolumn && (
        <span data-testid="vyrad-nummer" className="bok-mono bok-tal -mr-1 w-[38px] shrink-0 text-[11px] text-bok-meta">
          {nummer}
        </span>
      )}
      <span className={`flex min-w-0 flex-col gap-[2px] ${tabell ? "flex-1" : ""}`}>
        {beslut ? (
          <button
            type="button"
            data-testid="vyrad-beslut"
            aria-pressed={valt?.id === beslut.id}
            onClick={() => {
              valj(beslut);
              // Ett beslut i en annan vy: dit, där kortet står i tråden.
              if (mal?.typ === "vy") detalj?.oppna(mal);
            }}
            title="Ta upp i chatten"
            className={`min-w-0 cursor-pointer break-words text-left underline-offset-[3px] hover:underline ${
              storlek === "desktop" ? "text-[14px]" : "text-[15px]"
            } ${valt?.id === beslut.id ? "underline" : ""}`}
          >
            <Markerad text={titel} index={traff?.titel} />
          </button>
        ) : mal && detalj ? (
          <button
            type="button"
            data-testid="vyrad-oppna"
            onClick={() => {
              detalj.oppna(mal);
              if (inlagg) visaInlagg(inlagg.viewKey, inlagg.postId);
            }}
            title={MAL_TITEL[mal.typ]}
            className={`min-w-0 cursor-pointer break-words text-left underline-offset-[3px] hover:underline ${
              storlek === "desktop" ? "text-[14px]" : "text-[15px]"
            }`}
            style={{ color: textFarg, fontWeight: summa ? 500 : undefined, textDecoration: streck }}
          >
            <Markerad text={titel} index={traff?.titel} />
          </button>
        ) : (
          <span
            className={storlek === "desktop" ? "text-[14px]" : "text-[15px]"}
            style={{ color: textFarg, fontWeight: summa ? 500 : undefined, textDecoration: streck }}
          >
            <Markerad text={titel} index={traff?.titel} />
          </span>
        )}
        {(metaText || kvitto || forsokIgen || koppla || bokforLon || betalning || fraga || underlagsval || utkast || skicka || pdf || likadan || (lankar && detalj)) && (
          <span
            className={`bok-mono ${storlek === "desktop" ? "text-[11px]" : "text-[12px]"}`}
            style={{ color: metaFarg(variant, ageDays) }}
          >
            {/* Ett eget element, så att texten går att hitta och färga skild
                från länkarna efter den. */}
            {metaText && (
              <span style={{ color: metaFarg(variant, ageDays) }}>
                <Markerad text={metaText} index={traff?.meta} />
              </span>
            )}
            {kvitto && <KvittoLank {...kvitto} forsta={!meta} />}
            {forsokIgen && <ForsokIgenLank {...forsokIgen} forsta={!meta && !kvitto} />}
            {koppla && <KopplaLonebeskedLank {...koppla} forsta={!meta && !kvitto && !forsokIgen} />}
            {bokforLon && <BokforLonLank {...bokforLon} forsta={!meta && !kvitto && !forsokIgen && !koppla} />}
            {betalning && !betalar && (
              <MetaLank
                text="registrera betalning"
                titel="Registrera en betalning på fakturan"
                forsta={!meta && !kvitto && !forsokIgen && !koppla && !bokforLon}
                onTryck={() => setBetalar(true)}
              />
            )}
            {utkast && <UtkastLankar utkast={utkast} forsta={!meta} />}
            {skicka && <SkickaLankar skicka={skicka} forsta={!meta} />}
            {pdf && <PdfLank pdfUrl={pdf} forsta={!meta} />}
            {likadan && <LikadanLank draftId={likadan} forsta={!meta && !skicka && !pdf} />}
            {fraga && (
              <MetaLank
                text={fraga.etikett ?? "be agenten"}
                titel="Fyll i chattfältet"
                forsta={!meta && !kvitto && !forsokIgen && !koppla && !bokforLon}
                onTryck={() => {
                  if (fraga.postId) visaInlagg(fraga.viewKey, fraga.postId);
                  fyll(fraga.viewKey, fraga.text);
                }}
              />
            )}
            {underlagsval && (
              <UnderlagsvalLankar {...underlagsval} forsta={!meta && !kvitto && !forsokIgen && !koppla && !fraga} />
            )}
            {detalj &&
              lankar?.map((l, i) => (
                <MetaLank
                  key={`${l.text}-${i}`}
                  text={l.text}
                  titel={MAL_TITEL[l.mal.typ]}
                  forsta={!meta && !kvitto && !forsokIgen && !koppla && !fraga && !underlagsval && i === 0}
                  onTryck={() => detalj.oppna(l.mal)}
                />
              ))}
          </span>
        )}
        {betalning && betalar && <Betalning {...betalning} onKlar={() => setBetalar(false)} />}
      </span>
      {iKolumner && (
        <span className="flex shrink-0">
          {kolumner!.map((k, i) => (
            <span
              key={i}
              data-testid="vyrad-kolumn"
              className={`bok-mono bok-tal whitespace-nowrap text-right ${
                storlek === "desktop" ? "text-[14px]" : "text-[15px]"
              } ${kolumnBredd}`}
              style={{
                color: summa || !dampad ? textFarg : "var(--bok-text-dampad)",
                fontWeight: summa ? 500 : undefined,
                textDecoration: streck,
              }}
            >
              {k}
            </span>
          ))}
        </span>
      )}
      <span
        className={`bok-mono bok-tal whitespace-nowrap ${
          storlek === "desktop" ? "text-[14px]" : "text-[15px]"
        } ${iKolumner ? `-ml-[14px] shrink-0 text-right ${kolumnBredd}` : ""}`}
        style={{ color: textFarg, fontWeight: summa ? 500 : undefined, textDecoration: streck }}
      >
        {hogerFore && (
          <span
            data-testid="vyrad-fore"
            className="mr-[10px] line-through"
            style={{ color: "var(--bok-meta)", fontWeight: 400 }}
          >
            {hogerFore}
          </span>
        )}
        <Markerad text={hoger} index={traff?.hoger} />
        {las && (
          <span className={hoger ? "ml-[10px]" : undefined}>
            <LasKnapp {...las} />
          </span>
        )}
      </span>
    </div>
  );
}

/**
 * Texten med sökträffens tecken markerade, som telescope gör. Utan index
 * är det bara texten.
 */
function Markerad({ text, index }: { text: string; index?: number[] }) {
  if (!index || index.length === 0) return <>{text}</>;
  const traff = new Set(index);
  const delar: { text: string; traff: boolean }[] = [];
  for (let i = 0; i < text.length; i++) {
    const t = traff.has(i);
    const sista = delar[delar.length - 1];
    if (sista && sista.traff === t) sista.text += text[i];
    else delar.push({ text: text[i], traff: t });
  }
  return (
    <>
      {delar.map((d, i) =>
        d.traff ? (
          <mark key={i} className="bg-transparent font-semibold text-bok-lank">
            {d.text}
          </mark>
        ) : (
          <span key={i}>{d.text}</span>
        )
      )}
    </>
  );
}

/** En länk i metaraden, som `kvitto`: `be agenten`, `betalning`. */
function MetaLank({
  text,
  titel,
  forsta,
  onTryck,
}: {
  text: string;
  titel: string;
  forsta: boolean;
  onTryck: () => void;
}) {
  return (
    <>
      {!forsta && " · "}
      <button
        type="button"
        title={titel}
        onClick={onTryck}
        className="text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline"
      >
        {text}
      </button>
    </>
  );
}

/**
 * `kvitto`, som en länk i metaraden. Källan slås upp i `source-context` när
 * den trycks (`oppnaKvitto`), inte när raden ritas. Utan kvitto, eller vid
 * ett fel, säger länken det i stället för att öppna ett tomt fönster.
 */
function KvittoLank({ voucherId, nummer, forsta }: { voucherId: string; nummer: string; forsta: boolean }) {
  const [lage, setLage] = useState<"redo" | "saknas" | "fel">("redo");
  return (
    <>
      {!forsta && " · "}
      <button
        type="button"
        aria-label={`Öppna kvittot till ${nummer}`}
        onClick={() => {
          setLage("redo");
          oppnaKvitto(voucherId)
            .then((fanns) => setLage(fanns ? "redo" : "saknas"))
            .catch(() => setLage("fel"));
        }}
        className="text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline"
      >
        {lage === "saknas" ? "inget kvitto" : lage === "fel" ? "kunde inte öppnas" : "kvitto"}
      </button>
    </>
  );
}

/**
 * `försök igen`: underlaget läggs tillbaka i intagskön (`POST /intake/{id}/retry`)
 * och agenten läser om det med instruktionerna som de är nu. Beslutslistan
 * hämtas om, så raden försvinner när servern inte längre har den öppen.
 * Länken säger vad som hände i stället för att låtsas att något bokförts.
 */
function ForsokIgenLank({ sourceId, forsta }: { sourceId: string; forsta: boolean }) {
  const queryClient = useQueryClient();
  const [lage, setLage] = useState<"redo" | "skickar" | "skickat" | "vantar" | "fel">("redo");
  const text = {
    redo: "försök igen",
    skickar: "skickar…",
    skickat: "agenten läser om",
    vantar: "i kön till nästa pass",
    fel: "gick inte, försök igen",
  }[lage];
  return (
    <>
      {!forsta && " · "}
      <button
        type="button"
        disabled={lage === "skickar" || lage === "skickat" || lage === "vantar"}
        onClick={() => {
          setLage("skickar");
          forsokIgenMedUnderlag(sourceId)
            .then((svar) => {
              setLage(svar.pass_started ? "skickat" : "vantar");
              return queryClient.invalidateQueries({ queryKey: BESLUT_NYCKEL });
            })
            .catch(() => setLage("fel"));
        }}
        className="text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline disabled:no-underline disabled:opacity-70"
      >
        {text}
      </button>
    </>
  );
}

/**
 * `koppla lönebesked till A-11`: lönebeskedets lagrade PDF blir underlag till
 * verifikationen (`POST /payroll/payslips/{id}/attach`). Lönerna och
 * verifikationerna hämtas om, så raden och verifikationens underlag visar
 * kopplingen. Ett fel säger att det inte gick, och länken går att trycka igen.
 */
function KopplaLonebeskedLank({
  payslipId,
  voucherId,
  nummer,
  forsta,
}: {
  payslipId: string;
  voucherId: string;
  nummer: string;
  forsta: boolean;
}) {
  const queryClient = useQueryClient();
  const [lage, setLage] = useState<"redo" | "skickar" | "kopplad" | "fel">("redo");
  const text = {
    redo: `koppla lönebesked till ${nummer}`,
    skickar: "kopplar…",
    kopplad: `kopplat till ${nummer}`,
    fel: "gick inte, försök igen",
  }[lage];
  return (
    <>
      {!forsta && " · "}
      <button
        type="button"
        disabled={lage === "skickar" || lage === "kopplad"}
        onClick={() => {
          setLage("skickar");
          kopplaLonebesked(payslipId, voucherId)
            .then(() => {
              setLage("kopplad");
              return Promise.all([
                queryClient.invalidateQueries({ queryKey: LONER_NYCKEL }),
                queryClient.invalidateQueries({ queryKey: VOUCHERS_NYCKEL }),
              ]);
            })
            .catch(() => setLage("fel"));
        }}
        className="text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline disabled:no-underline disabled:opacity-70"
      >
        {text}
      </button>
    </>
  );
}

/**
 * `bokför`: lönen bokförs mot sin utbetalning direkt, utan agentens omväg.
 * Ett tryck av en inloggad människa; servern vägrar agentens nyckel. Lönerna
 * och verifikationerna hämtas om, så raden flyttar till bokförd.
 */
/** Datum och belopp för en betalning på en faktura; förifyllda med i dag och det som återstår. */
function Betalning({ invoiceId, kvar, onKlar }: { invoiceId: string; kvar: number; onKlar: () => void }) {
  const queryClient = useQueryClient();
  const [datum, setDatum] = useState(() => new Date().toLocaleDateString("sv-SE"));
  const [belopp, setBelopp] = useState(() => (kvar / 100).toFixed(2).replace(".", ","));
  const [lage, setLage] = useState<"redo" | "skickar" | "fel">("redo");
  const [fel, setFel] = useState<string | null>(null);
  const ore = Math.round(Number(belopp.replace(/\s/g, "").replace(",", ".")) * 100);
  const giltigt = Number.isFinite(ore) && ore > 0 && ore <= kvar && /^\d{4}-\d{2}-\d{2}$/.test(datum);
  const falt =
    "bok-mono rounded-md border border-bok-linje bg-bok-yta px-2 py-[3px] text-[12px] text-bok-text focus:border-bok-lank focus:outline-none";
  const skicka = () => {
    setLage("skickar");
    setFel(null);
    registreraBetalning(invoiceId, ore, datum)
      .then(() => {
        onKlar();
        return Promise.all([
          queryClient.invalidateQueries({ queryKey: FAKTUROR_NYCKEL }),
          queryClient.invalidateQueries({ queryKey: VOUCHERS_NYCKEL }),
        ]);
      })
      .catch((e: unknown) => {
        setLage("fel");
        const d = (e as { response?: { data?: { detail?: { error?: string } | string } } })?.response?.data?.detail;
        setFel(typeof d === "string" ? d : (d?.error ?? "Betalningen kunde inte registreras."));
      });
  };
  return (
    <span className="flex flex-wrap items-center gap-2 pt-1">
      <input
        type="date"
        aria-label="Betalningsdag"
        value={datum}
        onChange={(e) => setDatum(e.target.value)}
        className={falt}
      />
      <input
        aria-label="Belopp"
        inputMode="decimal"
        value={belopp}
        onChange={(e) => setBelopp(e.target.value)}
        className={`${falt} w-[110px] text-right`}
      />
      <button
        type="button"
        disabled={!giltigt || lage === "skickar"}
        onClick={skicka}
        className="bok-mono text-[12px] text-bok-lank hover:underline disabled:opacity-60"
      >
        {lage === "skickar" ? "registrerar…" : "registrera"}
      </button>
      <button type="button" onClick={onKlar} className="bok-mono text-[12px] text-bok-meta hover:underline">
        avbryt
      </button>
      {fel && <span className="bok-mono w-full text-[11px] text-bok-fel-meta">{fel}</span>}
    </span>
  );
}

function BokforLonLank({
  payslipId,
  transactionId,
  forsta,
}: {
  payslipId: string;
  transactionId: string;
  forsta: boolean;
}) {
  const queryClient = useQueryClient();
  const [lage, setLage] = useState<"redo" | "skickar" | "bokford" | "fel">("redo");
  const text = {
    redo: "bokför",
    skickar: "bokför…",
    bokford: "bokförd",
    fel: "gick inte, försök igen",
  }[lage];
  return (
    <>
      {!forsta && " · "}
      <button
        type="button"
        title="Bokför lönen mot utbetalningen"
        disabled={lage === "skickar" || lage === "bokford"}
        onClick={() => {
          setLage("skickar");
          bokforLonebesked(payslipId, transactionId)
            .then(() => {
              setLage("bokford");
              return Promise.all([
                queryClient.invalidateQueries({ queryKey: LONER_NYCKEL }),
                queryClient.invalidateQueries({ queryKey: VOUCHERS_NYCKEL }),
              ]);
            })
            .catch(() => setLage("fel"));
        }}
        className="text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline disabled:no-underline disabled:opacity-70"
      >
        {text}
      </button>
    </>
  );
}

/**
 * En postad verifikation utan underlag, godkänd med ett tryck (migration
 * 051): `kommer senare` (underlaget matchas när det kommer) eller `inget
 * underlag` (en periodisering är sitt eget underlag). Ett godkännande ångras
 * med `ångra`. Verifikationerna hämtas om, så raden flyttar till Postade
 * eller tillbaka. Bara en inloggad människa kan trycka; servern vägrar
 * agentens nyckel.
 */
function UnderlagsvalLankar({
  voucherId,
  godkant,
  forsta,
}: {
  voucherId: string;
  godkant?: UtanUnderlag;
  forsta: boolean;
}) {
  const queryClient = useQueryClient();
  const [lage, setLage] = useState<"redo" | "skickar" | "klart" | "fel">("redo");
  const klass =
    "text-bok-lank underline-offset-2 hover:text-bok-lank-hover hover:underline disabled:no-underline disabled:opacity-70";
  const kor = (anrop: () => Promise<void>) => {
    setLage("skickar");
    anrop()
      .then(() => {
        setLage("klart");
        return queryClient.invalidateQueries({ queryKey: VOUCHERS_NYCKEL });
      })
      .catch(() => setLage("fel"));
  };
  const upptagen = lage === "skickar" || lage === "klart";
  const fore = !forsta && " · ";
  if (lage === "skickar" || lage === "klart") {
    return (
      <>
        {fore}
        <span>{lage === "skickar" ? "sparar…" : godkant ? "ångrat" : "godkänt"}</span>
      </>
    );
  }
  const felText = lage === "fel" ? <>{fore}gick inte · </> : fore;
  if (godkant) {
    return (
      <>
        {felText}
        <button
          type="button"
          disabled={upptagen}
          title="Verifikationen saknar underlag igen"
          onClick={() => kor(() => angraUtanUnderlag(voucherId))}
          className={klass}
        >
          ångra
        </button>
      </>
    );
  }
  return (
    <>
      {felText}
      <button
        type="button"
        disabled={upptagen}
        title="Godkänn utan underlag nu; underlaget matchas när det kommer"
        onClick={() => kor(() => godkannUtanUnderlag(voucherId, "later"))}
        className={klass}
      >
        kommer senare
      </button>
      {" · "}
      <button
        type="button"
        disabled={upptagen}
        title="Godkänn utan underlag: verifikationen är sitt eget underlag (t.ex. en periodisering)"
        onClick={() => kor(() => godkannUtanUnderlag(voucherId, "none"))}
        className={klass}
      >
        inget underlag
      </button>
    </>
  );
}

/**
 * Laddning är skelettrader med SAMMA radhöjd, aldrig en spinner över hela
 * ytan (README.md §Tillstånd). Samma höjd gör att listan inte hoppar när
 * data landar.
 */
export function VyRadSkelett({ antal = 4 }: { antal?: number }) {
  return (
    <div aria-hidden="true" data-testid="vyrad-skelett">
      {Array.from({ length: antal }).map((_, i) => (
        <div
          key={i}
          className={`-mx-2 flex items-baseline justify-between gap-[14px] border-b border-bok-linje-svagast px-2 ${RAD_PY}`}
        >
          <span className="flex min-w-0 flex-col gap-[2px]">
            <span className="block h-[14px] w-[160px] rounded bg-bok-linje-svagast" />
            <span className="block h-[11px] w-[90px] rounded bg-bok-linje-svagast" />
          </span>
          <span className="block h-[14px] w-[70px] rounded bg-bok-linje-svagast" />
        </div>
      ))}
    </div>
  );
}
