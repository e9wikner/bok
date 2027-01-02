import { describe, expect, it } from "vitest";
import {
  antalCenti,
  flyttaManad,
  forfallodag,
  formFranUtkast,
  kopiaFranUtkast,
  lasKommentar,
  mailtoLank,
  medManad,
  nyttForm,
  radBelopp,
  radFranArtikel,
  skrivKommentar,
  summor,
  tillRequest,
  tomRad,
  validera,
  type FakturaForm,
  type UtkastSvar,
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
    villkor: "30",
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
    expect(validera(form({ villkor: "tio" }))).toMatch(/Betalningsvillkoret/);
    expect(validera(form())).toBeNull();
  });

  it("ger servern ett utkast med förfallodag ur villkoret och fakturadatumet som leverans", () => {
    expect(tillRequest(form())).toEqual({
      customer_id: "c1",
      invoice_date: "2026-07-31",
      invoice_number: "2026-1",
      reference: null,
      due_date: "2026-08-30",
      delivery_from: "2026-07-31",
      delivery_to: "2026-07-31",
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
          comment: null,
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
      due_date: "2026-09-04",
      reference: "Anna",
      delivery_month: null,
      delivery_from: null,
      delivery_to: null,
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
          comment: "Projekt X",
        },
      ],
    });
    expect(f.rader[0]).toMatchObject({ antal: "28", pris: "800", kommentar: "2026-06-29 --> 2026-07-02\nProjekt X" });
    expect(f.villkor).toBe("35");
    const req = tillRequest({ ...f, villkor: "10" });
    expect(req.due_date).toBe("2026-08-10");
    expect(req.delivery_from).toBeNull();
    expect(req.rows[0]).toMatchObject({ delivery_from: "2026-06-29", delivery_to: "2026-07-02", comment: "Projekt X" });
  });

  it("ett nytt formulär börjar i dag med en tom rad", () => {
    const f = nyttForm("7");
    expect(f.nummer).toBe("7");
    expect(f.rader).toHaveLength(1);
    expect(f.villkor).toBe("30");
  });

  it("ett utkast med leverans samma dag som fakturadatumet följer fakturadatumet", () => {
    const f = formFranUtkast({
      id: "d2",
      customer_id: "c1",
      customer_name: "QRTECH",
      invoice_number: "2026-2",
      invoice_date: "2026-07-31",
      due_date: "2026-08-30",
      reference: null,
      delivery_month: null,
      delivery_from: "2026-07-31",
      delivery_to: "2026-07-31",
      status: "draft",
      rows: [
        { article_id: null, description: "X", quantity_centi: 100, unit: "st", unit_price: 100, vat_code: "MP1", revenue_account: "3011", delivery_from: null, delivery_to: null, delivery_month: null, comment: null },
      ],
    });
    expect(f.rader[0].kommentar).toBe("");
    expect(tillRequest({ ...f, datum: "2026-08-05" }).delivery_from).toBe("2026-08-05");
  });

  it("läser leveransen ur kommentarens första rad", () => {
    const period = { from: "2026-06-29", to: "2026-07-02", manad: null };
    for (const t of ["2026-06-29 --> 2026-07-02", "2026-06-29 - 2026-07-02", "2026-06-29–2026-07-02", "2026-06-29 till 2026-07-02"]) {
      expect(lasKommentar(t)).toEqual({ leverans: period, text: null, fel: null });
    }
    expect(lasKommentar(" 2026-07-01 ").leverans).toEqual({ from: "2026-07-01", to: "2026-07-01", manad: null });
    expect(lasKommentar("Juli 2026").leverans).toEqual({ from: null, to: null, manad: "2026-07" });
    expect(lasKommentar("2026-07\nProjekt X")).toEqual({
      leverans: { from: null, to: null, manad: "2026-07" },
      text: "Projekt X",
      fel: null,
    });
  });

  it("annan text i kommentaren är fri text, med fakturadatumet som leverans", () => {
    expect(lasKommentar("Vecka 27 och 28")).toEqual({ leverans: null, text: "Vecka 27 och 28", fel: null });
    expect(lasKommentar("  ")).toEqual({ leverans: null, text: null, fel: null });
    const rad = radFranArtikel(ARTIKEL);
    const req = tillRequest(form({ rader: [{ ...rad, kommentar: "Vecka 27" }, { ...rad, kommentar: "juli 2026" }] }));
    expect(req.delivery_from).toBe("2026-07-31");
    expect(req.rows[0].comment).toBe("Vecka 27");
    expect(req.rows[0].delivery_from).toBeUndefined();
    expect(req.rows[1]).toMatchObject({ delivery_month: "2026-07", comment: null });
  });

  it("stoppar datum som inte finns och omvända perioder", () => {
    const med = (kommentar: string) => validera(form({ rader: [{ ...radFranArtikel(ARTIKEL), kommentar }] }));
    expect(med("2026-02-30")).toBe("Kommentaren har ett datum som inte finns.");
    expect(med("2026-07-02 --> 2026-06-29")).toBe("Kommentaren slutar före den börjar.");
    expect(med("2026-06-29 --> 2026-07-02")).toBeNull();
  });

  it("kommentaren går att skriva och läsa tillbaka", () => {
    for (const t of ["2026-06-29 --> 2026-07-02\nProjekt X", "2026-07-01", "juli 2026", "Fri text\ntvå rader"]) {
      const k = lasKommentar(t);
      expect(skrivKommentar(k.leverans, k.text)).toBe(t);
    }
  });

  it("mailto bär mottagare, ämne och text", () => {
    expect(mailtoLank({ to: "a@b.se", subject: "Faktura 1", body: "Hej\nhej" })).toBe(
      "mailto:a%40b.se?subject=Faktura%201&body=Hej%0Ahej"
    );
  });
});

describe("ny likadan", () => {
  const utkast = (rad: Partial<UtkastSvar["rows"][number]>, over: Partial<UtkastSvar> = {}): UtkastSvar => ({
    id: "d1",
    customer_id: "c1",
    customer_name: "Acme AB",
    invoice_number: "2026-4",
    invoice_date: "2026-12-02",
    due_date: "2026-12-22",
    reference: "Anna",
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
        delivery_month: null,
        comment: null,
        ...rad,
      },
    ],
    ...over,
  });

  it("månaden flyttas lika långt som fakturadatumet, över årsskiftet", () => {
    expect(flyttaManad("2026-12", 1)).toBe("2027-01");
    expect(flyttaManad("2027-01", -1)).toBe("2026-12");
    const { form: f, noteringar } = kopiaFranUtkast(utkast({ delivery_month: "2026-11", comment: "Projekt X" }), "2027-01-04");
    expect(f).toMatchObject({ kundId: "c1", datum: "2027-01-04", nummer: "", referens: "Anna", villkor: "20" });
    expect(f.rader[0]).toMatchObject({ antal: "42", pris: "950", kommentar: "december 2026\nProjekt X" });
    expect(noteringar).toEqual([]);
  });

  it("ett exakt datum följer inte med, och det sägs", () => {
    const { form: f, noteringar } = kopiaFranUtkast(
      utkast({ delivery_from: "2026-11-03", delivery_to: "2026-11-05", comment: "Projekt X" }),
      "2027-01-04"
    );
    expect(f.rader[0].kommentar).toBe("Projekt X");
    expect(noteringar[0]).toMatch(/leveransdatum är borttaget/);
  });

  it("säger till när månaden är samma som på den förra fakturan", () => {
    const { form: f, noteringar } = kopiaFranUtkast(utkast({ delivery_month: "2026-11" }), "2026-12-20");
    expect(f.rader[0].kommentar).toBe("november 2026");
    expect(noteringar[0]).toMatch(/Samma månad/);
  });

  it("varnar när radens text nämner en månad", () => {
    expect(kopiaFranUtkast(utkast({ description: "Konsult november" }), "2027-01-04").noteringar).toHaveLength(1);
  });

  it("medManad byter leveransen och behåller texten", () => {
    expect(medManad("2026-07-01\nProjekt X", "2026-08")).toBe("augusti 2026\nProjekt X");
  });
});
