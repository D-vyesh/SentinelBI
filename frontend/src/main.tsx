/**
 * Purpose:
 *   Mounts the SentinelBI React 19 application root with TanStack Query context.
 *
 * Responsibilities:
 *   - Initializes the shared `QueryClient` instance and wraps `<App />` in `StrictMode`.
 *   - Loads self-hosted Instrument Sans / JetBrains Mono variable fonts and the global
 *     Tailwind CSS v4 design tokens from `./index.css`.
 *
 * Dependencies:
 *   - `react`, `react-dom/client`, `@tanstack/react-query`, and `./App`.
 */
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import "@fontsource-variable/instrument-sans/standard.css";
import "@fontsource-variable/jetbrains-mono";

import App from "./App";
import "./index.css";

const queryClient = new QueryClient();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
