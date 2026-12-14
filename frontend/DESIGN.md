# SentinelBI cockpit design system

This is the visual language for the React cockpit. The tokens live in `src/index.css`. The primitives live in `src/components/ui/`.

## Idea

SentinelBI is a governed BI tool. Every answer passes access checks and ends up sealed in a hash-chained ledger. The interface leans into that "chain of custody":

- **Verdigris** (`--verdigris #0b7a72`) is the brand colour. It also means *trusted / verified*: primary actions, passed checkpoints and the intact hash chain.
- **Brass** (`--brass #a8742a`) means *sealed / certified*. It appears only on the audit seal: the final pipeline checkpoint, the audit receipt and the ledger `entry_hash`.
- **Harbour navy** (`--rail #0b1f30`) is used for the navigation rail and code surfaces. Everything else sits on a cool **porcelain** canvas (`--canvas #f1f4f7`) with white panels.
- The signature element is the 7-checkpoint pipeline track (`copilot/StageStepper.tsx`). Keep other decoration quiet so the track stays the thing people notice.

## Colour rules

| Role | Tokens | Use for |
| --- | --- | --- |
| Ink | `ink` → `ink-4` | Text only. `ink-4` is for placeholders and disabled states. |
| Surfaces | `canvas`, `surface`, `surface-sunken`, `surface-hover` | Page, panels, insets, hovers |
| Brand / verified | `verdigris`, `-soft`, `-ink` | Primary buttons, focus ring, passed states |
| Sealed | `brass`, `-soft`, `-ink` | Audit seal only. Never use brass text on white; use `brass-ink`. |
| Status | `danger`, `warning`, `info` (+ `-soft`, `-ink`) | Severity and state. Always pair with a label or icon, never colour alone. |

Every text/background pair is at least WCAG AA 4.5:1. For text on a `*-soft` fill, use the matching `*-ink` token.

Chart colours come from `ENTERPRISE_PALETTE` in `src/lib/chartBuilder.ts`. That palette was checked for CVD separation and lightness. Assign it in its fixed order, and keep the status hues out of charts.

## Type

- **Instrument Sans Variable** (self-hosted, `wght` + `wdth`) is the UI typeface. The `font-display` utility sets it at 88% width for page titles and headings.
- **JetBrains Mono Variable** is for SQL, hashes, IDs and persona codes. Nothing else.
- Base size is 14px with 1.55 line height. Page titles are 26–30px. Section titles are 15px semibold. Use the `tabular` utility on any numbers that line up in columns.
- Use sentence case everywhere. No all-caps eyebrow labels.

## Shape and depth

- Radii are `rounded-md` for controls, `rounded-xl` for insets and `rounded-panel` (18px) for cards. Radius follows hierarchy: bigger containers get rounder corners.
- Shadows are navy-tinted and layered: `shadow-hairline` < `shadow-panel` < `shadow-lift` < `shadow-float`. `shadow-gloss` adds the inner highlight on primary buttons.
- The `glass` utility (a frosted surface) is reserved for things that float over content: the sticky top bar and the mobile tab bar.

## Primitives (`src/components/ui`)

`Button`, `Badge` (with an optional `dot`), `Card` + `Inset`, `Tabs`, `SegmentedControl`, `Select`, `DropdownMenu`, `Sheet`, `PageHeader`, `CopyButton`, and the states `Skeleton`, `EmptyState` and `ErrorState`. Build new views from these before adding one-off styles.

## Layout and breakpoints

| Width | Navigation | Notes |
| --- | --- | --- |
| < 640 (`sm`) | Bottom tab bar, compact persona button | The pipeline shows dots only |
| 640–1023 | Bottom tab bar, full persona button | API status appears in the top bar. Lint findings become a table from 768 (`md`). |
| ≥ 1024 (`lg`) | Fixed navy rail (`--sidebar-width`) | The content column starts beside the rail |
| ≥ 1280 (`xl`) | Rail | Copilot anomaly rail, two-column anomaly cards, audit ledger table (cards below this width), side-by-side governance scorecard |

Main content is capped at 90rem. Query result tables stay tables at every width and scroll sideways.

## Motion

Motion responds to what the user does: menus pop, the sheet slides, tabs fade. The only ambient motion is a running checkpoint's pulse and the narrative caret, which show live progress. `prefers-reduced-motion` turns all of it off.
