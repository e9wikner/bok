import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { ModellVy } from "@/components/skal/ModellVy";
import {
  type Modellstatus,
  type Modellval,
  leverantorer,
  modellStatus,
  modellerFor,
  prisText,
  valVarning,
} from "@/lib/skal/modell";
import { allaVyer } from "@/lib/skal/vyer";

/** Modell och leverantör väljs i frontend, inte i miljön. Servern äger valet. */

const get = vi.fn();
const put = vi.fn();
vi.mock("@/lib/api", () => ({
  default: {
    get: (...a: unknown[]) => get(...a),
    put: (...a: unknown[]) => put(...a),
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
  model: "opencode-go/glm-5.3",
  source: "chosen",
  retired_model: null,
  set_by: "stefan",
  set_at: "2026-12-14T10:00:00",
  runtime_enabled: true,
  options: [sonnet, val(), val({ model: "opencode-go/kimi-k3", name: "kimi-k3" })],
  ...over,
});

beforeEach(() => {
  get.mockReset();
  put.mockReset();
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
});
