/**
 * BNL brand theme for Tailwind CSS v3 (for v4, use the @theme block at the
 * bottom of ../css/bnl-tokens.css instead).
 *
 * Merge the `extend` object into your project's tailwind.config.js.
 * Usage: bg-bnl-primary, text-bnl-lime, border-bnl-border, font-bnl-sans, ...
 */
module.exports = {
  theme: {
    extend: {
      colors: {
        bnl: {
          primary: '#105C78',      // deep teal-blue — links, icons, emphasis
          band: '#1A5B7D',         // header/footer band background
          button: '#25728D',       // default button border/text, hover fill
          lime: '#B2D33B',         // signature accent — rules, hovers, logo mark
          'lime-nav': '#ABD043',   // active nav underline
          'green-text': '#769E2D', // contrast-safe green for text/buttons
          gray: '#858889',         // alt2 neutral accent
          cyan: '#00ADDC',         // alt3 accent — link hover, social icons
          text: '#494B4D',         // body copy
          heading: '#333333',
          'text-on-band': '#8CC4D9',
          'text-inverse': '#EAEAEA',
          'surface-tint': '#F2F5F7',
          'surface-muted': '#EAEAEA',
          border: '#C0C0C0',
          danger: '#CC0000',
          orange: '#F68B1F',
          'note-bg': '#FFFFCC',
          'note-border': '#FFCC66',
          'callout-lime': '#F1FEC2',
          'callout-gray': '#F0F0F0',
          'callout-cyan': '#DFF7FD',
        },
      },
      fontFamily: {
        'bnl-sans': ['Roboto', 'Arial', 'Helvetica', 'sans-serif'],
        'bnl-ui': ['Arial', 'Helvetica', 'Liberation Sans', 'FreeSans', 'sans-serif'],
      },
      boxShadow: {
        bnl: '0 2px 3px rgba(0, 0, 0, 0.06)',
      },
      screens: {
        'bnl-nav': '980px',    // nav collapse breakpoint
        'bnl-mobile': '768px', // single-column breakpoint
      },
    },
  },
};
