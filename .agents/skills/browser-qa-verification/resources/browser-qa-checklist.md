# SentinelBI Browser QA Checklist

Provide these verification gates to the `browser` subagent:

1. **Initial Render & Health**:
   - Page renders target `http://localhost:<PORT>` without blank screens or uncaught React/runtime error boundaries.
   - Browser console shows `0` uncaught errors (`console.error` / unhandled promise rejections).
   - Network panel shows `0` unexpected `4xx`/`5xx` API failures.
2. **Core BI Interactive Flows**:
   - Natural-language or structured BI query submission updates charts/tables accurately.
   - Empty state, loading spinner/skeleton, and error state render cleanly.
   - Filters, sorting, pagination, and export controls respond cleanly.
3. **Responsive Layout & Visual Polish**:
   - Check desktop (`1440x900`) and narrow/mobile (`390x844`) viewports for clipped labels, overlapping chart legends, or horizontal overflow.
4. **Recording & Evidence**:
   - Capture final Browser QA Recording / screenshots covering happy-path and edge-case flows for Human-in-the-Loop approval.
