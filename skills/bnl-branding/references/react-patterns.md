# BNL React Component Patterns

Reference implementations that reproduce the bnl.gov template's components in
modern React. They assume `assets/css/bnl-tokens.css` is imported so the
`--bnl-*` variables exist. Adapt freely (Tailwind, CSS modules, styled
components) — what matters is the visual result: colors, weights, borders,
and the slow color-inversion hovers.

## Page anatomy (top to bottom)

Every classic BNL page is built from these bands, full-width backgrounds with
a centered 94% container inside:

1. **Global header** — dark blue `#1A5B7D` bar, `5px solid #B2D33B` bottom
   border. Uppercase bold links in `#EAEAEA` (80% size, UI font), hover lime.
   Right-aligned search icon.
2. **Stripe** — white band, ~7em tall, flex row: BNL logo (`bnl-logo-2021.svg`,
   ~18em wide) → site title (255%, weight 300) → DOE logo right-aligned at
   40% opacity. On dark/hero versions use the white logo variants.
3. **Site menu** — horizontal bold links (UI font, `#666`) with a `.3em`
   bottom border in `#D8D8D8`; hover darkens text + border; the *active* item
   keeps a lime `#ABD043` border. Dropdown panels: white, soft border, shadow.
4. **Sub-stripe (page hero)** — `banner-short.jpg` (or site photo) as `cover`
   background; white h1 (2.4em, weight 400) padded ~1.5em top.
5. **Content area** — white, body text `#494B4D`; typically a main column +
   `.sidebar` (tinted `#F2F5F7` panel).
6. **Footer** — `#1A5B7D`, text `#8CC4D9`, links white, headings `#C0DE76`
   (lab name in white), social icons `#A0D033` hover white, inverted BSA logo.

A React app doesn't need every band — a dashboard might use only header +
content — but keep the order and colors when bands are present.

## Button

The signature BNL button: outlined, square-cornered, UI font, semi-bold, and
it *fills* with its color on hover over 0.5s.

```jsx
// BnlButton.jsx
const COLORS = {
  primary: 'var(--bnl-primary-button)', // default blue
  green:   'var(--bnl-green-text)',     // alt1
  gray:    'var(--bnl-gray)',           // alt2
  cyan:    'var(--bnl-cyan)',           // alt3
  orange:  'var(--bnl-orange)',
  red:     'var(--bnl-danger)',
};

export function BnlButton({ color = 'primary', reversed = false, children, ...props }) {
  const c = COLORS[color];
  return (
    <button className={`bnl-btn${reversed ? ' reversed' : ''}`} style={{ '--c': c }} {...props}>
      {children}
    </button>
  );
}
```

```css
.bnl-btn {
  display: inline-block;
  padding: .5em 1em;
  font-family: var(--bnl-font-ui);
  font-weight: 600;
  color: var(--c);
  background: #fff;
  border: .08em solid var(--c);
  border-radius: 0;
  cursor: pointer;
  text-align: center;
  transition: color .5s, background .5s;
}
.bnl-btn:hover, .bnl-btn.reversed { color: #fff; background: var(--c); }
.bnl-btn.reversed:hover { color: var(--c); background: #fff; }
.bnl-btn:disabled { color: var(--bnl-disabled-blue); background: var(--c); cursor: default; }
```

## Header + stripe

```jsx
export function BnlHeader({ siteTitle, links = [] }) {
  return (
    <>
      <div style={{ background: 'var(--bnl-primary-band)', borderBottom: '5px solid var(--bnl-lime)', padding: '.6em 0' }}>
        <nav className="bnl-container" style={{ display: 'flex', gap: '1em', flexWrap: 'wrap' }}>
          {links.map(l => (
            <a key={l.href} href={l.href} className="bnl-global-link">{l.label}</a>
          ))}
        </nav>
      </div>
      <div style={{ background: '#fff' }}>
        <div className="bnl-container" style={{ display: 'flex', alignItems: 'center', height: '7em' }}>
          <a href="https://www.bnl.gov" style={{ marginRight: '3em' }}>
            <img src="/assets/bnl-logo-2021.svg" alt="Brookhaven National Laboratory" style={{ width: '18em', maxWidth: 400 }} />
          </a>
          <div style={{ fontSize: '255%', fontWeight: 300, whiteSpace: 'nowrap', color: 'var(--bnl-heading)' }}>
            {siteTitle}
          </div>
        </div>
      </div>
    </>
  );
}
```

```css
.bnl-container { width: var(--bnl-container-width); max-width: var(--bnl-container-max); margin: 0 auto; }
.bnl-global-link {
  font-family: var(--bnl-font-ui);
  font-weight: bold;
  font-size: 80%;
  text-transform: uppercase;
  text-decoration: none;
  color: var(--bnl-text-inverse);
}
.bnl-global-link:hover { color: var(--bnl-lime); }
```

## Site menu (horizontal nav)

```css
.bnl-menu { display: flex; gap: 1.5em; font-family: var(--bnl-font-ui); font-weight: bold; }
.bnl-menu a {
  color: #666;
  text-decoration: none;
  border-bottom: .3em solid #d8d8d8;
  padding-bottom: .1em;
}
.bnl-menu a:hover { color: #000; border-color: #999; }
.bnl-menu a.active { border-color: var(--bnl-lime-nav); }
```

## Page hero (sub-stripe)

```jsx
export function BnlPageHero({ title, image = '/assets/banner-short.jpg' }) {
  return (
    <div style={{ backgroundImage: `url(${image})`, backgroundSize: 'cover', marginTop: '1.3em' }}>
      <div className="bnl-container">
        <h1 style={{ color: '#fff', fontSize: '2.4em', fontWeight: 400, padding: '1.47em 0 .75em', margin: 0, border: 'none' }}>
          {title}
        </h1>
      </div>
    </div>
  );
}
```

## Content headings

```css
h1, h2, h3, h4, h5, h6 { line-height: 1.25; margin-bottom: .8em; }
h1 { font-size: 180%; font-weight: 600; color: #333; border-bottom: 1px solid var(--bnl-primary); margin-bottom: 1.05em; }
h2 { font-size: 170%; font-weight: 500; color: #333; }
h3 { font-size: 150%; font-weight: 500; }
a { color: var(--bnl-primary); }
a:hover { color: var(--bnl-cyan); text-decoration: none; }
```

## Subnav pills (section navigation)

Outlined pills that invert on hover; the current page renders as the filled
("disabled") state.

```css
.bnl-subnav { display: flex; flex-wrap: wrap; gap: 1em; list-style: none; padding: 0; }
.bnl-subnav a {
  display: block; padding: .25em .75em;
  font-family: var(--bnl-font-ui); font-size: 90%; font-weight: 600;
  color: var(--bnl-primary-band); background: #fff;
  border: 1px solid var(--bnl-primary-band); text-decoration: none;
  transition: color 1s, background .75s;
}
.bnl-subnav a:hover, .bnl-subnav a.current { color: #fff; background: var(--bnl-primary-band); }
```

## Sidebar panel

```css
.bnl-sidebar {
  padding: 1.5em; margin-bottom: 3em;
  line-height: 1.55; background: var(--bnl-surface-tint);
  border: 1px solid var(--bnl-border-soft);
  box-shadow: var(--bnl-shadow);
}
.bnl-sidebar h2, .bnl-sidebar h3 { color: #555; border: none; }
```

## Callout / alert boxes

```css
.bnl-boxed { padding: .8em; margin-bottom: 1.5em; border: 1px solid var(--bnl-border); background: #fff; }
.bnl-boxed.note { background: var(--bnl-note-bg); border-color: var(--bnl-note-border); box-shadow: var(--bnl-shadow); }
.bnl-boxed.lime { background: var(--bnl-callout-lime-bg); border-color: var(--bnl-lime); }
.bnl-boxed.gray { background: var(--bnl-callout-gray-bg); border-color: var(--bnl-gray); }
.bnl-boxed.cyan { background: var(--bnl-callout-cyan-bg); border-color: var(--bnl-cyan); }
```

## Table

```css
.bnl-table { width: 100%; border-collapse: collapse; margin-bottom: 1.5em; }
.bnl-table th, .bnl-table td {
  border: 1px solid var(--bnl-border);
  padding: .15em .35em; text-align: left; vertical-align: top;
  line-height: 1.25; color: var(--bnl-text);
}
.bnl-table th { background: var(--bnl-surface-muted); font-weight: 600; vertical-align: bottom; }
```

## Blockquote & number circles

```css
blockquote {
  margin: 1.5em 3em; padding-left: 1em;
  font-size: 125%; line-height: 1.5; color: var(--bnl-text);
  border-left: .36em solid var(--bnl-primary); /* or lime/gray/cyan variants */
}
.bnl-number {
  width: 1.7em; height: 1.7em; border-radius: 50%;
  display: grid; place-items: center;
  font-size: 200%; color: #fff; background: var(--bnl-primary);
}
```

## Footer

```jsx
export function BnlFooter({ children }) {
  return (
    <footer style={{
      marginTop: '5em', padding: '3em 0 5em',
      background: 'var(--bnl-primary-band)', color: 'var(--bnl-text-on-band)',
      fontFamily: 'var(--bnl-font-ui)', fontSize: '85%', lineHeight: 1.25,
    }}>
      <div className="bnl-container">
        <h3 style={{ color: '#fff', border: 'none' }}>Brookhaven National Lab</h3>
        <p>PO Box 5000<br />Upton, NY 11973-5000<br />(631) 344-8000</p>
        {children /* link columns; footer links are white, hover underline */}
      </div>
    </footer>
  );
}
```

## Dashboards & app UIs (no classic bands)

For internal tools, admin panels, and dashboards that shouldn't look like a
bnl.gov page, keep the *identity* without the *chrome*:

- White background, `#F2F5F7` cards/panels with the soft border + shadow.
- Roboto for content, Arial (UI font) for controls and labels.
- Primary actions and links `#105C78`/`#25728D`; a single lime `#B2D33B`
  accent line or highlight per view (top border of the active card, the
  selected nav item) — lime is a garnish, never the main course.
- Charts: series order `#105C78`, `#00ADDC`, `#769E2D`, `#858889`, `#F68B1F`;
  gridlines `#EAEAEA`; axis text `#494B4D`.
- Square corners, gentle 0.5s color transitions, no heavy shadows.
