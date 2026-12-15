/**
 * Purpose:
 *   Zero-DevTools workspace authentication dialog for staging/production deployments
 *   where `REQUIRE_API_AUTH=true`.
 *
 * Responsibilities:
 *   - Automatically opens when the backend requires Bearer authentication and no valid
 *     signed token exists for the active persona.
 *   - Supports Workspace Passcode exchange (`POST /api/v1/auth/session`) issuing signed
 *     persona tokens for seamless persona switching, plus a Bearer Token paste fallback.
 */
import { useEffect, useState } from "react";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  LogOut,
  ShieldCheck,
  X,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useAuthStatus } from "@/hooks/useCockpitQueries";
import {
  AUTH_REQUIRED_EVENT,
  clearSessionTokens,
  createAuthSession,
  getBearerToken,
  isTokenValid,
  parsePersonaToken,
  storeSessionTokens,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import { PERSONAS, type PersonaId } from "@/types/personas";

export function AuthGateModal(): React.ReactElement | null {
  const queryClient = useQueryClient();
  const authStatus = useAuthStatus();
  const activePersona = useCockpitStore((s) => s.activePersona);
  const authModalOpen = useCockpitStore((s) => s.authModalOpen);
  const authVersion = useCockpitStore((s) => s.authVersion);
  const setActivePersona = useCockpitStore((s) => s.setActivePersona);
  const setAuthModalOpen = useCockpitStore((s) => s.setAuthModalOpen);
  const bumpAuthVersion = useCockpitStore((s) => s.bumpAuthVersion);

  const authRequired = authStatus.data?.auth_required ?? false;
  const passcodeEnabled = authStatus.data?.passcode_login_enabled ?? false;

  const activeToken = getBearerToken(activePersona);
  const hasValidToken = Boolean(activeToken);
  const mustSignIn = authRequired && !hasValidToken;
  const open = mustSignIn || authModalOpen;

  const [mode, setMode] = useState<"passcode" | "token">(
    passcodeEnabled ? "passcode" : "token",
  );
  const [selectedPersona, setSelectedPersona] =
    useState<PersonaId>(activePersona);
  const [passcode, setPasscode] = useState("");
  const [showPasscode, setShowPasscode] = useState(false);
  const [rawToken, setRawToken] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    setMode(passcodeEnabled ? "passcode" : "token");
  }, [passcodeEnabled]);

  useEffect(() => {
    setSelectedPersona(activePersona);
  }, [activePersona]);

  useEffect(() => {
    const onAuthRequired = () => {
      clearSessionTokens();
      bumpAuthVersion();
      setErrorMsg("Your session expired or lacks authorization. Please sign in again.");
      setAuthModalOpen(true);
    };
    window.addEventListener(AUTH_REQUIRED_EVENT, onAuthRequired);
    return () => {
      window.removeEventListener(AUTH_REQUIRED_EVENT, onAuthRequired);
    };
  }, [bumpAuthVersion, setAuthModalOpen]);

  // Keep `authVersion` referenced so token expiry/session state re-renders immediately.
  const currentParsed =
    authVersion >= 0 && activeToken ? parsePersonaToken(activeToken) : null;
  const currentExpiresAt = currentParsed?.expiresAt ?? null;

  useEffect(() => {
    if (!authRequired || currentExpiresAt === null) {
      return;
    }
    const msUntilInvalid = Math.max(0, currentExpiresAt * 1000 - Date.now() - 10_000);
    const delayMs = Math.min(msUntilInvalid, 2_147_483_647);
    const timer = window.setTimeout(() => {
      clearSessionTokens();
      bumpAuthVersion();
      setErrorMsg("Your session expired. Please sign in again.");
      setAuthModalOpen(true);
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [authRequired, bumpAuthVersion, currentExpiresAt, setAuthModalOpen]);

  if (!authStatus.data?.auth_required && !authModalOpen) {
    return null;
  }

  async function handlePasscodeSubmit(
    e: React.FormEvent<HTMLFormElement>,
  ): Promise<void> {
    e.preventDefault();
    const cleaned = passcode.trim();
    if (!cleaned) {
      setErrorMsg("Enter the workspace passcode.");
      return;
    }
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const session = await createAuthSession(cleaned, selectedPersona);
      storeSessionTokens(session.token, session.persona_tokens);
      setActivePersona(selectedPersona);
      bumpAuthVersion();
      setPasscode("");
      setAuthModalOpen(false);
      await queryClient.invalidateQueries();
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Failed to verify workspace passcode.",
      );
    } finally {
      setSubmitting(false);
    }
  }

  async function handleTokenSubmit(
    e: React.FormEvent<HTMLFormElement>,
  ): Promise<void> {
    e.preventDefault();
    const cleaned = rawToken.trim();
    const parsed = parsePersonaToken(cleaned);
    if (!parsed || !isTokenValid(cleaned)) {
      setErrorMsg(
        "Token is malformed or expired. Expected a valid `<persona>.<exp>.<sig>` token.",
      );
      return;
    }
    const matchingPersona = PERSONAS.find((p) => p.id === parsed.persona)?.id;
    if (!matchingPersona) {
      setErrorMsg(
        `Token persona '${parsed.persona}' is not one of the cockpit personas.`,
      );
      return;
    }
    setErrorMsg(null);
    storeSessionTokens(cleaned, { [matchingPersona]: cleaned });
    setActivePersona(matchingPersona);
    bumpAuthVersion();
    setRawToken("");
    setAuthModalOpen(false);
    await queryClient.invalidateQueries();
  }

  async function handleSignOut(): Promise<void> {
    clearSessionTokens();
    useCockpitStore.getState().clearTurns();
    bumpAuthVersion();
    setErrorMsg(null);
    setAuthModalOpen(authRequired);
    await queryClient.cancelQueries();
    queryClient.removeQueries({
      predicate: (query) => query.queryKey[0] !== "auth" && query.queryKey[0] !== "system",
    });
  }

  return (
    <DialogPrimitive.Root
      open={open}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && mustSignIn) return;
        setAuthModalOpen(nextOpen);
      }}
    >
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-[#0b1f30]/45 backdrop-blur-[4px] data-[state=closed]:animate-fade-out data-[state=open]:animate-fade-in" />
        <DialogPrimitive.Content
          onEscapeKeyDown={(e) => {
            if (mustSignIn) e.preventDefault();
          }}
          onPointerDownOutside={(e) => {
            if (mustSignIn) e.preventDefault();
          }}
          className="fixed top-1/2 left-1/2 z-50 w-[min(28rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-white/75 bg-surface p-6 shadow-float outline-none"
        >
          <div className="flex items-start justify-between gap-3">
            <div className="flex items-center gap-3">
              <div className="flex size-10 shrink-0 items-center justify-center rounded-xl bg-verdigris-soft text-verdigris-ink ring-1 ring-verdigris/20 ring-inset">
                <ShieldCheck className="size-5" aria-hidden="true" />
              </div>
              <div>
                <DialogPrimitive.Title className="font-display text-base font-semibold text-ink">
                  SentinelBI Workspace Access
                </DialogPrimitive.Title>
                <DialogPrimitive.Description className="text-xs text-ink-3">
                  {mustSignIn
                    ? "Sign in to issue an RBAC-scoped Bearer session."
                    : "Manage your signed persona session."}
                </DialogPrimitive.Description>
              </div>
            </div>
            {!mustSignIn && (
              <DialogPrimitive.Close
                aria-label="Close sign-in dialog"
                className="inline-flex size-8 items-center justify-center rounded-lg text-ink-3 transition-colors hover:bg-surface-hover hover:text-ink focus-visible:outline-2 focus-visible:outline-verdigris"
              >
                <X className="size-4" aria-hidden="true" />
              </DialogPrimitive.Close>
            )}
          </div>

          {hasValidToken && currentParsed && (
            <div className="mt-4 flex items-center justify-between gap-2 rounded-xl border border-verdigris/25 bg-verdigris-soft/50 px-3.5 py-2.5 text-xs">
              <div className="flex min-w-0 items-center gap-2 text-verdigris-ink">
                <CheckCircle2 className="size-4 shrink-0" aria-hidden="true" />
                <div className="min-w-0">
                  <p className="truncate font-semibold">
                    Signed in as {currentParsed.persona}
                  </p>
                  <p className="text-[0.6875rem] opacity-85">
                    Expires{" "}
                    {new Date(currentParsed.expiresAt * 1000).toLocaleTimeString(
                      [],
                      { hour: "2-digit", minute: "2-digit" },
                    )}
                  </p>
                </div>
              </div>
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => void handleSignOut()}
              >
                <LogOut className="size-3.5" aria-hidden="true" />
                Sign out
              </Button>
            </div>
          )}

          <div className="mt-4 flex gap-1.5 rounded-xl bg-surface-sunken p-1 ring-1 ring-line ring-inset">
            {passcodeEnabled && (
              <button
                type="button"
                onClick={() => {
                  setMode("passcode");
                  setErrorMsg(null);
                }}
                className={cn(
                  "flex-1 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                  mode === "passcode"
                    ? "bg-surface text-ink shadow-hairline"
                    : "text-ink-3 hover:text-ink",
                )}
              >
                Workspace Passcode
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                setMode("token");
                setErrorMsg(null);
              }}
              className={cn(
                "flex-1 rounded-lg px-3 py-1.5 text-xs font-medium transition-colors",
                mode === "token"
                  ? "bg-surface text-ink shadow-hairline"
                  : "text-ink-3 hover:text-ink",
              )}
            >
              Bearer Token
            </button>
          </div>

          {errorMsg && (
            <div
              role="alert"
              className="mt-3 rounded-xl border border-danger/25 bg-danger-soft px-3.5 py-2.5 text-xs text-danger-ink"
            >
              {errorMsg}
            </div>
          )}

          {mode === "passcode" && passcodeEnabled ? (
            <form
              onSubmit={(e) => void handlePasscodeSubmit(e)}
              className="mt-4 space-y-3.5"
            >
              <div className="space-y-1.5">
                <label
                  htmlFor="auth-persona-select"
                  className="block text-xs font-medium text-ink-2"
                >
                  Starting Persona
                </label>
                <Select
                  value={selectedPersona}
                  onValueChange={(v) => setSelectedPersona(v as PersonaId)}
                >
                  <SelectTrigger id="auth-persona-select" className="w-full">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {PERSONAS.map((p) => (
                      <SelectItem key={p.id} value={p.id}>
                        <span className="font-medium">{p.displayName}</span>
                        <span className="ml-1.5 text-xs text-ink-3">
                          ({p.allowedRegions})
                        </span>
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="auth-passcode-input"
                  className="block text-xs font-medium text-ink-2"
                >
                  Workspace Passcode
                </label>
                <div className="relative">
                  <input
                    id="auth-passcode-input"
                    type={showPasscode ? "text" : "password"}
                    autoComplete="current-password"
                    value={passcode}
                    onChange={(e) => setPasscode(e.target.value)}
                    placeholder="Enter workspace passcode"
                    className="h-10 w-full rounded-xl border border-line-strong/80 bg-surface pr-10 pl-3.5 text-sm text-ink placeholder:text-ink-4 focus:border-verdigris focus:outline-none"
                    autoFocus
                  />
                  <button
                    type="button"
                    aria-label={showPasscode ? "Hide passcode" : "Show passcode"}
                    onClick={() => setShowPasscode((prev) => !prev)}
                    className="absolute top-1/2 right-2.5 -translate-y-1/2 rounded-md p-1 text-ink-3 hover:text-ink"
                  >
                    {showPasscode ? (
                      <EyeOff className="size-4" aria-hidden="true" />
                    ) : (
                      <Eye className="size-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </div>

              <div className="flex items-center justify-between pt-1">
                <Badge variant="outline">12h signed session</Badge>
                <Button type="submit" disabled={submitting}>
                  {submitting ? (
                    <>
                      <Loader2
                        className="size-4 animate-spin"
                        aria-hidden="true"
                      />
                      Signing in…
                    </>
                  ) : (
                    <>
                      <KeyRound className="size-4" aria-hidden="true" />
                      Sign in
                    </>
                  )}
                </Button>
              </div>
            </form>
          ) : (
            <form
              onSubmit={(e) => void handleTokenSubmit(e)}
              className="mt-4 space-y-3.5"
            >
              <div className="space-y-1.5">
                <label
                  htmlFor="auth-bearer-input"
                  className="block text-xs font-medium text-ink-2"
                >
                  Signed Persona Bearer Token
                </label>
                <textarea
                  id="auth-bearer-input"
                  rows={3}
                  value={rawToken}
                  onChange={(e) => setRawToken(e.target.value)}
                  placeholder="Global_VP.1765800000.abcdef..."
                  className="w-full rounded-xl border border-line-strong/80 bg-surface p-3 font-mono text-xs text-ink placeholder:text-ink-4 focus:border-verdigris focus:outline-none"
                />
              </div>
              <div className="flex items-center justify-between pt-1">
                <span className="text-[0.6875rem] text-ink-3">
                  Stored in sessionStorage only
                </span>
                <Button type="submit">
                  <KeyRound className="size-4" aria-hidden="true" />
                  Apply token
                </Button>
              </div>
            </form>
          )}
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}
