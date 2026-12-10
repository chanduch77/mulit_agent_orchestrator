# Frontend & Design System Spec

Extends [PROJECT_SPEC.md](PROJECT_SPEC.md) and [RAG_SPEC.md](RAG_SPEC.md). This file is the **single source of truth for everything the user sees**. Where it conflicts with the short "Frontend & UI" section in `PROJECT_SPEC.md`, this file wins.

Working product name: **Meridian** (rename by changing `APP_NAME` in `packages/ui/src/brand.ts`; nothing else hard-codes it).

The bar: it must look and feel like a 50-person product design + frontend team built it over a year. Every pixel intentional, every state designed, every number aligned, every motion purposeful. If a detail isn't specified here, choose what Linear, Stripe, Vercel or Arc would do — then make it consistent with this system.

---

## 1. Design principles
1. **Data first, chrome last.** Numbers and charts are the hero. UI chrome is quiet: low-contrast borders, no heavy fills, no decorative gradients on data surfaces.
2. **Calm until it matters.** The screen is still; motion and colour appear only to signal change (a price moves, an agent step completes, a value fails validation).
3. **Trust is visible.** Every number can show where it came from (source, page, quote, quality badge) in one hover or click.
4. **Density with breathing room.** Terminal-grade information density, but with a strict 4px rhythm and generous outer margins.
5. **Keyboard is first-class.** Everything reachable and actionable without a mouse; shortcuts shown in the UI.
6. **One system.** No one-off colours, sizes, shadows or easings. If something new is needed, add a token, then use it.

## 2. Brand & colour

### Forbidden
Do **not** use warm terracotta/clay oranges, beige/cream/parchment backgrounds, or tan neutrals (e.g. `#D97757`, `#CC785C`, `#F0EEE6`, `#FAF9F5`, `#E8E6DC`). No default Tailwind palette classes (`bg-blue-500`, `text-gray-400`…) anywhere in app code — only semantic tokens.

### Identity
"Deep-space instrument panel": near-black obsidian surfaces with a cool blue cast, one luminous signature accent (**Ion** cyan), a secondary **Flux** violet reserved for AI/agent activity, and **Solar** amber reserved for highlights and citations.

### Dark theme (default)
| Token | Hex | Use |
|---|---|---|
| `--bg-canvas` | `#05070C` | App background behind everything |
| `--bg-base` | `#090C13` | Main panes |
| `--bg-raised` | `#0F131C` | Cards, panels |
| `--bg-overlay` | `#151A25` | Popovers, menus, dialogs |
| `--bg-hover` | `#1A2030` | Row/item hover |
| `--bg-active` | `#212839` | Pressed / selected |
| `--border-subtle` | `#171C28` | Dividers inside cards |
| `--border-default` | `#232A3A` | Card and input borders |
| `--border-strong` | `#343D52` | Hover borders, focused containers |
| `--text-primary` | `#ECF0F7` | Headings, values |
| `--text-secondary` | `#A1ABC0` | Body, labels |
| `--text-tertiary` | `#68728A` | Hints, axis labels, timestamps |
| `--text-disabled` | `#434B5E` | Disabled |
| `--ion-500` | `#3DD6F5` | **Primary accent**: primary buttons, focus rings, active nav, selected series |
| `--ion-400` | `#6BE1F8` | Hover |
| `--ion-600` | `#1CB6D6` | Pressed |
| `--ion-950` | `#04161C` | Text on Ion fills |
| `--ion-a12` | `rgba(61,214,245,0.12)` | Subtle accent backgrounds |
| `--flux-500` | `#8F7DFF` | AI/agent only: agent steps, "thinking" states, AI-generated labels |
| `--flux-a14` | `rgba(143,125,255,0.14)` | AI subtle backgrounds |
| `--solar-500` | `#FFC24D` | Citations, search highlights, PDF highlight glow |
| `--solar-a18` | `rgba(255,194,77,0.18)` | Highlight fills |
| `--positive-500` | `#2BD38A` | Gains, "matches", success |
| `--positive-a14` | `rgba(43,211,138,0.14)` | |
| `--negative-500` | `#FF5A6A` | Losses, "differs", errors |
| `--negative-a14` | `rgba(255,90,106,0.14)` | |
| `--warning-500` | `#FFAD1F` | Warnings, stale data |
| `--warning-a14` | `rgba(255,173,31,0.14)` | |

### Light theme
| Token | Hex |
|---|---|
| `--bg-canvas` | `#F4F6FA` |
| `--bg-base` | `#FFFFFF` |
| `--bg-raised` | `#FFFFFF` |
| `--bg-overlay` | `#FFFFFF` |
| `--bg-hover` | `#EEF1F6` |
| `--bg-active` | `#E4E8F0` |
| `--border-subtle` | `#ECEFF4` |
| `--border-default` | `#DDE2EB` |
| `--border-strong` | `#C3CAD8` |
| `--text-primary` | `#0A0E18` |
| `--text-secondary` | `#465067` |
| `--text-tertiary` | `#7A8399` |
| `--text-disabled` | `#B4BBC9` |
| `--ion-500` | `#0A9EC2` (darker for AA contrast on white) |
| `--ion-950` | `#FFFFFF` (text on Ion fills) |
| `--flux-500` | `#6A55F2` |
| `--solar-500` | `#D99100` |
| `--positive-500` | `#0C9A5E` |
| `--negative-500` | `#E0344A` |
| `--warning-500` | `#C77A00` |

Light theme cards use `--shadow-sm` instead of relying on borders alone.

### Colour rules
- Text/background pairs must meet WCAG AA (4.5:1 body, 3:1 large text and UI). Add an automated contrast test over every token pair used.
- Gains/losses **always** pair colour with a sign and arrow glyph (▲ +2.4% / ▼ −1.1%). Provide a **colour-blind mode** (setting) that swaps positive/negative to Ion blue / `#FF9D3D` orange.
- Flux violet means "the AI did this". Never use it for anything else.

### Data-visualisation palette
Categorical (dark; tuned for equal visual weight on `--bg-raised`), in this order:
`#3DD6F5` Ion · `#8F7DFF` Flux · `#FFC24D` Solar · `#2BD38A` Jade · `#FF7AB8` Rose · `#6E9BFF` Cobalt · `#FF8A47` Ember · `#B6E35A` Lime
Light-theme equivalents: `#0A9EC2 #6A55F2 #D99100 #0C9A5E #D94C8E #3E6FE0 #E0662A #6E9E1E`.
- Sequential: Ion ramp from `--bg-raised` to `--ion-400` (7 steps).
- Diverging: `--negative-500` → `--text-tertiary` → `--positive-500`.
- Max 8 series per chart; beyond that group as "Other" or use small multiples.
- Benchmarks (S&P 500, Nifty) are always drawn as a dashed `--text-tertiary` line, never a palette colour.

## 3. Typography
| Role | Font | Notes |
|---|---|---|
| Display (hero, page titles) | **Satoshi** (Fontshare, free licence) variable | Tight tracking |
| UI / body | **Inter** variable | Enable `cv11`, `ss01`, `ss03`; `font-feature-settings` set globally |
| Numbers, tickers, code | **Geist Mono** | Always `tabular-nums`, `slashed-zero` |

Self-host all fonts with `next/font/local`, `display: swap`, preload the two most-used weights only.

| Token | Size / line height | Weight | Tracking | Use |
|---|---|---|---|---|
| `display-xl` | 56 / 60 | 600 | −0.03em | Home hero |
| `display-lg` | 40 / 44 | 600 | −0.025em | Page title |
| `heading-lg` | 24 / 32 | 600 | −0.015em | Section |
| `heading-md` | 18 / 26 | 600 | −0.01em | Card title |
| `heading-sm` | 15 / 22 | 600 | −0.005em | Panel title |
| `body-md` | 14 / 22 | 400 | 0 | Default |
| `body-sm` | 13 / 20 | 400 | 0 | Dense tables, secondary |
| `caption` | 12 / 16 | 500 | 0.01em | Labels, axis |
| `overline` | 11 / 16 | 600 | 0.08em, uppercase | Section eyebrows only |
| `num-xl` | 40 / 44 mono | 500 | −0.02em | KPI values |
| `num-md` | 14 / 20 mono | 500 | 0 | Table numbers |

Rules: max line length 72ch for prose; never use font sizes outside the scale; headings never bold-and-coloured at the same time.

## 4. Space, size, shape, depth
- **Spacing scale (px):** 0, 2, 4, 6, 8, 12, 16, 20, 24, 32, 40, 48, 64, 80, 96. Only these.
- **Control heights:** `sm` 28, `md` 36, `lg` 44. Touch targets ≥ 44 on touch devices.
- **Radius:** `xs` 4 (badges), `sm` 6 (inputs, buttons), `md` 10 (cards), `lg` 14 (dialogs, panels), `xl` 20 (prompt bar), `full`.
- **Borders:** 1px; hairline dividers use `--border-subtle`.
- **Depth (dark):** elevation = lighter surface + border + 1px top inner highlight `inset 0 1px 0 rgba(255,255,255,0.04)`. Shadows only on overlays: `--shadow-overlay: 0 16px 48px -12px rgba(0,0,0,0.6), 0 0 0 1px var(--border-default)`.
- **Depth (light):** `--shadow-sm: 0 1px 2px rgba(10,14,24,0.06), 0 0 0 1px var(--border-default)`; `--shadow-md`, `--shadow-overlay` defined similarly.
- **Focus ring:** `0 0 0 2px var(--bg-base), 0 0 0 4px var(--ion-500)` — on `:focus-visible` only, on every interactive element, never removed.
- **Z-index scale:** base 0, sticky 10, dropdown 40, overlay 50, modal 60, toast 70, tooltip 80, command palette 90.

## 5. Motion system
Library: **Motion** (`motion/react`). All presets live in `packages/ui/src/motion.ts`; components import presets, never inline numbers.

| Token | Value | Use |
|---|---|---|
| `dur-instant` | 80ms | Hover colour, press |
| `dur-fast` | 150ms | Tooltips, small fades |
| `dur-base` | 220ms | Menus, tabs, toggles |
| `dur-slow` | 320ms | Panels, dialogs |
| `dur-story` | 600ms | Chart draw-in, count-ups, hero |
| `ease-standard` | `cubic-bezier(0.2, 0, 0, 1)` | Default |
| `ease-emphasized` | `cubic-bezier(0.3, 0, 0, 1)` | Enter |
| `ease-exit` | `cubic-bezier(0.4, 0, 1, 1)` | Exit (always ~25% faster than enter) |
| `spring-snappy` | `{ stiffness: 520, damping: 38 }` | Toggles, segmented controls, layout shifts |
| `spring-gentle` | `{ stiffness: 260, damping: 30 }` | Panels, shared-element transitions |

Rules:
- Animate only `transform`, `opacity`, `filter: blur()` (sparingly) and `clip-path`. Never width/height/top/left.
- Stagger lists/panels at 40ms per item, capped at 8 items (the rest appear together).
- `prefers-reduced-motion`: replace movement with 120ms opacity fades; disable count-ups (show final value), price flashes become a 1px underline pulse, background effects off. Also a user setting "Reduce motion".
- Nothing animates on first paint of data that's already cached — motion signals *change*, not page loads.
- Loading: show skeleton only if loading exceeds 300ms; once shown, keep it for at least 400ms (no flicker).

### Signature effects (build these as reusable components)
1. **Signal grid** background (home & empty states only): 24px dot grid, dots `--border-default`, radial mask fading from center; a soft Ion glow (blur 120px, 8% opacity) follows the prompt bar.
2. **Prompt bar morph:** on submit, the centered prompt bar uses a shared `layoutId` to glide to the top bar (`spring-gentle`), while the workspace panes slide in from 12px below with stagger.
3. **Agent aura:** while the agent runs, the active step's card gets a rotating conic-gradient border in Flux (2.4s loop, 1px), and a subtle shimmer travels across its title. Stops instantly on completion and resolves into a check icon with a 1-frame scale pop (0.9 → 1).
4. **Number roll:** KPI values roll digit-by-digit (each digit column translates vertically) over `dur-story`; signs and separators don't animate.
5. **Price flash:** on tick, the cell background flashes `--positive-a14`/`--negative-a14` for 600ms ease-out; the number itself does not move.
6. **Chart draw-in:** lines reveal left-to-right via clip-path over `dur-story`; areas fade in after the line; bars grow from the baseline with 30ms stagger. Re-data transitions morph (ECharts `universalTransition`).
7. **Citation glow:** clicking a citation scrolls the PDF smoothly, then the highlight box fades in with a Solar glow that pulses twice and settles at `--solar-a18`.
8. **Shared-element drill-down:** a company chip/row expands into the Company detail header (`layoutId`), and Back reverses it.

## 6. Iconography & imagery
- **Lucide** icons, 1.5px stroke, sizes 14 / 16 / 20 only; icons inherit `currentColor`.
- Optically center icons in buttons (nudge with tokens, not ad-hoc margins).
- Company logos: fetched by domain with a monogram fallback (2 letters, deterministic colour from the categorical palette). 1px inner border on every logo so white logos don't vanish.
- Empty-state illustrations: custom line-art in the same 1.5px stroke style, using only Ion/Flux on neutral strokes. No stock illustrations, no emoji.

## 7. Tech stack (frontend)
| Need | Choice |
|---|---|
| Framework | Next.js (App Router, RSC), React, TypeScript `strict` |
| Styling | Tailwind CSS v4 with `@theme` mapped **only** to our CSS-variable tokens |
| Variants | `class-variance-authority` (`cva`) + `tailwind-merge` via a `cn()` helper |
| Primitives | Radix UI (via shadcn/ui source copied into `packages/ui` and fully restyled) |
| Motion | `motion/react` |
| Charts | Apache ECharts via a thin `ChartFrame` wrapper; theme generated from tokens |
| Tables | TanStack Table + TanStack Virtual |
| Layout | `react-resizable-panels` (workspace panes), `react-grid-layout` (dashboard canvas) |
| Data | TanStack Query; SSE for agent stream; WebSocket for quotes |
| Forms | React Hook Form + Zod |
| Command palette | `cmdk` |
| PDF | `react-pdf` (pdf.js) with a custom highlight layer |
| Theme | `next-themes` (no flash on load) |
| Toasts | `sonner`, restyled |
| Testing | Vitest + Testing Library, Storybook (+ interaction tests), Playwright (E2E + visual snapshots), `axe-core` |

## 8. Code architecture
```
packages/ui/
  src/
    tokens/            tokens.ts (single source) → generated tokens.css + echarts-theme.ts
    motion.ts          motion presets
    brand.ts           APP_NAME, logo
    lib/               cn.ts, format.ts (numbers/dates/currency), a11y helpers
    primitives/        Box, Stack, Inline, Grid, Text, Heading, Icon, VisuallyHidden, Kbd, Divider
    components/        one folder per component:
      button/
        button.tsx
        button.stories.tsx
        button.test.tsx
        index.ts
    charts/            ChartFrame + chart components
    domain/            finance + agent components (no data fetching inside)
    effects/           SignalGrid, AgentAura, NumberRoll, PriceFlash, CitationGlow
apps/web/
  app/                 routes (layouts, pages, loading.tsx, error.tsx, not-found.tsx)
  features/            feature modules: analysis/, documents/, companies/, compare/, library/, quality/
                       each: components/ (feature-specific), hooks/, api/ (TanStack Query), types.ts
  lib/                 api client (generated from OpenAPI), sse.ts, ws.ts
```

### Component rules
- **Presentational components never fetch data.** Features fetch; `packages/ui` renders.
- Every component: TypeScript props interface exported, `forwardRef`, `className` passthrough merged with `cn()`, `asChild` where it wraps a single element (Radix `Slot`), sensible defaults, controlled **and** uncontrolled where stateful.
- Variants via `cva` with `size` (`sm|md|lg`) and `variant`; no boolean-prop explosions (`isPrimary`, `isLarge` → forbidden).
- Composition over configuration: `Card`, `Card.Header`, `Card.Title`, `Card.Body`, `Card.Footer`.
- Every component ships with Storybook stories for **every** state: default, hover, focus-visible, active, disabled, loading, error, empty, long content, RTL, both themes.
- Max ~250 lines per file; extract sub-components.
- No inline styles except CSS variables for dynamic values; no magic numbers.
- All user-facing strings go through a `t()` function (i18n-ready, English only at first).

### Example: token → Tailwind mapping
```css
/* tokens.css (generated) */
:root[data-theme="dark"] {
  --bg-base: #090C13; --bg-raised: #0F131C; --border-default: #232A3A;
  --text-primary: #ECF0F7; --text-secondary: #A1ABC0; --ion-500: #3DD6F5; --ion-950: #04161C;
  /* … all tokens … */
}
@theme inline {
  --color-bg-base: var(--bg-base);
  --color-bg-raised: var(--bg-raised);
  --color-border: var(--border-default);
  --color-fg: var(--text-primary);
  --color-fg-muted: var(--text-secondary);
  --color-accent: var(--ion-500);
  --color-on-accent: var(--ion-950);
  /* … */
}
```

### Example: Button
```tsx
const button = cva(
  "inline-flex items-center justify-center gap-2 rounded-sm font-medium select-none " +
  "transition-[background-color,border-color,color,transform] duration-[80ms] " +
  "active:scale-[0.98] focus-visible:outline-none focus-visible:ring-focus " +
  "disabled:pointer-events-none disabled:opacity-40",
  {
    variants: {
      variant: {
        primary:   "bg-accent text-on-accent hover:bg-accent-hover",
        secondary: "bg-bg-raised text-fg border border-border hover:border-border-strong hover:bg-bg-hover",
        ghost:     "text-fg-muted hover:text-fg hover:bg-bg-hover",
        danger:    "bg-negative text-white hover:bg-negative-hover",
        ai:        "bg-flux-a14 text-flux border border-flux/30 hover:bg-flux/20",
      },
      size: { sm: "h-7 px-2.5 text-[13px]", md: "h-9 px-3.5 text-sm", lg: "h-11 px-5 text-[15px]" },
    },
    defaultVariants: { variant: "secondary", size: "md" },
  }
);
// Props: variant, size, loading (shows spinner, keeps width, sets aria-busy),
// leftIcon, rightIcon, shortcut (renders <Kbd>), asChild.
```

## 9. Component library (build all; each with stories + tests)

### Foundations
`Box`, `Stack` (vertical, gap token), `Inline` (horizontal, wrap, align), `Grid`, `Text` (variant = type token, tone = primary|secondary|tertiary|accent|positive|negative), `Heading`, `Icon`, `Kbd`, `Divider`, `VisuallyHidden`, `ScrollArea` (styled thin scrollbars), `ThemeProvider`.

### Inputs
| Component | Key props / behaviour |
|---|---|
| `Button`, `IconButton` | as above; `IconButton` requires `aria-label`, has tooltip |
| `Input`, `Textarea` | `size`, `invalid`, `leftSlot`, `rightSlot`, clear button, character count |
| `NumberInput` | locale formatting while typing, min/max, step with ↑/↓ and Shift ×10 |
| `Select`, `Combobox`, `MultiSelect` | virtualised options, search, keyboard type-ahead, chips |
| `TickerSearch` | async company search; result rows show logo, name, ticker, exchange, sector, sparkline; recent searches |
| `Checkbox`, `Radio`, `Switch` | animated with `spring-snappy` |
| `SegmentedControl` | sliding indicator (`layoutId`), e.g. 1Y / 3Y / 5Y / 10Y / Max |
| `Slider`, `RangeSlider` | value tooltip, keyboard steps |
| `DateRangePicker` | presets (YTD, 1Y, 3Y, 5Y, 10Y, fiscal years), two-month calendar |
| `FileDropzone` | drag state (Ion dashed border + glow), file type/size validation, multiple files |
| `PromptBar` | auto-growing textarea, attachments (docs), scope chips (companies, docs, peer group), suggestions popover, `⌘↵` submit, history with ↑, voice input slot; `variant="hero" \| "docked"` sharing a `layoutId` |

### Navigation & layout
`AppShell` (sidebar 64px collapsed / 240px expanded, top bar 56px), `Sidebar`, `NavItem` (active indicator slides between items), `TopBar`, `Breadcrumbs`, `Tabs` (underline indicator slides), `CommandPalette` (⌘K: navigate, run prompts, open companies/docs, toggle theme; fuzzy search, sections, recent), `ResizablePanes` (persisted sizes), `Pagination`, `Toolbar`.

### Feedback
`Toast` (with undo action), `Banner`, `InlineAlert`, `Progress` (linear + circular), `Spinner`, `Skeleton` (shape-matched variants: `text`, `kpi`, `chart`, `table-row`, `card`), `EmptyState` (illustration, title, body, primary action), `ErrorState` (what happened, what to do, retry, error id copy), `StatusDot` (live, stale, offline).

### Overlays
`Dialog`, `AlertDialog`, `Sheet` (side drawer), `Popover`, `Tooltip` (150ms delay, instant when moving between tooltips), `HoverCard`, `DropdownMenu`, `ContextMenu` (right-click on chart points/rows: "Open company", "Add to compare", "Copy value", "View source").

### Data display
| Component | Details |
|---|---|
| `Card` (compound) | `variant="default" \| "interactive" \| "ai"` (ai = Flux hairline) |
| `Badge`, `Tag` | tones; `Tag` removable |
| `Avatar`, `CompanyLogo` | monogram fallback as in §6 |
| `CompanyChip` | logo + ticker + exchange; hover card with price, change, sector, market cap |
| `Delta` | signed value with ▲/▼, tone by sign, formats %, bps, abs; neutral when 0 |
| `NumberRoll` | animated value (see §5) |
| `PriceCell` | price + `PriceFlash` + `Delta` |
| `Sparkline` | 60×20 default, last-point dot, tone by period change, no axes |
| `StatCard` (KPI) | overline label, `NumberRoll` value, `Delta`, `Sparkline`, `QualityBadge`, source on hover |
| `QualityBadge` | ok / warning / fail with icon; popover lists issues and sources |
| `SourceLink`, `Citation` | Solar marker `[1]`; hover shows quote + page; click opens PDF at the highlight |
| `DataTable` | TanStack: sortable, resizable, reorderable, pinned first column, sticky header, virtualised rows, column visibility menu, density toggle (compact 32px / comfortable 40px rows), numeric columns right-aligned mono, row hover + keyboard row navigation, selection with shift-range, CSV export, empty/loading/error states |
| `Timeline` | vertical steps with connectors; used by agent stream |
| `KeyValueList` | label/value pairs with copy buttons |
| `CodeBlock` | for JSON/spec viewers, copy button |

### Charts (all inside `ChartFrame`)
`ChartFrame` provides: title, subtitle, toolbar (range segmented control, series toggles, fullscreen-in-place expand, export PNG/CSV, "view data as table"), loading skeleton, empty/error states, accessible description, and the ECharts theme from tokens.

Chart components: `LineChart` (multi-series, indexed-to-100 mode, log scale, benchmark dashed, crosshair tooltip with all series sorted by value, brush zoom), `AreaChart`, `BarChart` (grouped/stacked, horizontal), `ScatterChart` (e.g. revenue CAGR vs TSR CAGR; quadrant lines at medians; labels avoid collisions; logos as points optional), `Heatmap` (correlation, sector × year returns), `Waterfall` (bridge: revenue → net income), `Treemap` (sector weights), `BulletChart` (actual vs target from shareholder letters), `CandlestickChart` (company detail).

Chart rules: no chart junk; gridlines `--border-subtle` horizontal only; axis labels `caption` in `--text-tertiary`; tooltips use `--bg-overlay` + `--shadow-overlay` with mono numbers; percentages to 1 decimal, currency compact (1.2B, ₹1.2L Cr option); always show units and period; zero baseline for bars.

### Domain components
| Component | Purpose |
|---|---|
| `MarketPulseStrip` | horizontally scrolling indices/tickers with `PriceCell`, pauses on hover |
| `AgentActivityStream` | `Timeline` of agent steps from SSE; each `AgentStep` shows icon, title, tool/service used, duration, expandable details (inputs, sources); running step has `AgentAura` |
| `DashboardRenderer` | takes the dashboard spec JSON → renders panels via a registry `{kpi: StatCard, line: LineChart, …}`; unknown panel types render a designed fallback, never crash |
| `DashboardCanvas` | `react-grid-layout`; drag handles appear on hover; layout persisted per dashboard; panels enter with stagger |
| `PanelCard` | wraps any panel: title, menu (duplicate, remove, view data, view sources), `QualityBadge` |
| `NarrativePanel` | streamed AI narrative with inline `Citation`s, "AI-generated" Flux label, copy / regenerate |
| `DataQualityPanel` | grouped issues by severity, each linking to affected panels and sources |
| `CompareTable` | companies as columns, metrics as rows; best value per row subtly highlighted; differences toggle |
| `UploadTracker` | per file: name, size, stage stepper (Uploading → Reading pages → Finding tables → Indexing → Ready) with progress and errors |
| `DocumentCard` | page-1 thumbnail, company, type, fiscal year (editable), status |
| `PdfViewer` | virtualised pages, zoom, page thumbnails rail, search, `CitationHighlight` layer (bbox overlays with Solar glow) |
| `FactsTable` | extracted numbers with page link, confidence meter, match/differs badge vs reference, inline edit (triggers human-review resume) |

## 10. Screens & layouts
Breakpoints: `sm` 640, `md` 768, `lg` 1024, `xl` 1280, `2xl` 1536, `3xl` 1920. Design at 1440; verify at 1280, 1920, 2560, 1024, 768, 390.

1. **Home** — `SignalGrid` background; `display-xl` greeting; hero `PromptBar` centered (max 760px); example prompt chips (3 rows, fade-in stagger); below: `MarketPulseStrip`, Recent analyses (cards), Recent documents.
2. **Analysis workspace** — `ResizablePanes`: left 320px `AgentActivityStream` (collapsible), center `Tabs` of dashboards over `DashboardCanvas`, right 360px `NarrativePanel` + `DataQualityPanel` (collapsible). Docked `PromptBar` at top for follow-ups. Panels stream in as the agent produces them.
3. **Company detail** — header (logo, name, ticker, price `NumberRoll`, `Delta`, key stats row), range `SegmentedControl`, price/TSR `LineChart` vs benchmark, fundamentals small multiples with CAGR annotations, filings list, peers `CompareTable`.
4. **Compare** — add up to 8 companies or peer groups; `CompareTable` + linked charts (hovering a company highlights it everywhere).
5. **Documents** — library grid/list toggle, `FileDropzone` overlay on drag anywhere on the page, `UploadTracker`.
6. **Document chat** — split view: chat + facts on the left, `PdfViewer` right; citations link across.
7. **Saved analyses** — table with search, filters, re-run with fresh data, share.
8. **Data quality explorer** — `DataTable` of validation results with filters by severity, source, company.
9. **Settings** — theme, colour-blind mode, reduce motion, number format (international / Indian lakh-crore), currency, default benchmark, keyboard shortcuts list.
10. **System pages** — designed 404, 500, offline, maintenance, sign-in (Cognito) — all with the same polish.

## 11. Formatting & content details
- Central `format.ts`: `formatNumber`, `formatCompact` (1.2K / 3.4M / 5.6B / 7.8T; Indian: 1.2 L / 3.4 Cr), `formatCurrency`, `formatPercent` (1 dp default, 2 dp for < 1%), `formatBps`, `formatDate` (absolute "12 Mar 2026"), `formatRelative` ("3 min ago", absolute in tooltip). Never format numbers inline in components.
- Use the true minus sign `−` (U+2212), thin space before units where applicable, `—` for missing values (with tooltip "Not reported"), never `NaN`, `undefined` or `null` on screen.
- Fiscal periods always explicit: "FY2024 (ends Mar 2024)".
- Truncate long text with ellipsis + tooltip with full text; never let text break layouts.
- Microcopy: sentence case, verbs on buttons ("Run analysis", "Upload documents"), errors say what happened and what to do next, no blame, no jargon.

## 12. Accessibility (WCAG 2.2 AA minimum)
- Full keyboard support; logical tab order; skip-to-content link; focus trapped in dialogs and returned on close.
- Every chart: `aria-label` summary + "View as table" alternative; tooltips reachable by keyboard (arrow keys move across points).
- Live regions: agent steps and price changes announced politely (throttled; prices not announced by default).
- Respect reduced motion and a user high-contrast setting (stronger borders, no transparency).
- Automated: `axe` in Storybook and Playwright on every screen; zero violations to merge.

## 13. Performance budgets
- LCP < 2.0s, INP < 150ms, CLS < 0.05 on a mid-range laptop; initial JS < 180KB gzip for Home.
- Code-split charts, PDF viewer, grid layout and command palette (load on intent: hover/focus prefetch).
- Virtualise any list > 100 rows; memoise chart options; throttle WebSocket UI updates to 4 per second per cell.
- Fonts subset and preloaded; images via `next/image`; no layout shift from logos (fixed boxes).

## 14. Attention-to-detail checklist (every PR touching UI)
- [ ] Uses only tokens (colour, space, radius, type, motion); no raw hex, px or Tailwind palette classes
- [ ] All states designed: hover, focus-visible, active, disabled, loading, empty, error, long content, both themes
- [ ] Numbers mono + tabular, right-aligned in tables, units and periods shown, true minus sign
- [ ] Icons 14/16/20, optically aligned with text baseline
- [ ] No layout shift when data loads (skeletons match final layout)
- [ ] Hover/press feedback on every interactive element; cursor correct
- [ ] Keyboard: reachable, operable, visible focus, shortcut shown where one exists
- [ ] Motion uses presets, respects reduced motion, exits faster than enters
- [ ] Text truncation handled; tested with 3× longer strings and RTL
- [ ] Responsive at all listed widths
- [ ] Storybook stories + tests + axe pass; visual snapshots updated intentionally
- [ ] Selection colour, caret colour and scrollbars styled (`::selection` uses `--ion-a12`)

## 15. Build order for Claude Code
- **F1 — Foundations:** tokens.ts → generated CSS + Tailwind theme + ECharts theme; fonts; ThemeProvider; motion presets; format.ts with tests; Storybook with theme switcher; contrast test.
- **F2 — Primitives & inputs:** foundations, Button family, inputs, selects, segmented control, overlays, toasts, command palette. Stories for every state.
- **F3 — Data display & charts:** Card, Badge, Delta, NumberRoll, PriceCell, Sparkline, StatCard, QualityBadge, Citation, DataTable, ChartFrame + all chart types.
- **F4 — Effects & domain:** SignalGrid, AgentAura, PriceFlash, CitationGlow; PromptBar, AgentActivityStream, DashboardRenderer/Canvas, NarrativePanel, DataQualityPanel, CompareTable, upload/document/PDF components, FactsTable.
- **F5 — Screens:** AppShell then screens 1–10 against mocked APIs (MSW) so UI work isn't blocked by the backend.
- **F6 — Polish pass:** run the §14 checklist on every screen, performance budgets, Lighthouse CI, Playwright visual baselines in both themes.

Stop after each phase and show Storybook / screenshots before continuing.
