import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ModellVy } from "@/components/skal/ModellVy";
import {
  type Jamforelse,
  type Modellstatus,
  type Modellval,
  type Ogonblicksbild,
  andringText,
  kronorUngefar,
  kvarAttKora,
  leverantorer,
  listaText,
  modellStatus,
  modellerFor,
  prisText,
  uppskattadKostnad,
  valVarning,
} from "@/lib/skal/modell";
import { allaVyer } from "@/lib/skal/vyer";

/** Modell och leverantör väljs i frontend, inte i miljön. Servern äger valet. */

const get = vi.fn();
const put = vi.fn();
const post = vi.fn();
vi.mock("@/lib/api", () => ({
  default: {
    get: (...a: unknown[]) => get(...a),
    put: (...a: unknown[]) => put(...a),
    post: (...a: unknown[]) => post(...a),
  },
}));

const val = (over: Partial<Modellval> = {}): Modellval => ({
  model: "opencode-go/glm-5.3",
  name: "glm-5.3",
  provider: "opencode-go",
  provider_label: "OpenCode Go (abonnemang)",
  protocol: "chat",
  input_ore_per_million_tokens: 1400,
  output_ore_per_million_tokens: 4400,
  key_configured: true,
  ...over,
});

const sonnet = val({
  model: "opencode/claude-sonnet-5",
  name: "claude-sonnet-5",
  provider: "opencode",
  provider_label: "OpenCode Zen (betalar per token)",
  protocol: "messages",
  input_ore_per_million_tokens: 2000,
  output_ore_per_million_tokens: 10000,
});

const status = (over: Partial<Modellstatus> = {}): Modellstatus => ({
  catalog: { source: "builtin", refreshed_at: null, refreshed_by: null },
  model: "opencode-go/glm-5.3",
  source: "chosen",
  retired_model: null,
  set_by: "stefan",
  set_at: "2026-12-14T10:00:00",
  runtime_enabled: true,
  options: [sonnet, val(), val({ model: "opencode-go/kimi-k3", name: "kimi-k3" })],
  ...over,
});

const ogonblick = (over: Partial<Ogonblicksbild> = {}): Ogonblicksbild => ({
  name: "2026-10-06",
  frozen_at: "2026-10-06T10:00:00",
  repo_commit: "abc123",
  instructions_version: 5,
  cases: [
    { id: "A-1", filename: "Telia.pdf", verified: true },
    { id: "A-2", filename: "Lysa.pdf", verified: false },
  ],
  models: [
    {
      model: "opencode-go/glm-5.3",
      runs: 2,
      counts: {
        correct: 1,
        right_rows_wrong_date: 0,
        right_accounts_wrong_amounts: 0,
        wrong: 0,
        no_booking: 0,
        error: 1,
      },
      seconds_per_case: 12.4,
      input_tokens_per_case: 20000,
      output_tokens_per_case: 1000,
      reasoning_tokens_per_case: 0,
      cost_ore_per_case: 40,
      gateway_cost_ore_per_case: 30,
      verdicts: { "A-1": "correct", "A-2": "error" },
    },
  ],
  input_tokens_per_case: 100_000,
  output_tokens_per_case: 10_000,
  ...over,
});

const jamforelse = (over: Partial<Jamforelse> = {}): Jamforelse => ({
  snapshots: ["2026-10-06"],
  snapshot: ogonblick(),
  run: null,
  ...over,
});

/** Svarar på vyns två läsningar: modellvalet och jämförelsen. */
function svara(s: Modellstatus, j: Jamforelse = jamforelse()) {
  get.mockImplementation((url: string) =>
    Promise.resolve({ data: url === "/api/v1/agent/model-eval" ? j : s }),
  );
}

beforeEach(() => {
  get.mockReset();
  put.mockReset();
  post.mockReset();
});

describe("kartan", () => {
  it("är en vy under Inställningar", () => {
    expect(allaVyer().find((v) => v.key === "installningar.modell")).toMatchObject({
      sida: "installningar",
      slug: "modell",
    });
  });
});

describe("hjälparna", () => {
  it("grupperar modellerna per leverantör", () => {
    const s = status();
    expect(leverantorer(s.options).map((l) => l.key)).toEqual(["opencode", "opencode-go"]);
    expect(modellerFor(s.options, "opencode-go").map((o) => o.name)).toEqual(["glm-5.3", "kimi-k3"]);
  });

  it("skriver priset i kronor per miljon tokens", () => {
    expect(prisText(sonnet)).toBe("in 20 kr · ut 100 kr per miljon tokens");
    expect(prisText(val({ input_ore_per_million_tokens: 150, output_ore_per_million_tokens: 470 }))).toBe(
      "in 1,50 kr · ut 4,70 kr per miljon tokens",
    );
  });

  it("varnar när leverantörens nyckel saknas", () => {
    expect(valVarning(val({ key_configured: false }))).toMatch(/nyckel/);
    expect(valVarning(val())).toBeNull();
  });

  it("statusraden säger vilken modell som är vald", () => {
    expect(modellStatus(status(), false).text).toBe("glm-5.3");
    expect(modellStatus(undefined, true).lage).toBe("fel");
  });

  it("säger var modellistan kommer ifrån och vad en uppdatering ändrade", () => {
    expect(listaText(status().catalog)).toMatch(/inbyggda listan/);
    expect(
      listaText({ source: "https://models.dev/api.json", refreshed_at: "2026-12-15T11:00:00", refreshed_by: "stefan" }),
    ).toMatch(/av stefan\.$/);
    expect(
      andringText({
        models: 52,
        added: ["opencode-go/glm-5.4"],
        removed: ["opencode-go/hy3", "opencode-go/longcat-2.0"],
        repriced: [],
        fallback_missing: false,
      }),
    ).toBe("Listan har 52 modeller: 1 nya (glm-5.4), 2 borttagna (hy3, longcat-2.0).");
    expect(andringText({ models: 3, added: [], removed: [], repriced: [], fallback_missing: true })).toMatch(
      /oförändrad.*reservmodell/,
    );
  });

  it("räknar körningar som återstår och uppskattar kostnaden", () => {
    const snap = ogonblick();
    // glm har ett klart fall; felet körs om.
    expect(kvarAttKora(snap, "opencode-go/glm-5.3", false)).toBe(1);
    expect(kvarAttKora(snap, "opencode-go/glm-5.3", true)).toBe(2);
    expect(kvarAttKora(snap, "opencode/claude-sonnet-5", false)).toBe(2);
    // Körd förut: modellens egen snittkostnad.
    expect(uppskattadKostnad(snap, val(), 1)).toBe(40);
    // Aldrig körd: snittokens gånger priset (100k in à 20 kr, 10k ut à 100 kr per miljon).
    expect(uppskattadKostnad(snap, sonnet, 2)).toBe(2 * (200 + 100));
    expect(kronorUngefar(50)).toBe("under 1 kr");
    expect(kronorUngefar(640)).toBe("ca 6 kr");
  });

  it("statusraden ber om ett nytt val när den sparade modellen är pensionerad", () => {
    const s = status({ source: "retired", retired_model: "opencode/borta" });
    expect(modellStatus(s, false)).toEqual({ text: "välj en ny modell", lage: "fel" });
  });
});

describe("vyn", () => {
  const visa = () =>
    render(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <ModellVy titel="Modell" variant="desktop" />
      </QueryClientProvider>,
    );

  it("visar vald leverantör och modell med pris", async () => {
    get.mockResolvedValue({ data: status() });
    visa();
    expect(await screen.findByRole("combobox", { name: /^Modell/ })).toHaveValue("opencode-go/glm-5.3");
    expect(screen.getByLabelText("Leverantör")).toHaveValue("opencode-go");
    expect(get).toHaveBeenCalledWith("/api/v1/agent/model");
    expect(screen.getByText(/in 14 kr · ut 44 kr/)).toBeInTheDocument();
  });

  it("byter leverantör och sparar valet till servern", async () => {
    get.mockResolvedValue({ data: status() });
    put.mockResolvedValue({ data: status({ model: "opencode/claude-sonnet-5" }) });
    const user = userEvent.setup();
    visa();

    await user.selectOptions(await screen.findByLabelText("Leverantör"), "opencode");
    // Modellen följer med till leverantörens första.
    expect(screen.getByRole("combobox", { name: /^Modell/ })).toHaveValue("opencode/claude-sonnet-5");
    await user.click(screen.getByRole("button", { name: "Spara" }));

    await waitFor(() =>
      expect(put).toHaveBeenCalledWith("/api/v1/agent/model", { model: "opencode/claude-sonnet-5" }),
    );
    expect(await screen.findByText("sparat")).toBeInTheDocument();
  });

  it("kan inte spara förrän något ändrats", async () => {
    get.mockResolvedValue({ data: status() });
    visa();
    expect(await screen.findByRole("button", { name: "Spara" })).toBeDisabled();
  });

  it("varnar för saknad nyckel, avstängd agent och reservmodell", async () => {
    get.mockResolvedValue({
      data: status({
        source: "default",
        set_by: null,
        runtime_enabled: false,
        options: [sonnet, val({ key_configured: false })],
      }),
    });
    visa();
    expect(await screen.findByText(/nyckel är inte satt/)).toBeInTheDocument();
    expect(screen.getByText(/avstängd i servern/)).toBeInTheDocument();
    expect(screen.getByText(/Ingen modell är vald än/)).toBeInTheDocument();
  });

  it("säger att den sparade modellen är borta och låter spara reservmodellen", async () => {
    get.mockResolvedValue({ data: status({ source: "retired", retired_model: "opencode/borta" }) });
    visa();
    expect(await screen.findByText(/opencode\/borta finns inte längre/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Spara" })).toBeEnabled();
  });

  it("uppdaterar modellistan och säger vad som ändrades", async () => {
    svara(status());
    post.mockResolvedValue({
      data: {
        ...status({
          catalog: { source: "https://models.dev/api.json", refreshed_at: "2026-12-15T11:00:00", refreshed_by: "stefan" },
        }),
        changes: { models: 3, added: ["opencode-go/kimi-k3"], removed: [], repriced: [], fallback_missing: false },
      },
    });
    const user = userEvent.setup();
    visa();
    expect(await screen.findByText(/inbyggda listan/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Uppdatera modellistan" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/v1/agent/models/refresh"));
    expect(await screen.findByText(/1 nya \(kimi-k3\)/)).toBeInTheDocument();
    expect(screen.getByText(/av stefan\./)).toBeInTheDocument();
  });

  it("visar jämförelsen och startar en ny körning med de valda modellerna", async () => {
    svara(status());
    post.mockResolvedValue({ data: {} });
    const user = userEvent.setup();
    visa();
    const rad = await screen.findByTestId("jamforelserad");
    expect(rad).toHaveTextContent("glm-5.3");
    expect(rad).toHaveTextContent("vald");
    expect(rad).toHaveTextContent("1 av 2");
    expect(get).toHaveBeenCalledWith("/api/v1/agent/model-eval", { params: undefined });

    const knapp = screen.getByRole("button", { name: "Starta jämförelsen" });
    expect(knapp).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: /claude-sonnet-5/ }));
    expect(screen.getByText(/2 körningar · ca 6 kr/)).toBeInTheDocument();
    await user.click(knapp);
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith("/api/v1/agent/model-eval/runs", {
        models: ["opencode/claude-sonnet-5"],
        snapshot: "2026-10-06",
        force: false,
      }),
    );
  });

  it("visar per fall på begäran", async () => {
    svara(status());
    const user = userEvent.setup();
    visa();
    await user.click(await screen.findByRole("button", { name: "Visa per fall" }));
    expect(screen.getByText("Lysa.pdf")).toBeInTheDocument();
    expect(screen.getByText("E")).toBeInTheDocument();
  });

  it("följer en körning som pågår och låser valen under tiden", async () => {
    svara(
      status(),
      jamforelse({
        run: {
          id: "r1",
          snapshot: "2026-10-06",
          models: ["opencode/claude-sonnet-5"],
          started_by: "stefan",
          started_at: "2026-12-15T11:00:00",
          finished_at: null,
          running: true,
          failed: false,
          log_tail: null,
          done: 1,
          total: 2,
        },
      }),
    );
    visa();
    expect(await screen.findByText(/pågår för claude-sonnet-5: 1 av 2/)).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: /claude-sonnet-5/ })).toBeDisabled();
  });

  it("säger hur en ögonblicksbild skapas när det inte finns någon", async () => {
    svara(status(), { snapshots: [], snapshot: null, run: null });
    visa();
    expect(await screen.findByText(/ingen ögonblicksbild/)).toBeInTheDocument();
  });
});
