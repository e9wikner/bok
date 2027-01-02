import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { FakturaKontext, useFakturaFormular } from "@/components/skal/FakturaKontext";
import { FakturaAtgarder } from "@/components/skal/FakturaRegister";
import { LikadanLank } from "@/components/skal/FakturaRadLankar";

/** `Ny faktura`, fältet, `ny likadan`, formuläret och `Skicka` i Fakturor. */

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

const FAKTURA = {
  id: "i1",
  invoice_number: "2026-5",
  customer_name: "Acme AB",
  invoice_date: "2026-12-02",
  due_date: "2027-01-01",
  amount_inc_vat: 4987500,
  remaining_amount: 4987500,
  status: "sent",
  is_overdue: false,
  issued_at: "2026-12-02T10:00:00",
  source_draft_id: "d1",
  pdf_url: "/api/v1/invoices/i1/pdf",
  sent_on: null,
  email: { to: "a@acme.example", subject: "Faktura", body: "Hej" },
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
  fireEvent.click(screen.getByRole("button", { name: "Ny faktura" }));
}

beforeEach(() => {
  get.mockReset().mockImplementation((url: string) => {
    if (url === "/api/v1/customers") return Promise.resolve({ data: { customers: [KUND, { ...KUND, id: "c2", name: "Beta AB" }] } });
    if (url === "/api/v1/articles") return Promise.resolve({ data: { articles: [ARTIKEL] } });
    if (url === "/api/v1/invoices") return Promise.resolve({ data: { invoices: [FAKTURA] } });
    if (url.endsWith("/pdf")) return Promise.reject(new Error("ingen pdf i testet"));
    if (url.endsWith("/next-number")) return Promise.resolve({ data: { invoice_number: "2026-5" } });
    return Promise.resolve({ data: UTKAST });
  });
  post.mockReset();
});

const utfardaSvar = (url: string) =>
  Promise.resolve({
    data: url.endsWith("/fill")
      ? { ...UTKAST, id: undefined, invoice_number: "2026-5", notes: ["Priset är ändrat."] }
      : url.endsWith("/issue")
        ? { invoice_id: "i1", invoice_number: "2026-5", status: "issued" }
        : { ...UTKAST, id: "d9" },
  });
const utfarda = () => fireEvent.click(screen.getByRole("button", { name: "Utfärda och bokför" }));
const ny = () => fireEvent.click(screen.getByRole("button", { name: "Ny faktura" }));

describe("Ny faktura", () => {
  it("är den förra fakturan utan antal: skriv antalet, utfärda, skicka", async () => {
    post.mockImplementation(utfardaSvar);
    visa();
    ny();
    const antal = await screen.findByLabelText("Antal, rad 1");
    expect(antal).toHaveValue("");
    expect(antal).toHaveFocus();
    await screen.findByText("Acme AB", { selector: "option" });
    expect(screen.getByLabelText("Kund")).toHaveValue("c1");
    await waitFor(() => expect(screen.getByTestId("faktura-huvud")).toHaveTextContent("Faktura 2026-5"));

    // Utan antal stannar den, och inget sparas.
    utfarda();
    expect(screen.getByText(/Antalet är ett tal/)).toBeInTheDocument();
    expect(post).not.toHaveBeenCalled();

    await waitFor(() => expect(screen.getByRole("button", { name: "Utfärda och bokför" })).toBeEnabled());
    fireEvent.change(antal, { target: { value: "10" } });
    utfarda();
    const ruta = await screen.findByRole("region", { name: "Faktura 2026-5 är utfärdad" });
    expect(post.mock.calls.find((c) => c[0] === "/api/v1/invoice-drafts")?.[1]).toMatchObject({
      customer_id: "c1",
      rows: [{ article_id: "a1", quantity: "10" }],
    });

    fireEvent.click(await within(ruta).findByRole("button", { name: "Skicka till a@acme.example" }));
    expect(within(ruta).getByText("Bifoga Faktura-2026-5.pdf i mejlet.")).toBeInTheDocument();
    // Att öppna mejlet är inte att ha skickat det.
    expect(post.mock.calls.map((c) => c[0])).not.toContain("/api/v1/invoices/i1/sent");
    fireEvent.click(within(ruta).getByRole("button", { name: "Mejlet är skickat" }));
    await waitFor(() => expect(post.mock.calls.map((c) => c[0])).toContain("/api/v1/invoices/i1/sent"));
    expect(await screen.findByLabelText("Vad ska faktureras?")).toBeInTheDocument();
  });

  it("byter raderna med kunden tills något är ifyllt", async () => {
    visa();
    ny();
    await screen.findByText("Beta AB", { selector: "option" });
    // Beta har ingen förra faktura: Acmes priser följer inte med.
    fireEvent.change(screen.getByLabelText("Kund"), { target: { value: "c2" } });
    await waitFor(() => expect(screen.getByLabelText("Artikel, rad 1")).toHaveValue(""));
    fireEvent.change(screen.getByLabelText("Kund"), { target: { value: "c1" } });
    await waitFor(() => expect(screen.getByLabelText("Artikel, rad 1")).toHaveValue("a1"));
    fireEvent.change(screen.getByLabelText("Antal, rad 1"), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText("Kund"), { target: { value: "c2" } });
    await waitFor(() => expect(screen.getByLabelText("Kund")).toHaveValue("c2"));
    expect(screen.getByLabelText("Antal, rad 1")).toHaveValue("3");
  });

  it("öppnar ett tomt formulär när den förra inte gick att läsa", async () => {
    const vanlig = get.getMockImplementation()!;
    get.mockImplementation((url: string) => (url === "/api/v1/invoices" ? Promise.reject(new Error("nät")) : vanlig(url)));
    visa();
    ny();
    expect(await screen.findByLabelText("Text, rad 1")).toHaveValue("");
  });
});

describe("fältet", () => {
  it("fyller i samma formulär, och inget sparas före trycket", async () => {
    post.mockImplementation(utfardaSvar);
    visa();
    skriv("Acme, 42 timmar i november");
    expect(await screen.findByLabelText("Antal, rad 1")).toHaveValue("42");
    expect(post.mock.calls).toEqual([["/api/v1/invoice-drafts/fill", { text: "Acme, 42 timmar i november" }]]);
    expect(screen.getByText("Priset är ändrat.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "november 2026" })).toHaveAttribute("aria-pressed", "true");

    utfarda();
    fireEvent.click(await screen.findByRole("button", { name: "Skicka senare" }));
    expect(post.mock.calls.find((c) => c[0] === "/api/v1/invoice-drafts")?.[1]).toMatchObject({
      rows: [{ quantity: "42", delivery_month: "2026-11" }],
    });
    // Tömt, så att samma mening inte blir en faktura till.
    expect(falt()).toHaveValue("");
  });

  it("öppnar formuläret med orsaken när agenten inte svarar, och behåller texten", async () => {
    post.mockRejectedValue({ response: { data: { detail: { code: "agent_disabled" } } } });
    visa();
    skriv("Acme 42 h");
    expect(await screen.findByLabelText("Antal, rad 1")).toBeInTheDocument();
    expect(screen.getByText(/Agenten är avstängd/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Avbryt" }));
    expect(falt()).toHaveValue("Acme 42 h");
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
  async function medArtikel() {
    visa();
    fireEvent.click(screen.getByRole("button", { name: "Ny faktura" }));
    await screen.findByLabelText("Antal, rad 1");
    await screen.findByText("Konsulttimme", { selector: "option" });
    fireEvent.change(screen.getByLabelText("Artikel, rad 1"), { target: { value: "a1" } });
  }

  it("visar artikelns uppgifter som text, med fälten bakom ändra", async () => {
    await medArtikel();
    const rad = screen.getByTestId("faktura-formular-rad");
    expect(rad).toHaveTextContent("950 kr per h · moms 25 %");
    expect(within(rad).queryByLabelText("Pris kr, rad 1")).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/^Fakturanummer/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Ändra rad 1" }));
    expect(screen.getByLabelText("Pris kr, rad 1")).toHaveValue("950");
    fireEvent.click(screen.getByRole("button", { name: "Ändra datum, nummer och villkor" }));
    expect(screen.getByLabelText(/^Fakturanummer/)).toBeInTheDocument();
  });

  it("leveransen är ett val med fakturadatumet som utgångsläge, och behåller den fria texten", async () => {
    await medArtikel();
    const rad = screen.getByTestId("faktura-formular-rad");
    expect(screen.queryByLabelText("Kommentar, rad 1")).not.toBeInTheDocument();
    fireEvent.click(within(rad).getByRole("button", { name: "+ kommentar" }));
    const kommentar = screen.getByLabelText("Kommentar, rad 1");
    fireEvent.change(kommentar, { target: { value: "Projekt X" } });
    const [manad] = within(rad).getAllByRole("button", { name: /^\p{L}+ \d{4}$/u });
    fireEvent.click(manad);
    expect(kommentar).toHaveValue(`${manad.textContent}\nProjekt X`);
    const datum = within(rad).getByRole("button", { name: /^\d{4}-\d{2}-\d{2}$/ });
    expect(datum).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(datum);
    expect(datum).toHaveAttribute("aria-pressed", "true");
    expect(kommentar).toHaveValue("Projekt X");
  });

  it("sparar en fri rad som artikel och använder den", async () => {
    visa();
    fireEvent.click(screen.getByRole("button", { name: "Ny faktura" }));
    fireEvent.change(await screen.findByLabelText("Artikel, rad 1"), { target: { value: "" } });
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
