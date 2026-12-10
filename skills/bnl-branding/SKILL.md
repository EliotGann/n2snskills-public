---
name: bnl-branding
description: Apply Brookhaven National Laboratory (BNL) branding and styling when generating frontend code. Use this skill whenever building or restyling React components, pages, dashboards, prototypes, or any web UI for BNL, Brookhaven, NSLS-II, a beamline, lab department, or related project — and whenever the user mentions BNL branding, "lab style", the bnl.gov look, or wants output that matches Brookhaven's visual identity, even if they never say the word "branding". Provides the official color tokens, fonts, logos, and React component patterns extracted from bnl.gov's 2021 template.
---

# BNL Branding & Styling

Generate frontends that look like they were made by Brookhaven National
Laboratory's web team. Everything in this skill is extracted from
`assets/css/bnl-2021.css` — the actual stylesheet behind bnl.gov and NSLS-II
sites — so prefer these values over your own aesthetic instincts.

## The brand in one paragraph

Clean, institutional, science-forward. White pages, a deep teal-blue
(`#105C78`) doing the work, and one signature lime-green accent (`#B2D33B`)
used sparingly — a rule under the header, an active-nav underline, a hover
color. Roboto for content (headings medium-weight, not heavy), plain Arial
for navigation and buttons. Square corners everywhere. Hovers are slow
(0.5–1s) color inversions, not movements. Dark blue bands (`#1A5B7D`) top
and bottom frame the page.

## Core tokens (memorize these)

| Purpose | Value |
| --- | --- |
| Primary blue (links, icons, emphasis) | `#105C78` |
| Band blue (header/footer background) | `#1A5B7D` |
| Button blue (border/text → fill on hover) | `#25728D` |
| Lime accent (rules, hovers, active nav — never body text) | `#B2D33B` |
| Green for readable text/buttons | `#769E2D` |
| Cyan (link hover, secondary accent) | `#00ADDC` |
| Neutral accent | `#858889` |
| Body text | `#494B4D` on white |
| Panel tint | `#F2F5F7` · borders `#C0C0C0` · shadow `0 2px 3px rgba(0,0,0,.06)` |
| Fonts | Roboto (300/400/500/700) for content; Arial for nav/buttons/UI |
| Corners | Square (`border-radius: 0`) |

Full palette with usage notes, the type scale, fluid font sizes, layout grid,
and contrast rules: read `references/design-tokens.md`.

## Workflow for React code

1. **Set up tokens once.** Copy `assets/css/bnl-tokens.css` into the project
   and import it globally — it defines `--bnl-*` CSS variables and the fluid
   base font size. Tailwind v3: merge `assets/tailwind/tailwind.config.js`.
   Tailwind v4: paste the `@theme` block from the bottom of `bnl-tokens.css`.
   Load Roboto (300, 400, 500, 700 + italics), e.g. from Google Fonts.
2. **Copy the logo/image assets you use** from `assets/images/` into the
   project's public folder. Favicons live in `assets/favicons/`.
3. **Build from the reference patterns.** `references/react-patterns.md` has
   the page anatomy (header band → logo stripe → menu → hero → content →
   footer) and ready React/CSS implementations for buttons, nav, heroes,
   sidebars, callouts, tables, footers, plus guidance for dashboards that
   need BNL identity without the full bnl.gov chrome. Read it before writing
   components.
4. **Pixel-matching an existing bnl.gov page?** Use the original stylesheet
   `assets/css/bnl-2021.css` and its class names (`container_24`, `grid_x`,
   `.button`, `.sidebar`, `#siteMenu`…) verbatim instead of re-deriving
   styles.

## Logo rules

- `bnl-logo-2021.svg` (full color) on white/light backgrounds;
  `bnl-logo-white-2021.svg` on dark or photo backgrounds. Never recolor,
  stretch, or redraw the logo; render it ~18em wide (max 400px) in headers.
- The logo links to <https://www.bnl.gov>; the site name sits to its right in
  thin (300-weight) Roboto at ~2.5× body size.
- Official sites pair with the DOE Office of Science logo (right-aligned,
  ~40% opacity, `logo-doe-*.png`) and the BSA logo in the footer. Include
  them for public-facing pages; skip for internal tools unless asked.

## Do / Don't

- **Do** keep lime `#B2D33B` to one or two accent uses per view; text-green
  is `#769E2D`.
- **Do** give h1 its 1px `#105C78` bottom border and 600 weight; h2–h6 are
  weight 500.
- **Do** use gentle `color .5s, background .5s` transitions; hover = invert
  outline→fill.
- **Don't** round corners, add heavy shadows/gradients, use emoji in UI
  chrome, or introduce colors outside the palette (charts may use the
  ordered series in `references/react-patterns.md`).
- **Don't** put `#B2D33B` text on white or dark-on-lime body copy — it fails
  contrast.
- **Don't** invent a new logo or set the site title in bold.

## Bundled files

| Path | What it is |
| --- | --- |
| `assets/css/bnl-tokens.css` | CSS variables + fluid type — import this |
| `assets/css/bnl-2021.css` | Original full bnl.gov stylesheet (ground truth) |
| `assets/tailwind/tailwind.config.js` | Tailwind v3 theme (v4 block in tokens file) |
| `assets/images/` | Official 2021 BNL logos (SVG, color + white), DOE + BSA logos, `banner-short.jpg` hero |
| `assets/favicons/` | Favicon set + `site.webmanifest` |
| `references/design-tokens.md` | Complete token tables, type scale, layout, contrast |
| `references/react-patterns.md` | Page anatomy + React implementations of every core component |
