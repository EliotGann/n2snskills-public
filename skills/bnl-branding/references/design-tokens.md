# BNL Design Tokens — Full Reference

Every value below is extracted verbatim from `assets/css/bnl-2021.css`, the
stylesheet that powers bnl.gov's 2021 template (used across BNL and NSLS-II
sites). When in doubt, that file is ground truth — grep it for the selector.

## Color system

BNL uses one primary color plus three "alt" accents. The template exposes them
as `.baseColor`, `.alt1*`, `.alt2*`, `.alt3*` utility classes.

### Core palette

| Token | Hex | Role in the template |
| --- | --- | --- |
| Primary (base) | `#105C78` | Hyperlinks, Font Awesome icons, h1 bottom rule, blockquote bar, number circles, "fade" overlays |
| Band blue | `#1A5B7D` | Header bar background, footer background, pullquote text, subnav pill border/text |
| Button blue | `#25728D` | Default `.button` text + border; background on hover / `.reversed` |
| Lime (alt1 accent) | `#B2D33B` | 5px rule under header, hover color for header links + social icons, blockquote `.alt1`, logo leaf mark |
| Active-nav lime | `#ABD043` | Bottom border of the *active* site-menu item |
| Green text (alt1 text) | `#769E2D` | `.button.alt1`, `a.alt1` — the green used when text must be readable |
| Gray (alt2) | `#858889` | Neutral accent buttons/links |
| Cyan (alt3) | `#00ADDC` | Universal link **hover** color, social icons, `a.accent` |

### Text

| Token | Hex | Usage |
| --- | --- | --- |
| Body | `#494B4D` | Default `body` color, table cells, form labels |
| Headings h1/h2 | `#333` | Also thumbnail titles |
| Headings h3–h6 | `#111` | Via the generic heading rule |
| Sidebar headings | `#555` | Headings inside `.sidebar` |
| Muted nav | `#666` | Site menu items (inactive), garage-door list text |
| On-band text | `#8CC4D9` | Footer paragraph text on `#1A5B7D` |
| Inverse nav | `#EAEAEA` | Header global links (uppercase, bold, 80%) |
| Footer heading green | `#C0DE76` | `#footer h3` |
| Footer social green | `#A0D033` | Social icons in footer (hover `#fff`) |

### Surfaces, borders, shadows

| Token | Value | Usage |
| --- | --- | --- |
| Panel tint | `#F2F5F7` | `.sidebar`, garage doors, `.midRibbon`, tab strips |
| Muted fill | `#EAEAEA` | `th` background, menu-item hover, code chips, mobile controls |
| Border | `#C0C0C0` | Tables, inputs, tab borders, thumbnail rules |
| Soft border | `rgba(140,150,150,0.30)` | `.sidebar`, `.boundingBox`, dropdown panels |
| Shadow | `0 2px 3px rgba(0,0,0,0.06)` | Sidebars, dropdown menus, note boxes |
| Gradient | `#FFFFFF → #ECF4F7` (30%→70%, fixed) | `.gradient` page background |
| Radius | `0` (square). Opt-in `.rounded` = `.8em` | BNL UI is square-cornered by default |

### Status / special

| Token | Value | Usage |
| --- | --- | --- |
| Danger | `#CC0000` / `#C00` | Errors, `.button.red`, PDF icons, close hover |
| Code | `#990000` on `#EAEAEA` chips | `code`, `pre`, `.code` |
| Orange | `#F68B1F` | `.button.orange` variant |
| Note box | bg `#FFFFCC`, border `#FFCC66` | `p.boxed` highlighted note |
| Callout lime | bg `#F1FEC2`, border `#B2D33B` | `.boxed.alt1` |
| Callout gray | bg `#F0F0F0`, border `#858889` | `.boxed.alt2` |
| Callout cyan | bg `#DFF7FD`, border `#00ADDC` | `.boxed.alt3` |
| Disabled tints | blue `#7FB9CF`, green `#A1C069`, gray `#BBBEBF`, cyan `#8ADFF6` | Text on disabled filled buttons |

### Contrast guidance

- `#B2D33B` (lime) fails WCAG contrast as text on white — it is an *accent*
  (borders, rules, hover color on dark backgrounds, icon hovers). For green
  text or filled green buttons use `#769E2D`.
- On the dark band `#1A5B7D`, use white or `#EAEAEA` for links, `#8CC4D9` for
  secondary text, lime/`#A0D033` for hover states and icons.
- Body text `#494B4D` on white passes AA; don't lighten it.

## Typography

| Token | Value |
| --- | --- |
| Primary family | `Roboto, Arial, Helvetica, sans-serif` — weights 300, 400, 500, 700 (+300i, 400i) loaded from Google Fonts |
| UI family | `Arial, Helvetica, 'Liberation Sans', FreeSans, sans-serif` — nav menus, buttons, subnav, footer, tabs, form inputs |
| Mono | `'Courier New', Courier, monospace`, color `#990000` |
| Body line-height | `1.75` |
| Heading line-height | `1.25` |

### Heading scale (% of body size)

| Element | Size | Weight | Notes |
| --- | --- | --- | --- |
| h1 | 180% | 600 | color `#333`, **1px solid bottom border `#105C78`**, margin-bottom 1.05em |
| h2 | 170% | 500 | color `#333` |
| h3 | 150% | 500 | |
| h4 | 125% | 500 | |
| h5 | 115% | 500 | |
| h6 | 95% | 500 | |
| Site title (banner) | 255% | 300 | thin weight next to the logo |
| Page title over hero (`#subStripe h1`) | 2.4em | 400 | white, no border |

Small-text utilities: `.small` 92%/1.55, `.extrasmall` 85%/1.4. Spacing rhythm:
`p, ul, ol, table { margin-bottom: 1.5em }`, `p + h2 { margin-top: 2.1em }`.

### Fluid base font size

The whole layout is em-based and scales from a breakpoint-driven body size:
23.5px ≥2400px · 20.5px ≤2400 · 18.5px ≤2000 · 16.5px ≤1800 · 15.5px ≤1600 ·
14.5px ≤1200 · 13.5px ≤1100 · 12.5px ≤1000 · **14px ≤980** · **18px ≤768**.
Header, footer, menus, and sidebar render at 89% of body size.

## Layout

| Token | Value |
| --- | --- |
| Container | `94%` wide, centered, `max-width: 3000px` |
| Grid | 24 columns, 1% gutters each side (`grid_12` = 48%, `grid_24` = 98%) |
| Nav breakpoint | `980px` — header + horizontal menu collapse to hamburger drawer |
| Mobile breakpoint | `768px` — all grid columns become 100%-wide stacked blocks |
| Sticky footer | `body{display:flex;flex-direction:column}`, content `flex:1 0 auto` |

In new React code, reproduce the *look* with modern CSS grid/flex — a 24-col
`display:grid` with `gap:2%` maps cleanly (`grid_15` ≈ `span 15`). Only reuse
the float-based `container_24/grid_x` classes when embedding into an existing
BNL template page.

## Motion

Transitions are slow and gentle: buttons `color .5s, background .5s`; subnav
`color 1s, background .75s`; image-hover opacity `.75s`. No bounces, no
transforms — hover feedback is color/fill inversion.

## Icons

The template uses Font Awesome (v5 in `fontawesome/`, v4 shims in `icons/`).
Icons default to `#105C78`; `.alt1` `#769E2D`, `.alt2` `#858889`, `.alt3`
`#00ADDC`; PDF file icons are always `#C00`. In React, lucide-react or
react-icons at those colors is an acceptable modern substitute.
