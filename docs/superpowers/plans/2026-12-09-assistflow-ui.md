# AssistFlow UI Refinement Implementation Plan

> **For agentic workers:** Use the selected Superpowers execution workflow. Steps use checkbox syntax for tracking.

**Goal:** Improve the existing AssistFlow sign-in and support workspace visual hierarchy without changing behavior.

**Architecture:** Keep the current React and CSS structure. Refine the shared tokens and component styles in `index.css`, then update only the visible icon markup in `App.jsx` as needed. Add no dependencies.

**Tech Stack:** React 18, Vite 5, CSS.
**Spec:** `docs/superpowers/specs/2026-12-09-assistflow-ui-design.md`

## Global Constraints

- Keep auth, chat, history, feedback, and offline behavior unchanged.
- Preserve the existing logo and green brand accent.
- Keep sections and their order; use a 4px spacing rhythm.
- Keep light/dark contrast, keyboard focus, and mobile layouts usable.
- Add no dependencies, claims, sample data, or new product features.
- Use one consistent line-icon treatment for decorative controls.

## Review Focus

- At narrow widths, the top bar, prompt composer, suggestions, and history remain usable without horizontal overflow.
- In dark mode, text, status, source badges, and focus rings remain distinguishable.
- Long SOP answers and numbered steps remain readable in the chat column.
- Keyboard focus remains visible on forms, suggestions, history items, and icon buttons.
- Existing account and chat actions retain their current labels and event handlers.

---

### Task 1: Refine the existing support interface

**Files:**
- Modify: `webapp/src/index.css`
- Modify: `webapp/src/App.jsx`

**Interfaces:**
- Consumes: existing React components, CSS classes, design tokens, and event handlers.
- Produces: the same UI flows with refined styles and consistent decorative icons.

- [x] Update the shared light/dark tokens and existing component styles to match the approved support-desk direction, preserving the current layout and responsive breakpoints.
- [x] Replace decorative emoji and inconsistent glyphs in visible controls with a small inline SVG icon set; preserve accessible names and button handlers.
- [x] Check `npm run build` from `webapp/`; expected result is a successful Vite production build.
- [x] Review the changed CSS and JSX against each Review Focus condition; make no behavioral changes.
