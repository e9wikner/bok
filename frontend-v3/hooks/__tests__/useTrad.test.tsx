import type { ReactNode } from "react";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthContext, type AuthContextType } from "@/hooks/useAuth";
import { useTrad } from "@/hooks/useTrad";
import {
  AGENTSTATUS_NYCKEL,
  BESLUT_NYCKEL,
  DRAFTS_NYCKEL,
  OVERVIEW_NYCKEL,
  VOUCHERS_NYCKEL,
  type TradSvar,
} from "@/lib/chattyta/api";
import { KOPPLINGAR_NYCKEL, type Koppling } from "@/lib/chattyta/kopplingar";
import type { SseHandelse, StromAlternativ } from "@/lib/chattyta/strom";
import type { RaInlagg } from "@/lib/chattyta/typer";
import { FIXTUR_AGENT_TEXT, FIXTUR_USER_FILE, FIXTUR_USER_TEXT } from "@/lib/chattyta/__fixtures__/inlagg";

// ─── Mockar ───────────────────────────────────────────────────────────────

const hamtaTrad = vi.fn();
const skickaMeddelande = vi.fn();
const nollstallTrad = vi.fn();
vi.mock("@/lib/chattyta/api", async (original) => ({
  ...(await original<typeof import("@/lib/chattyta/api")>()),
  hamtaTrad: (...a: unknown[]) => hamtaTrad(...a),
  skickaMeddelande: (...a: unknown[]) => skickaMeddelande(...a),
  nollstallTrad: (...a: unknown[]) => nollstallTrad(...a),
}));

/** Strömmen står öppen tills signalen avbryts, som den riktiga. */
const oppnaStrom = vi.fn(
  (a: StromAlternativ) =>
    new Promise<void>((klar) => a.signal.addEventListener("abort", () => klar()))
);
vi.mock("@/lib/chattyta/strom", () => ({
  oppnaStrom: (a: StromAlternativ) => oppnaStrom(a),
}));

// ─── Hjälpare ─────────────────────────────────────────────────────────────

const agent = (id: string, seq: number, text: string, run_id: string | null = null): RaInlagg => ({
  ...FIXTUR_AGENT_TEXT,
  id,
  seq,
  body: { text },
  traces: null,
  run_id,
});
const du = (id: string, seq: number, text: string): RaInlagg => ({
  ...FIXTUR_USER_TEXT,
  id,
  seq,
  body: { text },
});

const trad = (over: Partial<TradSvar> = {}): TradSvar => ({
  view_key: "verifikationer",
  thread_id: "t-1",
  fiscal_year_id: "fy-2026",
  posts: [],
  cursor: 0,
  archive_fiscal_year_ids: [],
  context_from_seq: 0,
  context_reset_at: null,
  ...over,
});

/** Ett löfte som testet självt löser — för att se läget medan POST är i flykt. */
function uppskjutet<T>() {
  let losa!: (v: T) => void;
  let avvisa!: (e: unknown) => void;
  const lofte = new Promise<T>((l, a) => {
    losa = l;
    avvisa = a;
  });
  return { lofte, losa, avvisa };
}

let qc: QueryClient;
const logout = vi.fn();

function montera(viewKey = "verifikationer") {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={qc}>
      <AuthContext.Provider value={{ logout } as unknown as AuthContextType}>
        {children}
      </AuthContext.Provider>
    </QueryClientProvider>
  );
  return renderHook(({ vk }) => useTrad(vk), { wrapper, initialProps: { vk: viewKey } });
}

/** Skickar en händelse genom den senast öppnade strömmen. */
function sand(event: string, data: unknown, index = oppnaStrom.mock.calls.length - 1) {
  const { onHandelse } = oppnaStrom.mock.calls[index][0];
  act(() => onHandelse({ event, data } satisfies SseHandelse));
}

const idn = (r: { current: ReturnType<typeof useTrad> }) => r.current.inlagg.map((i) => i.id);

beforeEach(() => {
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  hamtaTrad.mockReset();
  skickaMeddelande.mockReset();
  nollstallTrad.mockReset();
  oppnaStrom.mockClear();
  logout.mockReset();
});

afterEach(() => {
  vi.restoreAllMocks();
});

// ─── GET och strömmen ─────────────────────────────────────────────────────

describe("useTrad — GET och strömmen (§6.2)", () => {
  it("läser tråden vid montering och öppnar strömmen från cursor", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "hej")], cursor: 1 }));
    const { result } = montera();
    expect(result.current.laddar).toBe(true);
    await waitFor(() => expect(result.current.laddar).toBe(false));

    expect(hamtaTrad).toHaveBeenCalledWith("verifikationer");
    expect(idn(result)).toEqual(["p-1"]);
    expect(oppnaStrom).toHaveBeenCalledTimes(1);
    expect(oppnaStrom.mock.calls[0][0]).toMatchObject({ viewKey: "verifikationer", since: 1 });
  });

  it("401 på strömmen går till samma utloggning som resten av appen (§6.2 punkt 6)", async () => {
    hamtaTrad.mockResolvedValue(trad());
    montera();
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalled());
    oppnaStrom.mock.calls[0][0].onObehorig?.();
    expect(logout).toHaveBeenCalledTimes(1);
  });

  it("tom tråd: ingen ström öppnas; första POST öppnar den från svarets cursor (testfall 8)", async () => {
    hamtaTrad.mockResolvedValue(trad({ thread_id: null, posts: [], cursor: 0 }));
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));
    expect(oppnaStrom).not.toHaveBeenCalled();

    skickaMeddelande.mockResolvedValue({
      thread_id: "t-ny",
      view_key: "verifikationer",
      fiscal_year_id: "fy-2026",
      posts: [du("p-1", 1, "Första frågan")],
      cursor: 1,
    });
    await act(() => result.current.skicka("Första frågan"));

    expect(skickaMeddelande).toHaveBeenCalledWith("verifikationer", "Första frågan");
    expect(oppnaStrom).toHaveBeenCalledTimes(1);
    expect(oppnaStrom.mock.calls[0][0]).toMatchObject({ viewKey: "verifikationer", since: 1 });
    expect(idn(result)).toEqual(["p-1"]);
  });

  it("en andra POST öppnar ingen andra ström (testfall 8)", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "hej")], cursor: 1 }));
    const { result } = montera();
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalledTimes(1));

    skickaMeddelande.mockResolvedValue({
      thread_id: "t-1",
      view_key: "verifikationer",
      fiscal_year_id: "fy-2026",
      posts: [du("p-2", 2, "igen")],
      cursor: 2,
    });
    await act(() => result.current.skicka("igen"));
    await act(() => result.current.skicka("igen"));
    expect(oppnaStrom).toHaveBeenCalledTimes(1);
  });

  it("strömmens händelser når tråden: deltan, sedan det lagrade inlägget (testfall 10)", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [du("p-1", 1, "fråga")], cursor: 1 }));
    const { result } = montera();
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalled());

    sand("message.created", { id: "streaming-r-1", type: "agent_text", actor: "agent", run_id: "r-1" });
    sand("message.delta", { id: "streaming-r-1", activity: "las_bankhandelser" });
    expect(result.current.strommande).toMatchObject({ text: "", activity: "las_bankhandelser" });
    sand("message.delta", { id: "streaming-r-1", text: "Ihopsamlad" });
    expect(result.current.strommande?.text).toBe("Ihopsamlad");

    sand("message.completed", agent("p-2", 2, "Lagrad.", "r-1"));
    expect(result.current.strommande).toBeNull();
    expect(result.current.inlagg.map((i) => ("body" in i && "text" in i.body ? i.body.text : null))).toEqual([
      "fråga",
      "Lagrad.",
    ]);
  });

  it("återuppspelat inlägg ger ingen dubblett (testfall 7)", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "hej")], cursor: 1 }));
    const { result } = montera();
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalled());
    sand("message.completed", agent("p-1", 1, "hej"));
    sand("message.completed", agent("p-1", 1, "hej"));
    expect(idn(result)).toEqual(["p-1"]);
  });

  it("ett misslyckat GET sätter fel och öppnar ingen ström", async () => {
    hamtaTrad.mockRejectedValue(new Error("nätet"));
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));
    expect(result.current.fel).toBeInstanceOf(Error);
    expect(oppnaStrom).not.toHaveBeenCalled();
  });
});

// ─── Vybyte ───────────────────────────────────────────────────────────────

describe("useTrad — vybyte stänger strömmen (§6.2 punkt 5)", () => {
  it("byter vy: gamla strömmen avbryts, nya vyns tråd läses och strömmas", async () => {
    hamtaTrad.mockImplementation(async (vk: string) =>
      trad({ view_key: vk, posts: [agent(`${vk}-1`, 1, vk)], cursor: 1 })
    );
    const { result, rerender } = montera("verifikationer");
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalledTimes(1));
    const gammal = oppnaStrom.mock.calls[0][0].signal;

    rerender({ vk: "moms" });
    expect(gammal.aborted).toBe(true);
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalledTimes(2));
    expect(oppnaStrom.mock.calls[1][0]).toMatchObject({ viewKey: "moms", since: 1 });
    expect(oppnaStrom.mock.calls[1][0].signal.aborted).toBe(false);
    expect(idn(result)).toEqual(["moms-1"]);
  });

  it("avmontering avbryter strömmen", async () => {
    hamtaTrad.mockResolvedValue(trad());
    const { unmount } = montera();
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalled());
    unmount();
    expect(oppnaStrom.mock.calls[0][0].signal.aborted).toBe(true);
  });

  it("ett POST-svar som kommer efter vybytet hamnar inte i den nya vyns tråd", async () => {
    hamtaTrad.mockImplementation(async (vk: string) =>
      trad({ view_key: vk, thread_id: null, posts: [], cursor: 0 })
    );
    const { result, rerender } = montera("verifikationer");
    await waitFor(() => expect(result.current.laddar).toBe(false));

    const post = uppskjutet<unknown>();
    skickaMeddelande.mockReturnValue(post.lofte);
    let skickat!: Promise<boolean>;
    act(() => {
      skickat = result.current.skicka("till verifikationer");
    });
    rerender({ vk: "moms" });
    await waitFor(() => expect(result.current.laddar).toBe(false));

    await act(async () => {
      post.losa({
        thread_id: "t-v",
        view_key: "verifikationer",
        fiscal_year_id: "fy-2026",
        posts: [du("p-v", 1, "till verifikationer")],
        cursor: 1,
      });
      await skickat;
    });
    expect(idn(result)).toEqual([]);
    expect(oppnaStrom).not.toHaveBeenCalled();
  });
});

// ─── skicka ───────────────────────────────────────────────────────────────

describe("useTrad — skicka (§6.3, testfall 12)", () => {
  it("optimistiskt user_text syns direkt och ersätts av serverns på id (testfall 12)", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "hej")], cursor: 1 }));
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));

    const post = uppskjutet<unknown>();
    skickaMeddelande.mockReturnValue(post.lofte);
    let skickat!: Promise<boolean>;
    act(() => {
      skickat = result.current.skicka("Vad består kundfordringarna av?");
    });

    // I flykt: människans text står redan i tråden, sist.
    expect(result.current.inlagg).toHaveLength(2);
    expect(result.current.inlagg[1]).toMatchObject({
      type: "user_text",
      body: { text: "Vad består kundfordringarna av?" },
    });
    expect(result.current.inlagg[1].id).not.toBe("p-2");

    await act(async () => {
      post.losa({
        thread_id: "t-1",
        view_key: "verifikationer",
        fiscal_year_id: "fy-2026",
        posts: [du("p-2", 2, "Vad består kundfordringarna av?")],
        cursor: 2,
      });
      expect(await skickat).toBe(true);
    });
    expect(idn(result)).toEqual(["p-1", "p-2"]);
  });

  it("misslyckat POST: det optimistiska tas bort, fel sätts, skicka svarar false", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "hej")], cursor: 1 }));
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));

    skickaMeddelande.mockRejectedValue(new Error("500"));
    let ok: boolean | undefined;
    await act(async () => {
      ok = await result.current.skicka("försvinner inte ur fältet");
    });
    expect(ok).toBe(false);
    expect(idn(result)).toEqual(["p-1"]);
    expect(result.current.fel).toBeInstanceOf(Error);
  });

  it("ett lyckat POST efter ett fel nollställer felet", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [], cursor: 0 }));
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));

    skickaMeddelande.mockRejectedValueOnce(new Error("500")).mockResolvedValueOnce({
      thread_id: "t-1",
      view_key: "verifikationer",
      fiscal_year_id: "fy-2026",
      posts: [du("p-1", 1, "igen")],
      cursor: 1,
    });
    await act(() => result.current.skicka("igen"));
    expect(result.current.fel).not.toBeNull();
    await act(() => result.current.skicka("igen"));
    expect(result.current.fel).toBeNull();
  });

  it("bilagor skickas som id:n; utan text visas inget optimistiskt inlägg (FU20, D8)", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "skicka kvittot")], cursor: 1 }));
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));

    const post = uppskjutet<unknown>();
    skickaMeddelande.mockReturnValue(post.lofte);
    let skickat!: Promise<boolean>;
    act(() => {
      skickat = result.current.skicka("", ["i-7"]);
    });
    expect(skickaMeddelande).toHaveBeenCalledWith("verifikationer", "", ["i-7"]);
    // Ingen text hittas på åt människan medan POST är i flykt.
    expect(idn(result)).toEqual(["p-1"]);

    await act(async () => {
      post.losa({
        thread_id: "t-1",
        view_key: "verifikationer",
        fiscal_year_id: "fy-2026",
        posts: [{ ...FIXTUR_USER_FILE, id: "p-2", seq: 2 }],
        cursor: 2,
      });
      expect(await skickat).toBe(true);
    });
    expect(idn(result)).toEqual(["p-1", "p-2"]);
    expect(result.current.inlagg[1].type).toBe("user_file");
  });
});

// ─── Invalidering ─────────────────────────────────────────────────────────

describe("useTrad — invalidering av frågorna (§6.3, §7)", () => {
  async function medStrom() {
    hamtaTrad.mockResolvedValue(trad({ cursor: 0 }));
    const spion = vi.spyOn(qc, "invalidateQueries");
    const r = montera();
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalled());
    return { spion, ...r };
  }

  const nycklar = (spion: { mock: { calls: unknown[][] } }) =>
    spion.mock.calls.map((c) => (c[0] as { queryKey: unknown }).queryKey);

  it("agentläget läses om när svaret börjar och slutar, inte för varje textbit", async () => {
    const { spion } = await medStrom();
    const antal = () => nycklar(spion).filter((n) => n === AGENTSTATUS_NYCKEL).length;
    sand("message.created", { id: "stream:r-1", type: "agent_text", actor: "agent", run_id: "r-1" });
    expect(antal()).toBe(1);
    sand("message.delta", { id: "stream:r-1", text: "Hej" });
    expect(antal()).toBe(1);
    sand("message.completed", agent("p-9", 9, "Hej", "r-1"));
    expect(antal()).toBe(2);
  });

  it("view.changed invaliderar overview- och beslutsfrågorna", async () => {
    const { spion } = await medStrom();
    sand("view.changed", {
      view_key: "verifikationer",
      changed: { voucher_id: "v-1", kind: "voucher_posted" },
    });
    expect(nycklar(spion)).toEqual(expect.arrayContaining([OVERVIEW_NYCKEL, BESLUT_NYCKEL]));
  });

  it("testfall 47: view.changed invaliderar vouchers, decisions, drafts och overview", async () => {
    const { spion } = await medStrom();
    sand("view.changed", {
      view_key: "verifikationer",
      changed: { voucher_id: "v-1", kind: "voucher_posted" },
    });
    expect(nycklar(spion)).toEqual(
      expect.arrayContaining([VOUCHERS_NYCKEL, BESLUT_NYCKEL, DRAFTS_NYCKEL, OVERVIEW_NYCKEL])
    );
  });

  it("testfall 51 (flode-underlag): source_linked invaliderar vouchers och overview, och blir Nyss kopplad", async () => {
    const { spion } = await medStrom();
    qc.setQueryData([...VOUCHERS_NYCKEL, "skal", "fy", "saknar"], {
      total: 1,
      vouchers: [{ id: "a118", series: "A", number: 118, date: "2026-06-03", description: "Förbrukningsinventarier", total_debit: 448000 }],
    });
    sand("view.changed", {
      view_key: "bocker.verifikationer",
      changed: { voucher_id: "a118", source_id: "src-1", kind: "source_linked" },
    });
    expect(nycklar(spion)).toEqual(expect.arrayContaining([VOUCHERS_NYCKEL, OVERVIEW_NYCKEL]));
    // Utanför vouchers-nyckeln, så att invalideringen inte tar den (avvikelse 7).
    const kopplingar = qc.getQueryData<Koppling[]>(KOPPLINGAR_NYCKEL) ?? [];
    expect(kopplingar).toHaveLength(1);
    expect(kopplingar[0]).toMatchObject({ voucherId: "a118", sourceId: "src-1", ny: true });
    expect(kopplingar[0].verifikation?.description).toBe("Förbrukningsinventarier");
  });

  it("voucher_posted blir ingen koppling", async () => {
    await medStrom();
    sand("view.changed", { view_key: "x", changed: { voucher_id: "v-1", kind: "voucher_posted" } });
    expect(qc.getQueryData(KOPPLINGAR_NYCKEL)).toBeUndefined();
  });

  it("vouchers-nyckeln är roten för useVouchers (hooks/useData.ts)", () => {
    expect(VOUCHERS_NYCKEL).toEqual(["vouchers"]);
  });

  it.each(["draft", "receipt", "error"])(
    "testfall 47: message.completed av typen %s invaliderar drafts-frågan (flode-verifikationer §10)",
    async (typ) => {
      const { spion } = await medStrom();
      sand("message.completed", { ...agent("p-1", 1, "x"), type: typ });
      expect(nycklar(spion)).toContainEqual(DRAFTS_NYCKEL);
    }
  );

  it.each(["decision", "options", "user_text"])(
    "message.completed av typen %s rör inte drafts-frågan",
    async (typ) => {
      const { spion } = await medStrom();
      sand("message.completed", { ...agent("p-1", 1, "x"), type: typ });
      expect(nycklar(spion)).not.toContainEqual(DRAFTS_NYCKEL);
    }
  );

  it("overview-nyckeln är skalets (hooks/useSkal.ts)", () => {
    expect(OVERVIEW_NYCKEL).toEqual(["overview"]);
  });

  it.each(["decision", "options", "user_text"])(
    "message.completed av typen %s invaliderar beslutsfrågan (§7)",
    async (typ) => {
      const { spion } = await medStrom();
      sand("message.completed", { ...agent("p-1", 1, "x"), type: typ });
      expect(nycklar(spion)).toContainEqual(BESLUT_NYCKEL);
    }
  );

  it("message.completed av agent_text och deltan invaliderar inget utom agentläget", async () => {
    const { spion } = await medStrom();
    sand("message.delta", { id: "streaming-r-1", text: "x" });
    sand("message.completed", agent("p-1", 1, "x", "r-1"));
    expect(nycklar(spion)).toEqual([AGENTSTATUS_NYCKEL]);
  });
});

// ─── Nollställning (migration 034) ────────────────────────────────────────

describe("useTrad — nollställ konversationen", () => {
  it("GET bär gränsen", async () => {
    hamtaTrad.mockResolvedValue(
      trad({ posts: [agent("p-1", 1, "hej")], cursor: 1, context_from_seq: 1, context_reset_at: "2026-09-29T14:02:00" })
    );
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));

    expect(result.current.kontextFran).toBe(1);
    expect(result.current.nollstalldVid).toBe("2026-09-29T14:02:00");
  });

  it("nollstall flyttar gränsen och behåller varje inlägg", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "hej"), du("p-2", 2, "då")], cursor: 2 }));
    nollstallTrad.mockResolvedValue({
      thread_id: "t-1",
      view_key: "verifikationer",
      context_from_seq: 2,
      context_reset_at: "2026-09-29T14:02:00",
    });
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));

    let ok = false;
    await act(async () => {
      ok = await result.current.nollstall();
    });

    expect(ok).toBe(true);
    expect(nollstallTrad).toHaveBeenCalledWith("verifikationer");
    expect(result.current.kontextFran).toBe(2);
    expect(idn(result)).toEqual(["p-1", "p-2"]);
  });

  it("ett nej från servern svarar false och rör inte felraden", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "hej")], cursor: 1 }));
    nollstallTrad.mockRejectedValue({ response: { status: 409 } });
    const { result } = montera();
    await waitFor(() => expect(result.current.laddar).toBe(false));

    let ok = true;
    await act(async () => {
      ok = await result.current.nollstall();
    });

    expect(ok).toBe(false);
    expect(result.current.kontextFran).toBe(0);
    expect(result.current.fel).toBeNull();
  });

  it("thread.reset från en annan flik flyttar gränsen", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "hej")], cursor: 1 }));
    const { result } = montera();
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalled());

    sand("thread.reset", { id: "t-1", context_from_seq: 1, context_reset_at: "2026-09-29T14:02:00" });

    expect(result.current.kontextFran).toBe(1);
  });
});

describe("useTrad — agentens svar för bubblans märke", () => {
  function monteraMed(alternativ: Parameters<typeof useTrad>[2]) {
    const wrapper = ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={qc}>
        <AuthContext.Provider value={{ logout } as unknown as AuthContextType}>
          {children}
        </AuthContext.Provider>
      </QueryClientProvider>
    );
    return renderHook(({ vk }) => useTrad(vk, null, alternativ), {
      wrapper,
      initialProps: { vk: "verifikationer" },
    });
  }

  it("ett nytt textsvar säger till; en återuppspelning och en status gör det inte", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [agent("p-1", 1, "gammalt")], cursor: 1 }));
    const onAgentSvar = vi.fn();
    monteraMed({ onAgentSvar });
    await waitFor(() => expect(oppnaStrom).toHaveBeenCalled());

    sand("message.completed", agent("p-1", 1, "gammalt"));
    sand("message.created", { id: "streaming-r1", run_id: "r1", text: "", activity: "lista_konton" });
    expect(onAgentSvar).not.toHaveBeenCalled();

    sand("message.completed", agent("p-2", 2, "svaret", "r1"));
    expect(onAgentSvar).toHaveBeenCalledTimes(1);
  });

  it("vybyte med en obesvarad fråga lämnar över tråden från senaste seq", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [], cursor: 3 }));
    skickaMeddelande.mockResolvedValue({ posts: [du("p-4", 4, "fråga")], cursor: 4 });
    const onLamnadUtanSvar = vi.fn();
    const { result, rerender } = monteraMed({ onLamnadUtanSvar });
    await waitFor(() => expect(result.current.laddar).toBe(false));
    await act(async () => {
      await result.current.skicka("fråga");
    });

    rerender({ vk: "loner" });
    expect(onLamnadUtanSvar).toHaveBeenCalledWith({
      viewKey: "verifikationer",
      fiscalYearId: null,
      since: 4,
    });
  });

  it("vybyte efter att svaret kommit lämnar inget över", async () => {
    hamtaTrad.mockResolvedValue(trad({ posts: [], cursor: 3 }));
    skickaMeddelande.mockResolvedValue({ posts: [du("p-4", 4, "fråga")], cursor: 4 });
    const onLamnadUtanSvar = vi.fn();
    const { result, rerender } = monteraMed({ onLamnadUtanSvar });
    await waitFor(() => expect(result.current.laddar).toBe(false));
    await act(async () => {
      await result.current.skicka("fråga");
    });
    sand("message.completed", agent("p-5", 5, "svar"));

    rerender({ vk: "loner" });
    expect(onLamnadUtanSvar).not.toHaveBeenCalled();
  });
});
