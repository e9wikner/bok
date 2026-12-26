import { describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { SidVaeljare } from "@/components/skal/SidVaeljare";

const meta = {
  bocker: { waiting: true, meta: "1 väntar på dig" },
  betala: { waiting: false, meta: "Inget väntar" },
  bokslut: { waiting: false, meta: "Inget väntar" },
};

describe("SidVaeljare (testfall 10)", () => {
  it("fäller ut de fem sidorna i ordning, med vyerna under", async () => {
    const user = userEvent.setup();
    render(<SidVaeljare aktiv="bocker" aktivVy="bocker.verifikationer" metaPerSida={meta} onValj={vi.fn()} onValjVy={vi.fn()} variant="desktop" />);

    await user.click(screen.getByRole("button", { name: "Välj sida" }));
    const sidor = screen.getAllByRole("group");
    expect(sidor.map((s) => s.getAttribute("aria-label"))).toEqual([
      "Bokföring",
      "Fakturor och löner",
      "Bokslut",
      "Agenten",
      "Inställningar",
    ]);
    const agenten = within(sidor[3]).getAllByRole("menuitem");
    expect(agenten.map((r) => r.textContent)).toEqual(["Agenten", "Instruktioner", "Modell", "Kostnad"]);
  });

  it("väljer en vy på en annan sida med ett tryck, och stänger listan", async () => {
    const user = userEvent.setup();
    const onValjVy = vi.fn();
    render(
      <SidVaeljare
        aktiv="bocker"
        aktivVy="bocker.verifikationer"
        metaPerSida={meta}
        antalPerVy={{ "bocker.verifikationer": 2 }}
        onValj={vi.fn()}
        onValjVy={onValjVy}
        variant="mobil"
      />
    );

    await user.click(screen.getByRole("button", { name: "Välj sida" }));
    expect(screen.getByRole("menuitem", { name: "Verifikationer, 2 väntar på dig" })).toHaveAttribute(
      "aria-current",
      "page"
    );
    await user.click(screen.getByRole("menuitem", { name: "Kontoplan" }));
    expect(onValjVy).toHaveBeenCalledWith("installningar.kontoplan");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("stängs med Escape", async () => {
    const user = userEvent.setup();
    render(<SidVaeljare aktiv="bocker" aktivVy="bocker.verifikationer" metaPerSida={meta} onValj={vi.fn()} onValjVy={vi.fn()} variant="desktop" />);

    await user.click(screen.getByRole("button", { name: "Välj sida" }));
    expect(screen.getByRole("menu")).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("stängs med klick utanför", async () => {
    const user = userEvent.setup();
    render(<SidVaeljare aktiv="bocker" aktivVy="bocker.verifikationer" metaPerSida={meta} onValj={vi.fn()} onValjVy={vi.fn()} variant="desktop" />);

    await user.click(screen.getByRole("button", { name: "Välj sida" }));
    await user.click(screen.getByTestId("sidvaljare-utanfor"));
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("väljer en sida och stänger listan", async () => {
    const user = userEvent.setup();
    const onValj = vi.fn();
    render(<SidVaeljare aktiv="bocker" aktivVy="bocker.verifikationer" metaPerSida={meta} onValj={onValj} onValjVy={vi.fn()} variant="desktop" />);

    await user.click(screen.getByRole("button", { name: "Välj sida" }));
    await user.click(screen.getByRole("menuitem", { name: /Bokslut/ }));
    expect(onValj).toHaveBeenCalledWith("bokslut");
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
  });

  it("knappen bär bara sidtiteln — ingen etikett, ingen metarad", () => {
    render(<SidVaeljare aktiv="bocker" aktivVy="bocker.verifikationer" metaPerSida={meta} onValj={vi.fn()} onValjVy={vi.fn()} variant="desktop" />);
    const knapp = screen.getByRole("button", { name: "Välj sida" });
    expect(knapp.textContent).toContain("Bokföring");
    expect(knapp.textContent).not.toContain("Sida");
    expect(knapp.textContent).not.toContain("1 väntar på dig");
  });

  it("visar väntar-pricken bara när något väntar på den aktiva sidan", () => {
    const { rerender } = render(
      <SidVaeljare aktiv="bocker" aktivVy="bocker.verifikationer" metaPerSida={meta} onValj={vi.fn()} onValjVy={vi.fn()} variant="desktop" />
    );
    expect(screen.getByTestId("sidvaljare-vantar")).toBeInTheDocument();

    rerender(<SidVaeljare aktiv="bokslut" aktivVy="bokslut.rapporter" metaPerSida={meta} onValj={vi.fn()} onValjVy={vi.fn()} variant="desktop" />);
    expect(screen.queryByTestId("sidvaljare-vantar")).not.toBeInTheDocument();
  });

  it("bär sidornas metarader i listan, i väntar-färg när något väntar", async () => {
    const user = userEvent.setup();
    render(<SidVaeljare aktiv="bocker" aktivVy="bocker.verifikationer" metaPerSida={meta} onValj={vi.fn()} onValjVy={vi.fn()} variant="desktop" />);

    await user.click(screen.getByRole("button", { name: "Välj sida" }));
    const rad = screen.getByRole("menuitem", { name: /Bokföring/ });
    expect(rad.textContent).toContain("1 väntar på dig");
    expect(rad.querySelector(".text-bok-vantar-meta")).not.toBeNull();
  });

  it("har en träffyta på minst 44 px", () => {
    render(<SidVaeljare aktiv="bocker" aktivVy="bocker.verifikationer" metaPerSida={meta} onValj={vi.fn()} onValjVy={vi.fn()} variant="desktop" />);
    expect(screen.getByRole("button", { name: "Välj sida" }).className).toContain("min-h-[44px]");
  });
});
