/**
 * Purpose:
 *   Authenticated POST SSE streaming client built on `fetch` + `ReadableStream` +
 *   `eventsource-parser` v4 (`createParser`).
 *
 * Responsibilities:
 *   - Never uses `window.EventSource` (supports POST JSON body + `x-sentinel-persona` header).
 *   - Decodes UTF-8 chunks incrementally, ignores SSE comment heartbeats (`: ping`),
 *     validates & dispatches typed `SentinelSseEvent` frames, and propagates AbortController
 *     cancellations cleanly.
 */
import { createParser, type EventSourceMessage, type ParseError } from "eventsource-parser";

import {
  clearSessionTokens,
  getBearerToken,
  notifyAuthRequired,
  resolveApiUrl,
} from "@/lib/api";
import type { PersonaId } from "@/types/personas";
import type { SentinelSseEvent } from "@/types/sse";

export interface ChatStreamOptions {
  prompt: string;
  persona: PersonaId;
  threadId?: string;
  signal: AbortSignal;
  onEvent: (event: SentinelSseEvent) => void;
  onParseWarning?: (err: ParseError) => void;
}

const KNOWN_SSE_EVENTS = new Set<SentinelSseEvent["event"]>([
  "stage_update",
  "sql_diff",
  "data_rows",
  "chart_spec",
  "token",
  "audit_receipt",
  "error",
  "done",
]);

function dispatchParsedEvent(
  msg: EventSourceMessage,
  onEvent: (event: SentinelSseEvent) => void,
): void {
  if (!msg.event || !KNOWN_SSE_EVENTS.has(msg.event as SentinelSseEvent["event"])) {
    return;
  }
  const trimmed = msg.data.trim();
  if (!trimmed) {
    return;
  }

  let parsedData: unknown;
  try {
    parsedData = JSON.parse(trimmed);
  } catch {
    onEvent({
      event: "error",
      data: {
        code: "sse_malformed_json",
        message: `Received malformed JSON payload for event '${msg.event}'.`,
      },
    });
    return;
  }

  onEvent({
    event: msg.event as SentinelSseEvent["event"],
    data: parsedData,
  } as SentinelSseEvent);
}

export async function streamCopilotChat({
  prompt,
  persona,
  threadId,
  signal,
  onEvent,
  onParseWarning,
}: ChatStreamOptions): Promise<void> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
    "x-sentinel-persona": persona,
  };
  const bearer = getBearerToken(persona);
  if (bearer) {
    headers.Authorization = `Bearer ${bearer}`;
  }

  const response = await fetch(resolveApiUrl("/api/v1/chat/stream"), {
    method: "POST",
    headers,
    body: JSON.stringify({
      prompt,
      persona,
      ...(threadId ? { thread_id: threadId } : {}),
    }),
    signal,
  });

  if (!response.ok) {
    if (response.status === 401) {
      clearSessionTokens();
      notifyAuthRequired();
    }
    let message = response.statusText || `HTTP ${response.status}`;
    try {
      const errBody = (await response.json()) as Record<string, unknown>;
      if (typeof errBody.detail === "string") {
        message = errBody.detail;
      } else if (typeof errBody.message === "string") {
        message = errBody.message;
      }
    } catch {
      // Non-JSON error response body.
    }
    throw new Error(`Stream request failed (${response.status}): ${message}`);
  }

  if (!response.body) {
    throw new Error("Server returned an empty response stream.");
  }

  const parser = createParser({
    onEvent: (msg) => {
      dispatchParsedEvent(msg, onEvent);
    },
    onComment: () => {
      // Gracefully ignore SSE heartbeat comments such as `: ping`.
    },
    onError: (err) => {
      onParseWarning?.(err);
    },
  });

  const reader = response.body.getReader();
  const decoder = new TextDecoder();

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) {
        const trailing = decoder.decode();
        if (trailing) {
          parser.feed(trailing);
        }
        parser.reset({ consume: true });
        break;
      }
      const chunk = decoder.decode(value, { stream: true });
      if (chunk) {
        parser.feed(chunk);
      }
    }
  } finally {
    reader.releaseLock();
  }
}
