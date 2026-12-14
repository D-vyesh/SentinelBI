/**
 * Purpose:
 *   Main Copilot Workspace combining the SSE streaming prompt composer, curated
 *   executive quick prompts, live inspectable AnswerCards, synced Anomalies Quick-Rail,
 *   and the slide-over SQL & FinOps Diff Drawer.
 */
import { useCallback, useEffect, useRef } from "react";
import {
  Send,
  Sparkles,
  Square,
  Trash2,
} from "lucide-react";

import { AnswerCard } from "@/components/copilot/AnswerCard";
import { AnomaliesQuickRail } from "@/components/copilot/AnomaliesQuickRail";
import { SqlFinOpsDrawer } from "@/components/copilot/SqlFinOpsDrawer";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { streamCopilotChat } from "@/lib/sseClient";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { AnomalyAlertItem } from "@/types/api";

const CURATED_QUICK_PROMPTS: readonly string[] = [
  "Compare APAC gross margin vs EMEA and NA in November 2026",
  "Why did EMEA stockout rate spike in November 2026?",
  "Show top NA product categories during the November 2026 demand surge",
  "List top 10 customers by net revenue with email",
];

export function CopilotWorkspace(): React.ReactElement {
  const activePersona = useCockpitStore((s) => s.activePersona);
  const draftPrompt = useCockpitStore((s) => s.draftPrompt);
  const pendingInvestigation = useCockpitStore((s) => s.pendingInvestigation);
  const turns = useCockpitStore((s) => s.turns);
  const sqlDrawerTurnId = useCockpitStore((s) => s.sqlDrawerTurnId);
  const threadId = useCockpitStore((s) => s.threadId);

  const setDraftPrompt = useCockpitStore((s) => s.setDraftPrompt);
  const openSqlDrawer = useCockpitStore((s) => s.openSqlDrawer);
  const clearTurns = useCockpitStore((s) => s.clearTurns);
  const startTurn = useCockpitStore((s) => s.startTurn);
  const applySseEvent = useCockpitStore((s) => s.applySseEvent);
  const failTurn = useCockpitStore((s) => s.failTurn);
  const completeTurn = useCockpitStore((s) => s.completeTurn);
  const investigateAnomaly = useCockpitStore((s) => s.investigateAnomaly);
  const consumePendingInvestigation = useCockpitStore(
    (s) => s.consumePendingInvestigation,
  );

  const abortRef = useRef<AbortController | null>(null);
  const activeTurn = turns.find((t) => t.isStreaming) ?? null;
  const drawerTurn =
    turns.find((t) => t.id === sqlDrawerTurnId) ?? null;

  const submitPrompt = useCallback(
    async (rawPrompt: string) => {
      const cleaned = rawPrompt.trim();
      if (!cleaned) return;

      // Abort any prior in-flight stream before starting a new turn.
      if (abortRef.current) {
        abortRef.current.abort();
      }
      const controller = new AbortController();
      abortRef.current = controller;

      const personaAtSubmit = useCockpitStore.getState().activePersona;
      const turnId = startTurn(cleaned, personaAtSubmit);

      try {
        await streamCopilotChat({
          prompt: cleaned,
          persona: personaAtSubmit,
          threadId,
          signal: controller.signal,
          onEvent: (event) => {
            applySseEvent(turnId, event);
          },
        });
        completeTurn(turnId, false);
      } catch (err) {
        if (controller.signal.aborted) {
          completeTurn(turnId, true);
          return;
        }
        const message =
          err instanceof Error ? err.message : "Unexpected streaming error.";
        failTurn(turnId, message, "network_or_sse_error");
      } finally {
        if (abortRef.current === controller) {
          abortRef.current = null;
        }
      }
    },
    [applySseEvent, completeTurn, failTurn, startTurn, threadId],
  );

  useEffect(() => {
    if (!pendingInvestigation) return;
    const promptToRun = pendingInvestigation.prompt;
    consumePendingInvestigation();
    setDraftPrompt("");
    void submitPrompt(promptToRun);
  }, [consumePendingInvestigation, pendingInvestigation, setDraftPrompt, submitPrompt]);

  useEffect(() => {
    return () => {
      abortRef.current?.abort();
    };
  }, []);

  function handleFormSubmit(e: React.FormEvent<HTMLFormElement>): void {
    e.preventDefault();
    if (!draftPrompt.trim() || activeTurn) return;
    const prompt = draftPrompt;
    setDraftPrompt("");
    void submitPrompt(prompt);
  }

  function handleStopStreaming(): void {
    abortRef.current?.abort();
  }

  function handleQuickPrompt(prompt: string): void {
    if (activeTurn) return;
    setDraftPrompt("");
    void submitPrompt(prompt);
  }

  function handleInvestigate(anomaly: AnomalyAlertItem): void {
    investigateAnomaly(anomaly);
  }

  return (
    <>
      <div className="grid gap-6 lg:grid-cols-12">
        {/* Main Streaming Column */}
        <div className="space-y-6 lg:col-span-8 xl:col-span-9">
          <Card>
            <CardHeader className="pb-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Sparkles
                      className="h-4 w-4 text-primary"
                      aria-hidden="true"
                    />
                    Governed BI Copilot
                  </CardTitle>
                  <CardDescription className="text-xs">
                    Authenticated POST SSE over LangGraph 7-node pipeline ·
                    Active persona:{" "}
                    <span className="font-mono font-medium text-foreground">
                      {activePersona}
                    </span>
                  </CardDescription>
                </div>
                {turns.length > 0 && (
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={clearTurns}
                    disabled={Boolean(activeTurn)}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    Clear History
                  </Button>
                )}
              </div>
            </CardHeader>

            <CardContent className="space-y-3">
              <form onSubmit={handleFormSubmit} className="space-y-3">
                <label htmlFor="copilot-prompt-input" className="sr-only">
                  Ask SentinelBI an analytical question
                </label>
                <div className="flex flex-col gap-2 sm:flex-row">
                  <textarea
                    id="copilot-prompt-input"
                    rows={2}
                    value={draftPrompt}
                    onChange={(e) => setDraftPrompt(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        if (!activeTurn && draftPrompt.trim()) {
                          const p = draftPrompt;
                          setDraftPrompt("");
                          void submitPrompt(p);
                        }
                      }
                    }}
                    placeholder="Ask a governed retail BI question (e.g., Compare APAC gross margin vs EMEA in November 2026)..."
                    className="min-h-[60px] flex-1 resize-y rounded-md border border-border bg-background px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  />
                  <div className="flex shrink-0 items-end gap-2">
                    {activeTurn ? (
                      <Button
                        type="button"
                        variant="outline"
                        onClick={handleStopStreaming}
                        className="border-rose-300 text-rose-700 hover:bg-rose-50"
                      >
                        <Square className="h-3.5 w-3.5 fill-current" />
                        Stop Streaming
                      </Button>
                    ) : (
                      <Button
                        type="submit"
                        disabled={!draftPrompt.trim()}
                        className="w-full sm:w-auto"
                      >
                        <Send className="h-3.5 w-3.5" aria-hidden="true" />
                        Run Query
                      </Button>
                    )}
                  </div>
                </div>
              </form>

              {/* Curated Quick-Prompt Chips */}
              <div
                className="flex flex-wrap items-center gap-1.5"
                aria-label="Curated analytical prompts"
              >
                <span className="mr-1 text-[11px] font-medium text-muted-foreground">
                  Quick prompts:
                </span>
                {CURATED_QUICK_PROMPTS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    disabled={Boolean(activeTurn)}
                    onClick={() => handleQuickPrompt(chip)}
                    className="rounded-full border border-border bg-muted/50 px-3 py-1 text-left text-xs text-foreground transition-colors hover:border-primary/40 hover:bg-muted focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50"
                  >
                    {chip}
                  </button>
                ))}
              </div>
            </CardContent>
          </Card>

          {/* Answer Cards Stream */}
          {turns.length === 0 ? (
            <Card className="border-dashed">
              <CardContent className="flex flex-col items-center justify-center gap-2 py-12 text-center">
                <Sparkles
                  className="h-8 w-8 text-primary/70"
                  aria-hidden="true"
                />
                <h2 className="text-sm font-semibold text-foreground">
                  Ready for Governed Conversational Analytics
                </h2>
                <p className="max-w-lg text-xs text-muted-foreground">
                  Submit a question or pick a quick prompt above to watch the
                  7-node LangGraph pipeline stream FinOps SQL rewrites,
                  FORCE RLS query results, Apache ECharts specs, and HMAC-SHA256
                  audit receipts in real time.
                </p>
              </CardContent>
            </Card>
          ) : (
            <div className="space-y-5">
              {turns.map((turn) => (
                <AnswerCard
                  key={turn.id}
                  turn={turn}
                  onOpenSqlDrawer={(id) => openSqlDrawer(id)}
                />
              ))}
            </div>
          )}
        </div>

        {/* Synced Proactive Anomalies Quick-Rail */}
        <aside className="lg:col-span-4 xl:col-span-3">
          <AnomaliesQuickRail onInvestigate={handleInvestigate} />
        </aside>
      </div>

      {/* Slide-over SQL & FinOps Diff Drawer */}
      <SqlFinOpsDrawer
        turn={drawerTurn}
        onClose={() => openSqlDrawer(null)}
      />
    </>
  );
}
