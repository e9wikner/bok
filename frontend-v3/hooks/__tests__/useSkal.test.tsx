import { act, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AgentStatus } from "@/components/skal/AgentStatus";
import { useAgentStatus } from "@/hooks/useSkal";

const getAgentStatus = vi.fn();
vi.mock("@/lib/skal/api", () => ({ skalApi: { getAgentStatus: () => getAgentStatus() } }));

const lage = (state: string) => ({ state, since: null, current_task: null, paused_reason: null });

function Lage() {
  const { data } = useAgentStatus();
  return <AgentStatus state={data?.state} />;
}

const ga = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));

describe("useAgentStatus", () => {
  beforeEach(async () => {
    vi.useFakeTimers();
    getAgentStatus.mockReset().mockResolvedValue(lage("vilande"));
    // Som `app/providers.tsx`: fokus läser inte om om inte frågan ber om det.
    const qc = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } });
    render(
      <QueryClientProvider client={qc}>
        <Lage />
      </QueryClientProvider>
    );
    await ga(10);
    expect(screen.queryByText("Agenten arbetar")).toBeNull();
    getAgentStatus.mockResolvedValue(lage("arbetar"));
  });

  afterEach(() => {
    focusManager.setFocused(undefined);
    vi.useRealTimers();
  });

  it("visar inom fem sekunder att agenten börjat arbeta", async () => {
    await ga(5000);
    expect(screen.getByText("Agenten arbetar")).toBeInTheDocument();
  });

  it("läser om läget direkt när fliken visas igen", async () => {
    act(() => focusManager.setFocused(false));
    await ga(20_000);
    expect(screen.queryByText("Agenten arbetar")).toBeNull();
    act(() => focusManager.setFocused(true));
    await ga(10);
    expect(screen.getByText("Agenten arbetar")).toBeInTheDocument();
  });
});
