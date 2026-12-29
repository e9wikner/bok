"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { AGENTSTATUS_NYCKEL } from "@/lib/chattyta/api";
import { skalApi } from "@/lib/skal/api";

/**
 * Headerns enda källa till sidornas prickar och metarader.
 *
 * Ett anrop, inte fyra. Dagens Översikt (`app/page.tsx`) avfyrar åtta
 * parallella hookar och räknar i klienten — det är precis problemet
 * den här hooken stänger.
 */
/**
 * Sidornas och flikarnas räknare för årsväljarens år (`null`: innevarande).
 * Under `["overview"]`, så att varje invalidering av översikten når alla år.
 */
export function useOverview(arId: string | null = null) {
  return useQuery({
    queryKey: ["overview", arId ?? "aktuellt"],
    queryFn: () => skalApi.getOverview(arId),
    // Räknarna för det förra året står kvar tills det nya årets kommer, så
    // att headern och årsväljaren inte blinkar bort vid ett årsbyte.
    placeholderData: keepPreviousData,
    staleTime: 60 * 1000,
  });
}

/**
 * Agentläget är globalt, inte per sida.
 *
 * `retry: false`: går anropet inte fram ska `AgentStatus` visa ingenting —
 * aldrig "pausad". Pausad är ett riktigt läge med en orsak, och att gissa
 * det ur ett nätverksfel vore en lögn i produkttonen.
 *
 * Var femte sekund: ett svar eller ett pass kan vara över på några sekunder,
 * och med glesare frågor syntes det aldrig. Frågorna står still medan fliken
 * är dold, så läget läses om direkt när den visas igen.
 */
export function useAgentStatus() {
  return useQuery({
    queryKey: AGENTSTATUS_NYCKEL,
    queryFn: skalApi.getAgentStatus,
    staleTime: 0,
    refetchInterval: 5 * 1000,
    refetchOnWindowFocus: "always",
    retry: false,
  });
}
