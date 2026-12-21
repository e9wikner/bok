import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { FakturaKontext } from "@/components/skal/FakturaKontext";
import { FakturaAtgarder, FakturaRegisterLista } from "@/components/skal/FakturaRegister";
import { artikelMeta, kronorTillOre, kundMeta, kunderStatus } from "@/lib/skal/kunder";
import { allaVyer } from "@/lib/skal/vyer";

/** Kunder och artiklar i Fakturor: registren fakturorna skrivs ur. */

const get = vi.fn();
const post = vi.fn();
const put = vi.fn();
vi.mock("@/lib/api", () => ({
  default: {
    get: (...a: unknown[]) => get(...a),
    post: (...a: unknown[]) => post(...a),
    put: (...a: unknown[]) => put(...a),
  },
}));

const KUND = {
  id: "c1",
  name: "QRTECH Aktiebolag",
  org_number: "556000-0001",
  email: "faktura@qrtech.example",
  address: "Box 100",
  payment_terms_days: 30,
};
const ARTIKEL = {
  id: "a1",
  article_number: "K1",
  name: "Konsulttimme",
  unit: "h",
  unit_price: 95000,
  vat_code: "MP1",
  revenue_account: "3011",
};

function visa() {
  get.mockImplementation((url: string) =>
    Promise.resolve({ data: url === "/api/v1/customers" ? { customers: [KUND] } : { articles: [ARTIKEL] } })
  );
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <FakturaKontext>
        <FakturaAtgarder />
        <FakturaRegisterLista />
      </FakturaKontext>
    </QueryClientProvider>
  );
}

beforeEach(() => {
  get.mockReset();
  post.mockReset().mockResolvedValue({ data: {} });
  put.mockReset().mockResolvedValue({ data: {} });
});

describe("kartan", () => {
  it("Kunder och artiklar är ingen egen vy längre: de står i Fakturor", () => {
    expect(allaVyer().map((v) => v.key as string)).not.toContain("installningar.kunder");
    expect(allaVyer().find((v) => v.key === "betala.fakturering")).toBeDefined();
  });
});

describe("texterna", () => {
  it("visar kundens villkor och artikelns pris-uppgifter", () => {
    expect(kundMeta(KUND)).toBe("556000-0001 · 30 dagar · faktura@qrtech.example");
    expect(artikelMeta(ARTIKEL)).toBe("K1 · per h · moms 25 % · 3011");
    expect(kunderStatus([KUND], [ARTIKEL], false).text).toBe("1 kund · 1 artikel");
  });

  it("läser ett pris i kronor, med komma eller punkt", () => {
    expect(kronorTillOre("950")).toBe(95000);
    expect(kronorTillOre("950,50")).toBe(95050);
    expect(kronorTillOre("9 500.5")).toBe(950050);
    expect(kronorTillOre("abc")).toBeNull();
  });
});

describe("vyn", () => {
  it("listar registren och sparar en ny kund", async () => {
    visa();
    expect(await screen.findByText("QRTECH Aktiebolag")).toBeInTheDocument();
    expect(screen.getByText("Konsulttimme")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Ny kund" }));
    fireEvent.change(screen.getByLabelText("Namn"), { target: { value: "Ny Kund AB" } });
    fireEvent.change(screen.getByLabelText("Betalningsvillkor (dagar)"), { target: { value: "20" } });
    fireEvent.click(screen.getByRole("button", { name: "Spara kund" }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith("/api/v1/customers", {
        name: "Ny Kund AB",
        org_number: null,
        email: null,
        address: null,
        payment_terms_days: 20,
      })
    );
  });

  it("stoppar en artikel med ett pris som inte är ett belopp", async () => {
    visa();
    fireEvent.click(await screen.findByRole("button", { name: "Ny artikel" }));
    fireEvent.change(screen.getByLabelText("Artikelnummer"), { target: { value: "K2" } });
    fireEvent.change(screen.getByLabelText("Namn"), { target: { value: "Resa" } });
    fireEvent.change(screen.getByLabelText("Pris exkl. moms (kr)"), { target: { value: "mycket" } });
    fireEvent.click(screen.getByRole("button", { name: "Spara artikel" }));
    expect(await screen.findByText(/Priset är ett belopp/)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();
  });

  it("ändrar en kund på plats", async () => {
    visa();
    fireEvent.click(await screen.findByRole("button", { name: "Ändra QRTECH Aktiebolag" }));
    fireEvent.change(screen.getByLabelText("E-post för fakturor"), { target: { value: "ny@qrtech.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Spara kund" }));
    await waitFor(() =>
      expect(put).toHaveBeenCalledWith("/api/v1/customers/c1", {
        name: "QRTECH Aktiebolag",
        org_number: "556000-0001",
        email: "ny@qrtech.example",
        address: "Box 100",
        payment_terms_days: 30,
      })
    );
  });
});
