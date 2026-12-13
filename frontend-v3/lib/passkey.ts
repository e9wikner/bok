/**
 * Passkeys (WebAuthn), issue #86. Servern verifierar (`services/passkey.py`);
 * här görs bara det webbläsaren behöver: serverns JSON-alternativ till
 * `navigator.credentials` och svaret tillbaka som JSON, med base64url för
 * binära fält.
 *
 * Inloggningen (`loggaInMedPasskey`) är publik och går med `fetch`, som
 * lösenordsinloggningen i `useAuth`. Hanteringen går genom `apiClient`, med
 * den inloggades JWT.
 */

import apiClient from "@/lib/api";

const API_URL = process.env.NEXT_PUBLIC_API_URL || "";

export const PASSKEYS_NYCKEL = ["skal", "passkeys"] as const;

export interface Passkey {
  id: string;
  name: string;
  created_by: string;
  created_at: string;
  last_used_at: string | null;
  revoked_at: string | null;
}

export interface Passkeylista {
  enabled: boolean;
  passkeys: Passkey[];
}

interface Start {
  challenge_id: string;
  options: Record<string, unknown>;
}

// -- base64url ---------------------------------------------------------------

export function tillBase64url(buf: ArrayBuffer): string {
  const bytes = new Uint8Array(buf);
  let s = "";
  for (const b of bytes) s += String.fromCharCode(b);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function franBase64url(s: string): ArrayBuffer {
  const b64 = s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4);
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes.buffer;
}

// -- serverns alternativ till webbläsarens -----------------------------------

type Beskrivning = { id: string; type: string; transports?: string[] };

function beskrivningar(lista: unknown): PublicKeyCredentialDescriptor[] | undefined {
  if (!Array.isArray(lista)) return undefined;
  return (lista as Beskrivning[]).map((c) => ({
    id: franBase64url(c.id),
    type: "public-key",
    transports: c.transports as AuthenticatorTransport[] | undefined,
  }));
}

export function skapaAlternativ(o: Record<string, unknown>): PublicKeyCredentialCreationOptions {
  const user = o.user as { id: string; name: string; displayName: string };
  return {
    ...(o as unknown as PublicKeyCredentialCreationOptions),
    challenge: franBase64url(o.challenge as string),
    user: { ...user, id: franBase64url(user.id) },
    excludeCredentials: beskrivningar(o.excludeCredentials),
  };
}

export function hamtaAlternativ(o: Record<string, unknown>): PublicKeyCredentialRequestOptions {
  return {
    ...(o as unknown as PublicKeyCredentialRequestOptions),
    challenge: franBase64url(o.challenge as string),
    allowCredentials: beskrivningar(o.allowCredentials),
  };
}

// -- webbläsarens svar till serverns JSON ------------------------------------

export function registreringSomJson(c: PublicKeyCredential): Record<string, unknown> {
  const r = c.response as AuthenticatorAttestationResponse;
  return {
    id: c.id,
    rawId: tillBase64url(c.rawId),
    type: c.type,
    response: {
      clientDataJSON: tillBase64url(r.clientDataJSON),
      attestationObject: tillBase64url(r.attestationObject),
      transports: typeof r.getTransports === "function" ? r.getTransports() : [],
    },
    clientExtensionResults: c.getClientExtensionResults(),
    authenticatorAttachment: c.authenticatorAttachment ?? undefined,
  };
}

export function inloggningSomJson(c: PublicKeyCredential): Record<string, unknown> {
  const r = c.response as AuthenticatorAssertionResponse;
  return {
    id: c.id,
    rawId: tillBase64url(c.rawId),
    type: c.type,
    response: {
      clientDataJSON: tillBase64url(r.clientDataJSON),
      authenticatorData: tillBase64url(r.authenticatorData),
      signature: tillBase64url(r.signature),
      userHandle: r.userHandle ? tillBase64url(r.userHandle) : undefined,
    },
    clientExtensionResults: c.getClientExtensionResults(),
    authenticatorAttachment: c.authenticatorAttachment ?? undefined,
  };
}

// -- flödena -------------------------------------------------------------------

/** Om webbläsaren kan använda en passkey här: WebAuthn och en säker origin (HTTPS). */
export function passkeyStod(): boolean {
  return (
    typeof window !== "undefined" &&
    window.isSecureContext &&
    typeof window.PublicKeyCredential === "function" &&
    !!navigator.credentials
  );
}

/** Om servern tar emot passkeys (`WEBAUTHN_RP_ID` och `WEBAUTHN_ORIGIN` satta). */
export async function passkeyPaslagen(): Promise<boolean> {
  try {
    const res = await fetch(`${API_URL}/api/v1/auth/passkey/config`);
    if (!res.ok) return false;
    return !!(await res.json()).enabled;
  } catch {
    return false;
  }
}

/** Ett avbrutet val (användaren tryckte Avbryt) är inget fel att visa. */
export function arAvbrutet(e: unknown): boolean {
  return e instanceof DOMException && (e.name === "NotAllowedError" || e.name === "AbortError");
}

/** Loggar in med en passkey och ger serverns svar: samma som lösenordsinloggningens. */
export async function loggaInMedPasskey(): Promise<{ access_token: string; user: { username: string } }> {
  const startRes = await fetch(`${API_URL}/api/v1/auth/passkey/login/options`, { method: "POST" });
  if (!startRes.ok) throw new Error("Inloggning med passkey är inte påslagen.");
  const start: Start = await startRes.json();
  const credential = (await navigator.credentials.get({
    publicKey: hamtaAlternativ(start.options),
  })) as PublicKeyCredential | null;
  if (!credential) throw new Error("Ingen passkey valdes.");
  const res = await fetch(`${API_URL}/api/v1/auth/passkey/login/verify`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ challenge_id: start.challenge_id, credential: inloggningSomJson(credential) }),
  });
  if (res.status === 429) throw new Error("För många försök. Vänta en minut.");
  if (!res.ok) throw new Error("Passkeyn godtogs inte. Logga in med lösenord.");
  return res.json();
}

export const passkeyApi = {
  lista: async (): Promise<Passkeylista> => {
    const { data } = await apiClient.get<Passkeylista>("/api/v1/auth/passkeys");
    return data;
  },
  registrera: async (namn: string): Promise<Passkey> => {
    const { data: start } = await apiClient.post<Start>("/api/v1/auth/passkey/register/options");
    const credential = (await navigator.credentials.create({
      publicKey: skapaAlternativ(start.options),
    })) as PublicKeyCredential | null;
    if (!credential) throw new Error("Ingen passkey skapades.");
    const { data } = await apiClient.post<Passkey>("/api/v1/auth/passkey/register/verify", {
      challenge_id: start.challenge_id,
      credential: registreringSomJson(credential),
      name: namn,
    });
    return data;
  },
  taBort: async (id: string): Promise<Passkey> => {
    const { data } = await apiClient.post<Passkey>(`/api/v1/auth/passkeys/${id}/revoke`);
    return data;
  },
};

/** Ett förslag på namn: vilken sorts enhet passkeyn skapas på. */
export function forslagNamn(ua: string = typeof navigator === "undefined" ? "" : navigator.userAgent): string {
  if (/iPhone/.test(ua)) return "iPhone";
  if (/iPad/.test(ua)) return "iPad";
  if (/Android/.test(ua)) return "Android";
  if (/Macintosh/.test(ua)) return "Mac";
  if (/Windows/.test(ua)) return "Windows";
  if (/Linux/.test(ua)) return "Linux";
  return "Passkey";
}

/** Rubrikens status i vyn Inloggning (`installningar.inloggning`). */
export function passkeyStatus(
  lista: Passkeylista | undefined,
  isError: boolean,
): { text: string; lage: "normal" | "klart" | "fel" | "tomt" } {
  if (isError) return { text: "kunde inte läsas", lage: "fel" };
  if (!lista) return { text: "hämtar…", lage: "normal" };
  if (!lista.enabled) return { text: "passkeys avstängda", lage: "tomt" };
  const n = lista.passkeys.length;
  if (n === 0) return { text: "ingen passkey", lage: "normal" };
  return { text: `${n} passkey${n === 1 ? "" : "s"}`, lage: "klart" };
}

/** Ett datum ur serverns ISO-tid, kort och svenskt. */
export function kortDatum(iso: string | null): string {
  if (!iso) return "aldrig";
  const d = new Date(iso.endsWith("Z") || /[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);
  return d.toLocaleDateString("sv-SE", { year: "numeric", month: "short", day: "numeric" });
}
