# BNL template layouts

Source: BNL Brand Center `bnl-ppt-template-widescreen.potx` (13.33 x 7.5 in,
16:9) and `bnl-ppt-template-standard.potx` (10 x 7.5 in, 4:3). Both have the
same 13 layout names. Regenerate this list with `bnl-pptx inspect`.

Positions below are the widescreen values in inches (left, top, width, height).

| # | Layout | Placeholders (idx) | Look |
| --- | --- | --- | --- |
| 0 | Title Slide | title 0 (0.89,2.94,11.3,1.97); presenters 10 (0.89,4.92,11.3,1.38); date 1 (0.89,6.31,11.3,0.82) | Dark teal-tinted site aerial, white text, BNL + DOE logos top right, social handle bottom right |
| 1 | Title Slide, Print-friendly | same | White background, colour logos |
| 2 | Title and Content | title 0 (0.62,0.4,12.08,1.45); content 1 (0.62,2.0,12.08,4.6); slide no. 4 | White; lime/blue/cyan bars on the left; small BNL logo bottom left. Level 1 (first) has **no bullet**, deeper levels do |
| 3 | Section Header | title 0 (0.89,2.78,11.3,2.13); subtitle 10 (0.89,4.92,11.3,1.38) | Full-width teal band, white text |
| 4 | Section Header, Print-friendly | same | White band with outline |
| 5 | Two Content | title 0; left 1 (0.62,2.0,5.67,4.76); right 2 (6.67,2.0,5.67,4.76) | Two equal columns |
| 6 | Comparison | title 0 (11.5 wide); heading 1 (0.62,1.84,5.64,0.9); content 2 (0.62,2.74,5.64,4.03); heading 3; content 4 | Two columns with headings |
| 7 | Title Only | title 0 | No bottom logo ("no logo" example slide): best for big charts/figures |
| 8 | Blank | none | Bars only |
| 9 | Content with Caption | title 0 (0.92,0.5,4.3,1.75); content 1 (5.67,1.08,6.75,5.33); caption 2 (0.92,2.25,4.3,4.17) | Narrow title/caption left, large content right |
| 10 | Picture with Caption | title 0; picture 1 (5.67,1.08,6.75,5.33); caption 2 | Same, picture placeholder crops to fill |
| 11 | Title and Vertical Text | vertical text body | Not exposed by the builder |
| 12 | Vertical Title and Text | vertical title + text | Not exposed by the builder |

Aliases map to layouts in `LAYOUT_ALIASES` (`scripts/_common.py`); the spec keys
map to placeholder idx in `FIELDS` (`scripts/build_deck.py`).

## Template facts worth knowing

- Slide-number placeholders exist on the layouts but python-pptx does not copy
  them to new slides; the builder adds the slide-number field itself.
- Master title style: Arial **bold** 44pt black (the theme's heading font is
  Arial Black, but the title style uses the body font). Body: 28pt level 1,
  24pt level 2.
- Theme colours: dk1/dk2 `000000`, lt1/lt2 `FFFFFF`, accent1 `105C78`,
  accent2 `00ADDC`, accent3 `B2D33B`, accent4 `F68B1F`, accent5 `B72467`,
  accent6 `FFCD34`, hyperlink `4881C3`, followed `51499E`.
- The template ships six example slides (title, print title, content, "no
  logo" title-only, section, print section). The builder removes them.
- Posters (24x36 etc.) and the seminar flyer are separate templates on the same
  Brand Center page; this skill does not build those.
