import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { InloggningVy } from "@/components/skal/InloggningVy";
import {
  forslagNamn,
  franBase64url,
  hamtaAlternativ,
  passkeyStatus,
  skapaAlternativ,
  tillBase64url,
} from "@/lib/passkey";
import { allaVyer } from "@/lib/skal/vyer";

/** Passkeys (issue #86): vyn Inloggning och omvandlingen till och från WebAuthn. */

const get = vi.fn();
const post = vi.fn();
vi.mock("@/lib/api", () => ({
  default: { get: (...a: unknown[]) => get(...a), post: (...a: unknown[]) => post(...a) },
}));

const PASSKEY = {
  id: "pk1",
  name: "iPhone",
  created_by: "admin",
  created_at: "2026-12-01T10:00:00+00:00",
  last_used_at: null,
  revoked_at: null,
};

function visa() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <InloggningVy titel="Inloggning" variant="desktop" />
    </QueryClientProvider>,
  );
}

describe("base64url", () => {
  it("går fram och tillbaka utan utfyllnad", () => {
    const bytes = new Uint8Array([0, 1, 250, 251, 252, 253, 254, 255]);
    const s = tillBase64url(bytes.buffer);
    expect(s).not.toMatch(/[+/=]/);
    expect(new Uint8Array(franBase64url(s))).toEqual(bytes);
  });
});

describe("serverns alternativ", () => {
  it("gör om utmaning, användar-id och uteslutna nycklar till bytes", () => {
    const o = skapaAlternativ({
      challenge: "AQID",
      rp: { id: "bok.example", name: "Bok" },
      user: { id: "BAUG", name: "admin", displayName: "admin" },
      pubKeyCredParams: [{ type: "public-key", alg: -7 }],
      excludeCredentials: [{ id: "BwgJ", type: "public-key", transports: ["internal"] }],
    });
    expect(new Uint8Array(o.challenge as ArrayBuffer)).toEqual(new Uint8Array([1, 2, 3]));
    expect(new Uint8Array(o.user.id as ArrayBuffer)).toEqual(new Uint8Array([4, 5, 6]));
    expect(new Uint8Array(o.excludeCredentials![0].id as ArrayBuffer)).toEqual(new Uint8Array([7, 8, 9]));
    expect(o.rp.id).toBe("bok.example");
  });

  it("inloggningen behöver inga tillåtna nycklar (upptäckbara passkeys)", () => {
    const o = hamtaAlternativ({ challenge: "AQID", rpId: "bok.example" });
    expect(o.allowCredentials).toBeUndefined();
    expect(o.rpId).toBe("bok.example");
  });
});

describe("status och namn", () => {
  it("säger hur många passkeys som finns", () => {
    expect(passkeyStatus(undefined, true).lage).toBe("fel");
    expect(passkeyStatus({ enabled: false, passkeys: [] }, false).text).toBe("passkeys avstängda");
    expect(passkeyStatus({ enabled: true, passkeys: [] }, false).text).toBe("ingen passkey");
    expect(passkeyStatus({ enabled: true, passkeys: [PASSKEY] }, false).text).toBe("1 passkey");
  });

  it("föreslår enhetens namn", () => {
    expect(forslagNamn("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)")).toBe("iPhone");
    expect(forslagNamn("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)")).toBe("Mac");
  });
});

describe("InloggningVy", () => {
  beforeEach(() => {
    get.mockReset();
    post.mockReset();
  });

  it("ligger under Inställningar och chattar i Verifikationers", () => {
    const vy = allaVyer().find((v) => v.key === "installningar.inloggning");
    expect(vy).toMatchObject({ sida: "installningar", slug: "inloggning", trad: "bocker.verifikationer" });
  });

  it("säger att passkeys är avstängda när servern inte tar emot dem", async () => {
    get.mockResolvedValue({ data: { enabled: false, passkeys: [] } });
    visa();
    expect(await screen.findByText(/Passkeys är avstängda på servern/)).toBeTruthy();
  });

  it("listar passkeys och tar bort en efter bekräftelse", async () => {
    get.mockResolvedValue({ data: { enabled: true, passkeys: [PASSKEY] } });
    post.mockResolvedValue({ data: { ...PASSKEY, revoked_at: "2026-12-02T10:00:00+00:00" } });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    visa();
    expect(await screen.findByText("iPhone")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ta bort" }));
    await waitFor(() => expect(post).toHaveBeenCalledWith("/api/v1/auth/passkeys/pk1/revoke"));
  });

  it("erbjuder inte att skapa en passkey utan HTTPS", async () => {
    get.mockResolvedValue({ data: { enabled: true, passkeys: [] } });
    visa();
    expect(await screen.findByText(/kan inte skapa en passkey här/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Lägg till passkey" })).toBeNull();
  });
});
