import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { FakturaKontext, useFakturaFormular } from "@/components/skal/FakturaKontext";
import { FakturaAtgarder } from "@/components/skal/FakturaRegister";
import { LikadanLank } from "@/components/skal/FakturaRadLankar";

/** Fältet, granskningen, `ny likadan` och det korta formuläret i Fakturor. */

const get = vi.fn();
const post = vi.fn();
vi.mock("@/lib/api", () => ({
  default: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a), put: vi.fn() },
}));

const KUND = { id: "c1", name: "Acme AB", org_number: null, email: "a@acme.example", address: null, payment_terms_days: 30 };
const ARTIKEL = { id: "a1", article_number: "K1", name: "Konsulttimme", unit: "h", unit_price: 95000, vat_code: "MP1", revenue_account: "3011" };
const UTKAST = {
  id: "d1",
  customer_id: "c1",
  customer_name: "Acme AB",
  invoice_number: "2026-4",
  invoice_date: "2026-12-02",
  due_date: "2027-01-01",
  reference: null,
  delivery_month: null,
  delivery_from: null,
  delivery_to: null,
  status: "issued",
  rows: [
    {
      article_id: "a1",
      description: "Konsulttimme",
      quantity_centi: 4200,
      unit: "h",
      unit_price: 95000,
      vat_code: "MP1",
      revenue_account: "3011",
      delivery_from: null,
      delivery_to: null,
      delivery_month: "2026-11",
      comment: null,
    },
  ],
};

function Utanfor() {
  // Som raden i listan: länken står kvar när formuläret är öppet.
  return useFakturaFormular() ? <LikadanLank draftId="d1" forsta /> : null;
}

function visa() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <FakturaKontext>
        <FakturaAtgarder />
        <Utanfor />
      </FakturaKontext>
    </QueryClientProvider>
  );
}

const falt = () => screen.getByLabelText("Vad ska faktureras?");
function skriv(text: string) {
  fireEvent.change(falt(), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Fyll i" }));
}

beforeEach(() => {
  window.localStorage.clear();
  get.mockReset().mockImplementation((url: string) => {
    if (url === "/api/v1/customers") return Promise.resolve({ data: { customers: [KUND] } });
    if (url === "/api/v1/articles") return Promise.resolve({ data: { articles: [ARTIKEL] } });
    if (url.endsWith("/next-number")) return Promise.resolve({ data: { invoice_number: "2026-5" } });
    return Promise.resolve({ data: UTKAST });
  });
  post.mockReset();
});

describe("guiden", () => {
  it("är öppen från början, går att dölja och förblir dold", () => {
    const { unmount } = visa();
    const guide = () => screen.getByRole("region", { name: "Så fakturerar du" });
    expect(within(guide()).getAllByText(/^(ny likadan|Utfärda|markera skickad|registrera betalning)$/)).toHaveLength(4);

    fireEvent.click(within(guide()).getByRole("button", { name: /Så fakturerar du/ }));
    expect(within(guide()).queryByText("markera skickad")).toBeNull();
    unmount();

    visa();
    expect(within(guide()).queryByText("markera skickad")).toBeNull();
    fireEvent.click(within(guide()).getByRole("button", { name: /Så fakturerar du/ }));
    expect(within(guide()).getByText("markera skickad")).toBeInTheDocument();
  });

  it("ger plats åt formuläret", () => {
    visa();
    fireEvent.click(screen.getByRole("button", { name: "Ny faktura" }));
    expect(screen.queryByRole("region", { name: "Så fakturerar du" })).toBeNull();
  });
});

describe("fältet", () => {
  it("visar en färdig faktura, och Utfärda sparar och utfärdar den", async () => {
    post.mockImplementation((url: string) =>
      Promise.resolve({
        data: url.endsWith("/fill")
          ? { ...UTKAST, id: undefined, invoice_number: "2026-5", notes: ["Priset är ändrat."] }
          : url.endsWith("/issue")
            ? { invoice_id: "i1", invoice_number: "2026-5", status: "issued" }
            : { ...UTKAST, id: "d9" },
      })
    );
    visa();
    skriv("Acme, 42 timmar i november");
    const granska = await screen.findByTestId("faktura-granska");
    expect(post).toHaveBeenCalledWith("/api/v1/invoice-drafts/fill", { text: "Acme, 42 timmar i november" });
    expect(granska).toHaveTextContent("Acme AB");
    expect(granska).toHaveTextContent("42 h à 950 kr");
    expect(granska).toHaveTextContent("november 2026");
    expect(screen.getByText("Priset är ändrat.")).toBeInTheDocument();
    // Inget är sparat innan trycket.
    expect(post).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "Utfärda" }));
    await waitFor(() => expect(post.mock.calls.map((c) => c[0])).toContain("/api/v1/invoice-drafts/d9/issue"));
    const sparat = post.mock.calls.find((c) => c[0] === "/api/v1/invoice-drafts")?.[1];
    expect(sparat).toMatchObject({ customer_id: "c1", invoice_number: "2026-5", rows: [{ quantity: "42", delivery_month: "2026-11" }] });
    // Tömt, så att samma mening inte blir en faktura till.
    await waitFor(() => expect(falt()).toHaveValue(""));
  });

  it("öppnar formuläret när antalet saknas", async () => {
    post.mockResolvedValue({
      data: { ...UTKAST, rows: [{ ...UTKAST.rows[0], quantity_centi: null }], notes: ["Antalet saknas."] },
    });
    visa();
    skriv("Acme i november");
    expect(await screen.findByLabelText("Antal, rad 1")).toHaveValue("");
    expect(screen.getByText("Antalet saknas.")).toBeInTheDocument();
    expect(screen.queryByTestId("faktura-granska")).not.toBeInTheDocument();
  });

  it("säger varför agenten inte svarade och behåller texten", async () => {
    post.mockRejectedValue({ response: { data: { detail: { code: "agent_disabled" } } } });
    visa();
    skriv("Acme 42 h");
    expect(await screen.findByText(/Agenten är avstängd/)).toBeInTheDocument();
    expect(falt()).toHaveValue("Acme 42 h");
  });

  it("Avbryt sparar ingenting", async () => {
    post.mockResolvedValue({ data: { ...UTKAST, notes: [] } });
    visa();
    skriv("Acme 42 h");
    fireEvent.click(await screen.findByRole("button", { name: "Avbryt" }));
    expect(falt()).toHaveValue("Acme 42 h");
    expect(post).toHaveBeenCalledTimes(1);
  });
});

describe("ny likadan", () => {
  it("fyller i en ny faktura med nästa nummer och sparar den som ny", async () => {
    post.mockResolvedValue({ data: { ...UTKAST, id: "d2" } });
    visa();
    fireEvent.click(screen.getByRole("button", { name: "ny likadan" }));
    await waitFor(() => expect(screen.getByTestId("faktura-huvud")).toHaveTextContent("Faktura 2026-5"));
    expect(screen.getByLabelText("Antal, rad 1")).toHaveValue("42");
    await screen.findByText("Acme AB", { selector: "option" });
    fireEvent.click(screen.getByRole("button", { name: "Spara utkast" }));
    await waitFor(() => expect(post).toHaveBeenCalled());
    expect(post.mock.calls[0][0]).toBe("/api/v1/invoice-drafts");
    expect(post.mock.calls[0][1]).toMatchObject({ customer_id: "c1", invoice_number: "2026-5" });
  });
});

describe("det korta formuläret", () => {
  async function ny() {
    visa();
    fireEvent.click(screen.getByRole("button", { name: "Ny faktura" }));
    await screen.findByText("Konsulttimme", { selector: "option" });
    fireEvent.change(screen.getByLabelText("Artikel, rad 1"), { target: { value: "a1" } });
  }

  it("visar artikelns uppgifter som text, med fälten bakom ändra", async () => {
    await ny();
    const rad = screen.getByTestId("faktura-formular-rad");
    expect(rad).toHaveTextContent("950 kr per h · moms 25 %");
    expect(within(rad).queryByLabelText("Pris kr, rad 1")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^Fakturanummer/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ändra rad 1" }));
    expect(screen.getByLabelText("Pris kr, rad 1")).toHaveValue("950");
    fireEvent.click(screen.getByRole("button", { name: "Ändra datum, nummer och villkor" }));
    expect(screen.getByLabelText(/^Fakturanummer/)).toBeInTheDocument();
  });

  it("månadsvalet skriver leveransen och behåller den fria texten", async () => {
    await ny();
    const kommentar = screen.getByLabelText("Kommentar, rad 1");
    fireEvent.change(kommentar, { target: { value: "Projekt X" } });
    fireEvent.click(screen.getByRole("button", { name: "förra månaden" }));
    fireEvent.click(screen.getByRole("button", { name: "denna månad" }));
    expect((kommentar as HTMLTextAreaElement).value).toMatch(/^\p{L}+ \d{4}\nProjekt X$/u);
  });

  it("sparar en fri rad som artikel och använder den", async () => {
    visa();
    fireEvent.click(screen.getByRole("button", { name: "Ny faktura" }));
    fireEvent.change(await screen.findByLabelText("Text, rad 1"), { target: { value: "Resa" } });
    fireEvent.change(screen.getByLabelText("Pris kr, rad 1"), { target: { value: "500" } });
    fireEvent.change(screen.getByLabelText("Antal, rad 1"), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("button", { name: "spara som artikel" }));
    expect(screen.getByLabelText("Namn")).toHaveValue("Resa");
    fireEvent.change(screen.getByLabelText("Artikelnummer"), { target: { value: "R1" } });
    post.mockResolvedValue({ data: { ...ARTIKEL, id: "a2", article_number: "R1", name: "Resa", unit: "st", unit_price: 50000 } });
    fireEvent.click(screen.getByRole("button", { name: "Spara artikel" }));
    await waitFor(() => expect(screen.getByLabelText("Artikel, rad 1")).toHaveValue("a2"));
    expect(screen.getByLabelText("Antal, rad 1")).toHaveValue("3");
  });
});
