import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AgentKostnadVy } from "@/components/skal/AgentKostnadVy";
import {
  type Manad,
  agentkostnadStatus,
  andelText,
  kronor,
  manadText,
  modellText,
  perUnderlagText,
  rattadeText,
} from "@/lib/skal/agentkostnad";
import { formatBelopp } from "@/lib/skal/format";
import { allaVyer } from "@/lib/skal/vyer";

/** Agentens kostnad och träffsäkerhet per månad (#79). Servern räknar; vyn visar. */

const get = vi.fn();
vi.mock("@/lib/api", () => ({
  default: { get: (...a: unknown[]) => get(...a) },
}));

const manad = (over: Partial<Manad> = {}): Manad => ({
  month: "2026-11",
  cost_ore: 1701,
  pass_cost_ore: 1201,
  thread_cost_ore: 500,
  passes: 2,
  thread_turns: 1,
  source_cost_ore: 1201,
  statement_cost_ore: 0,
  statement_sessions: 0,
  sources: 4,
  cost_per_source_ore: 300,
  cost_per_source_estimated: false,
  posted_without_human: 2,
  linked: 0,
  abstained: 1,
  card: 1,
  other: 0,
  posted_without_human_share: 0.5,
  linked_share: 0,
  abstained_share: 0.25,
  card_share: 0.25,
  agent_vouchers: 2,
  corrected_vouchers: 1,
  models: [
    {
      model: "claude-x",
      kind: "pass",
      runs: 2,
      cost_ore: 1201,
      input_tokens: 0,
      output_tokens: 0,
      cache_read_tokens: 0,
    },
  ],
  ...over,
});

beforeEach(() => {
  get.mockReset();
});

describe("kartan", () => {
  it("är en vy under Inställningar som chattar i Verifikationers tråd", () => {
    const vy = allaVyer().find((v) => v.key === "installningar.agent");
    expect(vy).toMatchObject({
      sida: "installningar",
      slug: "agent",
      trad: "bocker.verifikationer",
    });
  });
});

describe("texterna", () => {
  it("visar ören i kronor med örena kvar", () => {
    expect(kronor(1701)).toBe(`${formatBelopp(1701)} kr`);
  });

  it("namnger månaden", () => {
    expect(manadText("2026-11")).toBe("november 2026");
  });

  it("visar andel och antal, och ett streck utan underlag", () => {
    expect(andelText(1, 0.25, 4)).toBe("25 % (1 av 4)");
    expect(andelText(0, null, 0)).toBe("–");
  });

  it("kostnad per underlag, med ≈ när den är uppskattad", () => {
    expect(perUnderlagText(manad())).toBe(`${kronor(300)} (4 underlag)`);
    expect(perUnderlagText(manad({ cost_per_source_estimated: true }))).toBe(
      `≈ ${kronor(300)} (4 underlag)`,
    );
    expect(
      perUnderlagText(manad({ cost_per_source_ore: null, sources: 0 })),
    ).toBe("–");
  });

  it("räknar rättade av agentens verifikationer", () => {
    expect(rattadeText(manad())).toBe("1 av 2");
    expect(
      rattadeText(manad({ agent_vouchers: 0, corrected_vouchers: 0 })),
    ).toBe("inga verifikationer");
  });

  it("skriver modellen med antal pass och kostnad", () => {
    expect(modellText(manad().models[0])).toBe(
      `claude-x · 2 pass · ${kronor(1201)}`,
    );
    expect(modellText({ ...manad().models[0], kind: "thread", runs: 3 })).toBe(
      `claude-x · 3 trådsvar · ${kronor(1201)}`,
    );
  });

  it("status: månadens kostnad, inga körningar, fel", () => {
    expect(
      agentkostnadStatus([manad()], false, new Date(2026, 10, 14)).text,
    ).toBe(`${kronor(1701)} denna månad`);
    expect(
      agentkostnadStatus([manad()], false, new Date(2026, 11, 1)).text,
    ).toBe(`${kronor(0)} denna månad`);
    expect(agentkostnadStatus([], false).lage).toBe("tomt");
    expect(agentkostnadStatus(undefined, true).lage).toBe("fel");
  });
});

describe("vyn", () => {
  const visa = () =>
    render(
      <QueryClientProvider
        client={
          new QueryClient({ defaultOptions: { queries: { retry: false } } })
        }
      >
        <AgentKostnadVy titel="Agentens kostnad" variant="desktop" />
      </QueryClientProvider>,
    );

  it("visar serverns siffror per månad, nyast först", async () => {
    get.mockResolvedValue({
      data: {
        months: [
          manad(),
          manad({
            month: "2026-10",
            other: 2,
            sources: 8,
            linked: 3,
            linked_share: 0.375,
            statement_sessions: 3,
            statement_cost_ore: 900,
          }),
        ],
      },
    });
    visa();

    const manader = await screen.findAllByTestId("agentmanad");
    expect(get).toHaveBeenCalledWith("/api/v1/agent/stats");
    expect(manader.map((m) => m.getAttribute("aria-label"))).toEqual([
      "november 2026",
      "oktober 2026",
    ]);

    const nov = within(manader[0]);
    expect(nov.getByText("50 % (2 av 4)")).toBeInTheDocument();
    expect(nov.getByText(`${kronor(300)} (4 underlag)`)).toBeInTheDocument();
    expect(nov.getByText("1 av 2")).toBeInTheDocument();
    expect(nov.queryByText("Utan utfall")).toBeNull();
    expect(nov.queryByText("Kontoutdragsrader")).toBeNull();
    expect(within(manader[1]).getByText("38 % (3 av 8)")).toBeInTheDocument();
    expect(within(manader[1]).getByText("Utan utfall")).toBeInTheDocument();
    expect(
      within(manader[1]).getByText(`${kronor(900)} (3 st)`),
    ).toBeInTheDocument();
  });

  it("säger till när agenten inte har körts", async () => {
    get.mockResolvedValue({ data: { months: [] } });
    visa();
    expect(
      await screen.findByText("Agenten har inte körts än."),
    ).toBeInTheDocument();
  });
});
