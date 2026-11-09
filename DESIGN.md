# Design

## Scene

A clipper at a MacBook Air in the evening, between gaming sessions, scrubbing through a stream for the moments worth posting before other clippers do. The footage is the brightest thing on screen, so the interface is black and dark grey that recedes, with olive green marking actions and state. Dark theme, chosen for video review, not for mood.

## Colour (OKLCH, restrained strategy: near-neutral greys + one olive accent)

| Token | Value | Use |
|---|---|---|
| `--bg` | `oklch(0.16 0.004 115)` | app background (near black) |
| `--panel` | `oklch(0.2 0.005 115)` | panels, header |
| `--raised` | `oklch(0.245 0.006 115)` | inputs, list items, menus |
| `--line` | `oklch(0.32 0.008 115)` | hairlines, borders |
| `--ink` | `oklch(0.95 0.005 115)` | primary text |
| `--ink-2` | `oklch(0.79 0.01 115)` | secondary text |
| `--ink-3` | `oklch(0.67 0.012 115)` | tertiary text (≥4.5:1 on `--bg`) |
| `--accent` | `oklch(0.66 0.12 120)` (≈ `#899D41`, olive) | primary actions, selection, approved, playhead, today |
| `--on-accent` | `oklch(0.17 0.02 120)` | text on olive (≈6:1) |
| `--second` | `oklch(0.76 0.06 235)` | secondary marker (gameplay crop box) |
| `--warn` / `--danger` | `oklch(0.83 0.14 80)` / `oklch(0.69 0.18 28)` | warnings, late posts, errors, rejected |

Olive is reserved for: primary buttons, the selected clip, approved state, the playhead, today and the now-line on the calendar, scheduled clips, and focus rings. Never decoration. Neutrals carry a faint olive tint (chroma ≤0.012) so the greys and the accent sit together.

The exported videos' caption and heading presets are separate from the app's colours: they stay high-contrast so they read on any gameplay.

## Typography

- UI: **Instrument Sans** (variable), one family carries everything. Scale in rem, ratio ≈1.2: 12 / 13 / 14 (base) / 16 / 19 / 23 px.
- Numbers that change (timecodes, durations, scores): **JetBrains Mono**, tabular.
- Wordmark only: "Clipzeft" in Montserrat Black italic, with "zeft" in olive. Same face as the default caption style, so the tool and the exports read as one family.

## Shape & depth

Radius 6 px on controls, 10 px on panels and the preview, pills for status. Borders do the separating; shadows only on floating layers (menus, dialogs, toasts) and never combined with a border on the same element.

## Motion

150–220 ms ease-out-quart for state changes (hover, selection, progress). Running jobs show a determinate bar. No page-load choreography. `prefers-reduced-motion` removes transitions.

## Components

Buttons (primary olive, secondary raised, ghost, danger), segmented control, inputs with inline help, toggles, sliders with values, status pills, progress bars, list rows, dialog (native `<dialog>`), toasts, the week calendar with draggable clip chips. Every interactive element has default, hover, focus-visible, active, disabled and loading states.
