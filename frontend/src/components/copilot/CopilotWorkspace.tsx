/**
 * Purpose:
 *   Main Copilot Workspace combining the SSE streaming prompt composer, curated
 *   executive quick prompts, live inspectable AnswerCards, synced Anomalies Quick-Rail,
 *   and the slide-over SQL & FinOps Diff Drawer.
 */
import { useCallback, useEffect, useRef } from "react";
import {
  ArrowUp,
  Eye,
  EyeOff,
  Globe2,
  MessageSquareText,
  Sparkles,
  Square,
  Trash2,
} from "lucide-react";

import { AnswerCard } from "@/components/copilot/AnswerCard";
import { AnomaliesQuickRail } from "@/components/copilot/AnomaliesQuickRail";
import { STAGE_GUIDE } from "@/components/copilot/pipeline";
import { SqlFinOpsDrawer } from "@/components/copilot/SqlFinOpsDrawer";
import { PersonaAvatar } from "@/components/layout/PersonaSwitcher";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { PageHeader } from "@/components/ui/page-header";
import { streamCopilotChat } from "@/lib/sseClient";
import { cn } from "@/lib/utils";
import { useCockpitStore } from "@/stores/cockpitStore";
import type { AnomalyAlertItem } from "@/types/api";
import { getPersonaDefinition } from "@/types/personas";
import { LANGGRAPH_STAGES } from "@/types/sse";

const CURATED_QUICK_PROMPTS: readonly string[] = [
  "Compare APAC gross margin vs EMEA and NA in November 2026",
  "Why did EMEA stockout rate spike in November 2026?",
  "Show top NA product categories during the November 2026 demand surge",
  "List top 10 customers by net revenue with email",
];

function PipelineExplainer(): React.ReactElement {
  return (
    <Card className="overflow-hidden">
      <div className="border-b border-line/80 px-5 pt-5 pb-4 sm:px-6">
        <h2 className="font-display text-[1.125rem] font-semibold text-ink">
          Seven checkpoints between your question and the answer
        </h2>
        <p className="mt-1 max-w-[70ch] text-[0.8125rem] leading-relaxed text-ink-3">
          Ask a question or pick a suggestion above. You can watch each
          checkpoint run live, then inspect the SQL, the reasoning trace, and the
          signed audit receipt.
        </p>
      </div>
      <ol className="grid gap-x-8 gap-y-1 px-5 py-4 sm:px-6 md:grid-cols-2">
        {LANGGRAPH_STAGES.map((stage, idx) => {
          const isSeal = stage.id === "audit_and_cache";
          return (
            <li key={stage.id} className="flex gap-3.5 py-2.5">
              <span
                className={cn(
                  "mt-0.5 inline-flex size-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold tabular ring-1",
                  isSeal
                    ? "bg-brass-soft text-brass-ink ring-brass/25"
                    : "bg-verdigris-soft text-verdigris-ink ring-verdigris/15",
                )}
                aria-hidden="true"
              >
                {idx + 1}
              </span>
              <div className="min-w-0">
                <p className="text-[0.8125rem] font-semibold text-ink">
                  {stage.label}
                </p>
                <p className="mt-0.5 text-[0.8125rem] leading-relaxed text-ink-3">
                  {STAGE_GUIDE[stage.id]}
                </p>
              </div>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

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
  const drawerTurn = turns.find((t) => t.id === sqlDrawerTurnId) ?? null;
  const persona = getPersonaDefinition(activePersona);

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
      <div className="space-y-6 lg:space-y-8">
        <PageHeader
          icon={MessageSquareText}
          title="Copilot"
          description="Ask about sales, margin, inventory, and customers in plain language. Every answer is checked against your access before you see it."
        />

        <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_20rem] 2xl:grid-cols-[minmax(0,1fr)_22rem]">
          {/* Conversation column */}
          <div className="min-w-0 space-y-6">
            {/* Composer */}
            <section aria-label="Ask a question" className="space-y-3">
              <form
                onSubmit={handleFormSubmit}
                className={cn(
                  "group/composer relative rounded-panel border bg-surface shadow-lift transition-[border-color,box-shadow] duration-200",
                  "border-line/90 focus-within:border-verdigris/45 focus-within:shadow-[0_0_0_4px_rgb(11_122_114/0.10),0_18px_40px_-18px_rgb(15_30_46/0.28)]",
                )}
              >
                <label htmlFor="copilot-prompt-input" className="sr-only">
                  Ask SentinelBI an analytical question
                </label>
                <textarea
                  id="copilot-prompt-input"
                  rows={3}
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
                  placeholder="Ask a governed retail BI question, for example: compare APAC gross margin vs EMEA in November 2026"
                  className="block max-h-64 min-h-[5.75rem] w-full resize-none rounded-t-panel bg-transparent px-5 pt-4 pb-2 text-[0.9375rem] leading-relaxed text-ink [field-sizing:content] placeholder:text-ink-4 focus:outline-none sm:px-6 sm:pt-5"
                />
                <div className="flex flex-wrap items-center justify-between gap-3 px-3 pt-1 pb-3 sm:px-4">
                  <div className="flex min-w-0 flex-wrap items-center gap-1.5 pl-1.5 text-xs text-ink-3">
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-surface-sunken py-0.5 pr-2.5 pl-0.5 ring-1 ring-line">
                      <PersonaAvatar persona={persona} size="sm" />
                      <span className="font-medium text-ink-2">
                        {persona.displayName}
                      </span>
                    </span>
                    <span className="hidden items-center gap-1 sm:inline-flex">
                      <Globe2 className="size-3.5" aria-hidden="true" />
                      {persona.allowedRegions}
                    </span>
                    <span className="hidden items-center gap-1 sm:inline-flex">
                      {persona.piiCleared ? (
                        <Eye className="size-3.5" aria-hidden="true" />
                      ) : (
                        <EyeOff className="size-3.5" aria-hidden="true" />
                      )}
                      {persona.piiCleared ? "PII visible" : "PII masked"}
                    </span>
                  </div>

                  <div className="ml-auto flex items-center gap-3">
                    <span className="hidden text-xs text-ink-4 md:inline">
                      <kbd className="font-sans font-medium text-ink-3">Enter</kbd> to
                      run,{" "}
                      <kbd className="font-sans font-medium text-ink-3">Shift + Enter</kbd>{" "}
                      for a new line
                    </span>
                    {activeTurn ? (
                      <Button
                        type="button"
                        variant="danger"
                        onClick={handleStopStreaming}
                      >
                        <Square className="size-3 fill-current" aria-hidden="true" />
                        Stop
                      </Button>
                    ) : (
                      <Button type="submit" disabled={!draftPrompt.trim()}>
                        Run query
                        <ArrowUp aria-hidden="true" />
                      </Button>
                    )}
                  </div>
                </div>
              </form>

              {/* Curated quick prompts */}
              <div
                className="flex flex-wrap items-center gap-2"
                aria-label="Curated analytical prompts"
                role="group"
              >
                <span className="mr-0.5 inline-flex items-center gap-1.5 text-xs font-medium text-ink-3">
                  <Sparkles className="size-3.5 text-verdigris" aria-hidden="true" />
                  Try
                </span>
                {CURATED_QUICK_PROMPTS.map((chip) => (
                  <button
                    key={chip}
                    type="button"
                    disabled={Boolean(activeTurn)}
                    onClick={() => handleQuickPrompt(chip)}
                    className="rounded-full border border-line/90 bg-surface/80 px-3.5 py-1.5 text-left text-[0.8125rem] leading-snug text-ink-2 shadow-hairline transition-[border-color,background-color,color,transform] duration-150 hover:-translate-y-px hover:border-verdigris/35 hover:bg-surface hover:text-ink focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-verdigris disabled:pointer-events-none disabled:opacity-45"
                  >
                    {chip}
                  </button>
                ))}
              </div>
            </section>

            {/* Anomalies strip (< xl) */}
            <div className="xl:hidden">
              <AnomaliesQuickRail variant="strip" onInvestigate={handleInvestigate} />
            </div>

            {/* Answers */}
            {turns.length === 0 ? (
              <PipelineExplainer />
            ) : (
              <section aria-label="Answers" className="space-y-4">
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-[0.8125rem] font-semibold text-ink-2">
                    Answers{" "}
                    <span className="font-normal text-ink-3 tabular">
                      ({turns.length})
                    </span>
                  </h2>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={clearTurns}
                    disabled={Boolean(activeTurn)}
                  >
                    <Trash2 aria-hidden="true" />
                    Clear history
                  </Button>
                </div>
                <div className="space-y-5">
                  {turns.map((turn) => (
                    <AnswerCard
                      key={turn.id}
                      turn={turn}
                      onOpenSqlDrawer={(id) => openSqlDrawer(id)}
                    />
                  ))}
                </div>
              </section>
            )}
          </div>

          {/* Synced Proactive Anomalies Quick-Rail (≥ xl) */}
          <aside className="hidden xl:block">
            <div className="sticky top-24">
              <AnomaliesQuickRail onInvestigate={handleInvestigate} />
            </div>
          </aside>
        </div>
      </div>

      {/* Slide-over SQL & FinOps Diff Drawer */}
      <SqlFinOpsDrawer turn={drawerTurn} onClose={() => openSqlDrawer(null)} />
    </>
  );
}
