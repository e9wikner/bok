"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { FALT, Falt, Knapp, Rubrik } from "@/components/skal/Formular";
import { VyBanner } from "@/components/skal/VyBanner";
import { VyRadSkelett } from "@/components/skal/VyRad";
import { felText } from "@/lib/skal/anstallda";
import {
  JAMFORELSE_NYCKEL,
  type Jamforelsekorning,
  type Modellstatus,
  type Ogonblicksbild,
  UTFALL_TECKEN,
  jamforelseApi,
  kortNamn,
  kronorUngefar,
  kvarAttKora,
  leverantorer,
  modellerFor,
  uppskattadKostnad,
} from "@/lib/skal/modell";

const CELL = "border-b border-bok-linje-svagast px-2 py-[7px] text-left align-top";
const RUBRIKCELL = "border-b border-bok-kant px-2 pb-[6px] pt-2 text-left align-bottom font-normal text-bok-text-svag";
const TAL = `${CELL} bok-mono whitespace-nowrap text-right`;

/**
 * Jämförelsen av modellerna på underlagspasset (`scripts/model_eval.py`,
 * `docs/modellutvardering.md`): resultatet per modell på en fryst kopia av
 * böckerna, och en ny körning med de modeller man väljer. Körningen görs i
 * servern på kopior och rör aldrig böckerna, men den kostar pengar, så bara en
 * inloggad människa kan starta den.
 */
export function ModellJamforelse({ status }: { status: Modellstatus }) {
  const [snapshot, setSnapshot] = useState<string | undefined>(undefined);
  const { data, isError } = useQuery({
    queryKey: [...JAMFORELSE_NYCKEL, snapshot ?? ""],
    queryFn: () => jamforelseApi.hamta(snapshot),
    // Följ en körning som pågår; annars räcker en läsning.
    refetchInterval: (q) => (q.state.data?.run?.running ? 5000 : false),
  });

  return (
    <section aria-label="Jämförelse">
      <Rubrik>Jämförelse</Rubrik>
      {isError ? (
        <VyBanner ton="fel" text="Jämförelsen kunde inte läsas." />
      ) : !data ? (
        <VyRadSkelett />
      ) : !data.snapshot ? (
        <div className="text-[13px] leading-[1.55] text-bok-text-svag">
          Det finns ingen ögonblicksbild att jämföra modellerna på. Den fryses på servern med{" "}
          <span className="bok-mono">scripts/model_eval.py freeze</span>, och facit granskas för hand (se
          docs/modellutvardering.md).
        </div>
      ) : (
        <>
          <KorningsBanner run={data.run} />
          <Huvud snap={data.snapshot} snapshots={data.snapshots} valt={snapshot} setValt={setSnapshot} />
          <Resultat snap={data.snapshot} status={status} />
          <NyKorning
            snap={data.snapshot}
            status={status}
            senaste={data.snapshots[0] === data.snapshot.name}
            pagar={!!data.run?.running}
          />
        </>
      )}
    </section>
  );
}

function KorningsBanner({ run }: { run: Jamforelsekorning | null }) {
  if (!run) return null;
  const vilka = run.models.map(kortNamn).join(", ");
  let banner: { ton: "neutral" | "fel" | "klart"; text: string };
  if (run.running) {
    banner = {
      ton: "neutral",
      text: `Jämförelsen pågår för ${vilka}: ${run.done} av ${run.total} körningar klara. Startad av ${run.started_by}.`,
    };
  } else if (run.failed) {
    const rad = (run.log_tail ?? "").trim().split("\n").pop();
    banner = { ton: "fel", text: `Jämförelsen för ${vilka} avbröts${rad ? `: ${rad}` : "."}` };
  } else {
    banner = { ton: "klart", text: `Jämförelsen för ${vilka} är klar: ${run.done} av ${run.total} körningar.` };
  }
  return (
    <div className="pb-3">
      <VyBanner ton={banner.ton} text={banner.text} />
    </div>
  );
}

function Huvud({
  snap,
  snapshots,
  valt,
  setValt,
}: {
  snap: Ogonblicksbild;
  snapshots: string[];
  valt: string | undefined;
  setValt: (v: string | undefined) => void;
}) {
  const verifierade = snap.cases.filter((c) => c.verified).length;
  return (
    <div className="flex flex-wrap items-end gap-3 pb-2">
      {snapshots.length > 1 && (
        <div className="w-[180px]">
          <Falt etikett="Ögonblicksbild">
            <select
              className={FALT}
              value={valt ?? snapshots[0]}
              onChange={(e) => setValt(e.target.value === snapshots[0] ? undefined : e.target.value)}
            >
              {snapshots.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </Falt>
        </div>
      )}
      <div className="bok-mono pb-[7px] text-[12px] text-bok-meta">
        {snapshots.length > 1 ? "" : `ögonblicksbild ${snap.name} · `}
        {snap.cases.length} fall, {verifierade} med granskat facit
        {snap.instructions_version != null && ` · instruktioner v${snap.instructions_version}`}
      </div>
    </div>
  );
}

function Resultat({ snap, status }: { snap: Ogonblicksbild; status: Modellstatus }) {
  const [perFall, setPerFall] = useState(false);
  if (!snap.models.length) {
    return <div className="text-[13px] text-bok-text-svag">Ingen modell har körts på den här ögonblicksbilden än.</div>;
  }
  const valbara = new Set(status.options.map((o) => o.model));
  return (
    <>
      <div className="-mx-2 overflow-x-auto">
        <table className="bok-tal w-full min-w-[620px] border-collapse text-[13px] leading-[1.45]">
          <thead className="bok-mono text-[11px]">
            <tr>
              <th className={RUBRIKCELL}>Modell</th>
              <th className={`${RUBRIKCELL} text-right`} title="Samma konton, belopp och datum som facit">
                Rätt
              </th>
              <th className={`${RUBRIKCELL} text-right`} title="Rätt rader men annat datum, eller rätt konton men andra belopp">
                Nästan
              </th>
              <th className={`${RUBRIKCELL} text-right`} title="Bokfört på andra konton: den skadliga sortens fel">
                Fel
              </th>
              <th className={`${RUBRIKCELL} text-right`} title="Avstod eller föreslog inget">
                Avstod
              </th>
              <th className={`${RUBRIKCELL} text-right`} title="Körningen slutade med ett fel">
                Avbrutna
              </th>
              <th className={`${RUBRIKCELL} text-right`}>s/fall</th>
              <th className={`${RUBRIKCELL} text-right`}>öre/fall</th>
            </tr>
          </thead>
          <tbody>
            {snap.models.map((m) => (
              <tr key={m.model} data-testid="jamforelserad">
                <td className={CELL}>
                  <span className="text-bok-text">{kortNamn(m.model)}</span>
                  {m.model === status.model && <span className="bok-mono pl-2 text-[11px] text-bok-klart">vald</span>}
                  {!valbara.has(m.model) && <span className="bok-mono pl-2 text-[11px] text-bok-meta">inte i listan</span>}
                  <div className="bok-mono text-[11px] text-bok-meta">{m.model.split("/")[0]}</div>
                </td>
                <td className={`${TAL} text-bok-text`}>
                  {m.counts.correct} av {snap.cases.length}
                </td>
                <td className={`${TAL} text-bok-text-2`}>
                  {m.counts.right_rows_wrong_date + m.counts.right_accounts_wrong_amounts}
                </td>
                <td className={`${TAL} ${m.counts.wrong ? "text-bok-fel" : "text-bok-text-2"}`}>{m.counts.wrong}</td>
                <td className={`${TAL} text-bok-text-2`}>{m.counts.no_booking}</td>
                <td className={`${TAL} ${m.counts.error ? "text-bok-vantar" : "text-bok-text-2"}`}>{m.counts.error}</td>
                <td className={`${TAL} text-bok-text-2`}>{Math.round(m.seconds_per_case)}</td>
                <td className={`${TAL} text-bok-text-2`}>{Math.round(m.cost_ore_per_case)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="pt-2">
        <button
          type="button"
          className="bok-mono text-[12px] text-bok-lank hover:underline"
          aria-expanded={perFall}
          onClick={() => setPerFall(!perFall)}
        >
          {perFall ? "Dölj fallen" : "Visa per fall"}
        </button>
      </div>
      {perFall && <PerFall snap={snap} />}
    </>
  );
}

function PerFall({ snap }: { snap: Ogonblicksbild }) {
  return (
    <div className="-mx-2 overflow-x-auto pt-2">
      <table className="w-full border-collapse text-[12px] leading-[1.4]">
        <thead className="bok-mono text-[11px]">
          <tr>
            <th className={RUBRIKCELL}>Fall</th>
            <th className={RUBRIKCELL}>Underlag</th>
            {snap.models.map((m) => (
              <th key={m.model} className={`${RUBRIKCELL} text-center`}>
                {kortNamn(m.model)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {snap.cases.map((c) => (
            <tr key={c.id}>
              <td className={`${CELL} bok-mono whitespace-nowrap`}>
                {c.id}
                {!c.verified && <span title="Facit är inte granskat"> *</span>}
              </td>
              <td className={`${CELL} max-w-[220px] truncate text-bok-text-2`} title={c.filename}>
                {c.filename}
              </td>
              {snap.models.map((m) => {
                const v = m.verdicts[c.id];
                return (
                  <td key={m.model} className={`${CELL} bok-mono text-center`}>
                    {v ? UTFALL_TECKEN[v] : ""}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <div className="bok-mono pt-2 text-[11px] text-bok-meta">
        ✓ rätt · ≈d rätt rader, annat datum · ≈b rätt konton, andra belopp · ✗ fel konton · – avstod · E avbruten · *
        facit inte granskat
      </div>
    </div>
  );
}

function NyKorning({
  snap,
  status,
  senaste,
  pagar,
}: {
  snap: Ogonblicksbild;
  status: Modellstatus;
  senaste: boolean;
  pagar: boolean;
}) {
  const queryClient = useQueryClient();
  const [valda, setValda] = useState<string[]>([]);
  const [omKor, setOmKor] = useState(false);
  const [fel, setFel] = useState<string | null>(null);

  const valdaVal = status.options.filter((o) => valda.includes(o.model));
  const korningar = valdaVal.reduce((n, o) => n + kvarAttKora(snap, o.model, omKor), 0);
  const kostnad = valdaVal.reduce((n, o) => n + uppskattadKostnad(snap, o, kvarAttKora(snap, o.model, omKor)), 0);

  const starta = useMutation({
    mutationFn: jamforelseApi.starta,
    onMutate: () => setFel(null),
    onSuccess: () => {
      setValda([]);
      void queryClient.invalidateQueries({ queryKey: JAMFORELSE_NYCKEL });
    },
    onError: (e) => setFel(felText(e, "Jämförelsen kunde inte startas.")),
  });

  const vaxla = (model: string) =>
    setValda((v) => (v.includes(model) ? v.filter((m) => m !== model) : [...v, model]));

  return (
    <form
      className="flex flex-col"
      onSubmit={(e) => {
        e.preventDefault();
        starta.mutate({ models: valda, snapshot: snap.name, force: omKor });
      }}
    >
      <Rubrik>Kör en ny jämförelse</Rubrik>
      {!senaste && (
        <div className="pb-2 text-[13px] text-bok-text-svag">
          Körningen görs på den valda ögonblicksbilden {snap.name}, inte den senaste.
        </div>
      )}
      <div className="grid grid-cols-1 gap-x-6 gap-y-3 sm:grid-cols-2">
        {leverantorer(status.options).map((l) => (
          <fieldset key={l.key} className="m-0 min-w-0 border-0 p-0">
            <legend className="pb-1 text-[13px] text-bok-text-2">{l.etikett}</legend>
            <div className="flex flex-col gap-[3px]">
              {modellerFor(status.options, l.key).map((o) => {
                const kvar = kvarAttKora(snap, o.model, omKor);
                return (
                  <label key={o.model} className="flex items-baseline gap-2 text-[13px]">
                    <input
                      type="checkbox"
                      checked={valda.includes(o.model)}
                      disabled={!o.key_configured || pagar}
                      onChange={() => vaxla(o.model)}
                    />
                    <span className={o.key_configured ? "text-bok-text" : "text-bok-meta"}>{o.name}</span>
                    <span className="bok-mono text-[11px] text-bok-meta">
                      {!o.key_configured
                        ? "nyckel saknas"
                        : kvar === 0
                          ? "körd"
                          : kronorUngefar(uppskattadKostnad(snap, o, kvar))}
                    </span>
                  </label>
                );
              })}
            </div>
          </fieldset>
        ))}
      </div>
      <label className="flex items-center gap-2 pt-3 text-[13px] text-bok-text-2">
        <input type="checkbox" checked={omKor} onChange={(e) => setOmKor(e.target.checked)} disabled={pagar} />
        Kör om fall som redan har ett resultat
      </label>
      {fel && (
        <div className="mt-[14px]">
          <VyBanner ton="fel" text={fel} />
        </div>
      )}
      <div className="flex items-center gap-3 pt-4">
        <Knapp disabled={pagar || !valda.length || korningar === 0 || starta.isPending}>
          {starta.isPending ? "Startar…" : "Starta jämförelsen"}
        </Knapp>
        {valda.length > 0 && (
          <span className="bok-mono text-[12px] text-bok-meta">
            {korningar} körningar · {kronorUngefar(kostnad)}
          </span>
        )}
      </div>
      <div className="pt-3 text-[13px] leading-[1.55] text-bok-text-svag [text-wrap:pretty]">
        Varje modell bokför ögonblicksbildens underlag på en kopia av böckerna, och resultatet jämförs med facit.
        Böckerna rörs inte. Kostnaden är en uppskattning och räknas inte in i agentens dagsbudget.
      </div>
    </form>
  );
}
