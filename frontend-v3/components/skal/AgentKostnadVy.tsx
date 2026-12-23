"use client";

import { useQuery } from "@tanstack/react-query";
import { VyBanner } from "@/components/skal/VyBanner";
import { VyHeaderStatus } from "@/components/skal/VyHeaderStatus";
import { VyRadSkelett } from "@/components/skal/VyRad";
import { lageFarg } from "@/lib/skal/lage";
import {
  AGENTKOSTNAD_NYCKEL,
  type Manad,
  agentkostnadApi,
  agentkostnadStatus,
  andelText,
  kronor,
  manadText,
  modellText,
  perUnderlagText,
  rattadeText,
} from "@/lib/skal/agentkostnad";

/**
 * Agentens kostnad (`installningar.agent`): vad agenten kostar och hur ofta den
 * har rätt, månad för månad, nyast först. Bara läsning; servern räknar
 * siffrorna. Ingen egen tråd — den chattar i Verifikationers.
 */
export function AgentKostnadVy({
  titel,
  variant,
}: {
  titel: string;
  variant: "desktop" | "mobil";
}) {
  const { data, isError } = useQuery({
    queryKey: AGENTKOSTNAD_NYCKEL,
    queryFn: agentkostnadApi.manader,
    staleTime: 60 * 1000,
  });
  const status = agentkostnadStatus(data, isError);
  const pad = variant === "desktop" ? "px-6" : "px-[18px]";

  return (
    <div
      className={
        variant === "desktop"
          ? "flex min-h-0 flex-col bg-bok-yta"
          : "bok-dold-skroll flex min-h-0 flex-1 flex-col overflow-auto"
      }
    >
      <VyHeaderStatus
        titel={titel}
        status={status.text}
        fg={lageFarg(status.lage)}
        variant={variant}
      />

      <div
        className={
          variant === "desktop"
            ? `bok-dold-skroll flex min-h-0 flex-1 flex-col overflow-auto pb-[136px] pt-1 ${pad}`
            : `flex flex-col bok-mobil-botten ${pad}`
        }
      >
        {isError ? (
          <div className="mt-[14px]">
            <VyBanner
              ton="fel"
              text="Agentens kostnad kunde inte läsas. Ladda om sidan."
            />
          </div>
        ) : !data ? (
          <div className="pt-5">
            <VyRadSkelett />
          </div>
        ) : data.length === 0 ? (
          <div className="bok-mono pt-5 text-[12px] text-bok-meta">
            Agenten har inte körts än.
          </div>
        ) : (
          data.map((m) => <ManadSektion key={m.month} m={m} />)
        )}

        <div className="pt-5 text-[13px] leading-[1.55] text-bok-text-svag [text-wrap:pretty]">
          Kostnaden per underlag räknar inte in passets arbete med
          kontoutdragsrader. ≈ betyder att en äldre körning delades efter antal.
          Ett underlag räknas till beslutskort om en människa fick trycka, även
          om det bokfördes sedan. Rättade verifikationer är de som en
          B-verifikation har rättat, räknade i månaden agenten bokförde dem.
        </div>
      </div>
    </div>
  );
}

function ManadSektion({ m }: { m: Manad }) {
  const rader: [string, string][] = [
    [
      "Kostnad",
      `${kronor(m.cost_ore)} (pass ${kronor(m.pass_cost_ore)}, trådar ${kronor(m.thread_cost_ore)})`,
    ],
    ["Per underlag", perUnderlagText(m)],
    [
      "Bokfört utan människa",
      andelText(
        m.posted_without_human,
        m.posted_without_human_share,
        m.sources,
      ),
    ],
    [
      "Kopplat till bokförd verifikation",
      andelText(m.linked, m.linked_share, m.sources),
    ],
    ["Beslutskort", andelText(m.card, m.card_share, m.sources)],
    ["Avstått", andelText(m.abstained, m.abstained_share, m.sources)],
  ];
  if (m.statement_sessions) {
    rader.splice(2, 0, [
      "Kontoutdragsrader",
      `${kronor(m.statement_cost_ore)} (${m.statement_sessions} st)`,
    ]);
  }
  if (m.other) rader.push(["Utan utfall", String(m.other)]);
  rader.push(["Rättade senare", rattadeText(m)]);

  return (
    <section
      data-testid="agentmanad"
      aria-label={manadText(m.month)}
      className="flex flex-col"
    >
      <div className="border-b border-bok-kant pb-[6px] pt-5 text-[14px] font-medium first-letter:uppercase">
        {manadText(m.month)}
      </div>
      <dl className="flex flex-col">
        {rader.map(([etikett, varde]) => (
          <div
            key={etikett}
            className="flex items-baseline justify-between gap-4 border-b border-bok-linje-svagast py-[7px]"
          >
            <dt className="text-[14px] text-bok-text">{etikett}</dt>
            <dd className="bok-mono text-right text-[12px] text-bok-text-2">
              {varde}
            </dd>
          </div>
        ))}
        {m.models.length > 0 && (
          <div className="flex items-baseline justify-between gap-4 border-b border-bok-linje-svagast py-[7px]">
            <dt className="text-[14px] text-bok-text">Modell</dt>
            <dd className="bok-mono flex flex-col items-end text-right text-[12px] text-bok-text-2">
              {m.models.map((r) => (
                <span key={`${r.kind}-${r.model}`}>{modellText(r)}</span>
              ))}
            </dd>
          </div>
        )}
      </dl>
    </section>
  );
}
