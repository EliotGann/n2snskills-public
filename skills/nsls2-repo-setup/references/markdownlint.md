# markdownlint

`assets/markdownlint.yaml` is the n2sndocs rule set (`NSLS2/n2sndocs`):

- MD004: unordered lists use `-`.
- MD013: 80-column lines; tables and code blocks are exempt, headings are
  not.
- MD026: no trailing punctuation in headings (`?` is allowed).
- MD029: ordered lists are all `1.` or numbered `1. 2. 3.`.

All other default rules stay on, including MD033 (no inline HTML) and MD060
(table pipe style: use `| --- | --- |` separators with spaces).

Existing Markdown that breaks the rules is fixed when it is next edited, not
in the setup change (CI lints changed files only). When you do rewrap a
file, change line breaks only, not wording.

Use `.markdownlintignore` for generated or vendored Markdown rather than
disabling rules globally; disable a single rule locally with
`<!-- markdownlint-disable MDxxx -->` and say why.
