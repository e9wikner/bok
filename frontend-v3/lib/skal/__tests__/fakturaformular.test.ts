import { describe, expect, it } from "vitest";
import {
  antalCenti,
  forfallodag,
  formFranUtkast,
  mailtoLank,
  nyttForm,
  radBelopp,
  radFranArtikel,
  summor,
  tillRequest,
  tomRad,
  validera,
  type FakturaForm,
} from "@/lib/skal/fakturaformular";

const ARTIKEL = {
  id: "a1",
  article_number: "K1",
  name: "Konsulttimme",
  unit: "h",
  unit_price: 95000,
  vat_code: "MP1",
  revenue_account: "3011",
};

function form(over: Partial<FakturaForm> = {}): FakturaForm {
  return {
    kundId: "c1",
    datum: "2026-07-31",
    nummer: "2026-1",
    referens: "",
    leveransManad: "2026-07",
    rader: [radFranArtikel(ARTIKEL, "7,5")],
    ...over,
  };
}

describe("fakturaformuläret", () => {
  it("läser antal med komma och högst två decimaler", () => {
    expect(antalCenti("7,5")).toBe(750);
    expect(antalCenti("2")).toBe(200);
    expect(antalCenti("0")).toBeNull();
    expect(antalCenti("1,234")).toBeNull();
  });

  it("räknar radbelopp och summor med moms per rad", () => {
    const rad = radFranArtikel(ARTIKEL, "7,5");
    expect(radBelopp(rad)).toBe(712500);
    const fri = { ...tomRad(), text: "Resa", antal: "1", pris: "100", moms: "MF" };
    expect(summor([rad, fri])).toEqual({ exklMoms: 722500, moms: 178125, attBetala: 900625 });
  });

  it("förfallodagen är fakturadatum plus villkoret", () => {
    expect(forfallodag("2026-07-31", 30)).toBe("2026-08-30");
  });

  it("säger vad som saknas, ett fel i taget", () => {
    expect(validera(form({ kundId: "" }))).toBe("Välj en kund.");
    expect(validera(form({ nummer: "" }))).toBe("Fakturan behöver ett nummer.");
    expect(validera(form({ rader: [{ ...tomRad(), text: "X", pris: "abc" }] }))).toMatch(/Priset/);
    expect(validera(form())).toBeNull();
  });

  it("ger servern ett utkast med kund, rader och leveransmånad", () => {
    expect(tillRequest(form())).toEqual({
      customer_id: "c1",
      invoice_date: "2026-07-31",
      invoice_number: "2026-1",
      reference: null,
      delivery_month: "2026-07",
      status: "draft",
      rows: [
        {
          article_id: "a1",
          description: "Konsulttimme",
          quantity: "7.5",
          unit: "h",
          unit_price: 95000,
          vat_code: "MP1",
          revenue_account: "3011",
        },
      ],
    });
  });

  it("ett sparat utkast behåller radernas egen leverans", () => {
    const f = formFranUtkast({
      id: "d1",
      customer_id: "c1",
      customer_name: "QRTECH",
      invoice_number: "2026-1",
      invoice_date: "2026-07-31",
      reference: "Anna",
      delivery_month: null,
      delivery_from: null,
      status: "needs_review",
      rows: [
        {
          article_id: null,
          description: "Konsult",
          quantity_centi: 2800,
          unit: "h",
          unit_price: 80000,
          vat_code: "MP1",
          revenue_account: "3011",
          delivery_from: "2026-06-29",
          delivery_to: "2026-07-02",
          delivery_month: null,
        },
      ],
    });
    expect(f.rader[0]).toMatchObject({ antal: "28", pris: "800", leverans: { from: "2026-06-29", to: "2026-07-02" } });
    const req = tillRequest(f);
    expect(req.delivery_month).toBeNull();
    expect(req.rows[0]).toMatchObject({ delivery_from: "2026-06-29", delivery_to: "2026-07-02" });
  });

  it("ett nytt formulär börjar i dag med en tom rad", () => {
    const f = nyttForm("7");
    expect(f.nummer).toBe("7");
    expect(f.rader).toHaveLength(1);
    expect(f.leveransManad).toBe(f.datum.slice(0, 7));
  });

  it("mailto bär mottagare, ämne och text", () => {
    expect(mailtoLank({ to: "a@b.se", subject: "Faktura 1", body: "Hej\nhej" })).toBe(
      "mailto:a%40b.se?subject=Faktura%201&body=Hej%0Ahej"
    );
  });
});
