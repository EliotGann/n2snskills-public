# AI_DISCLOSURE.md

Template: `assets/AI_DISCLOSURE.md.tmpl`, consistent with the n2sndocs
policy (`NSLS2/n2sndocs`, `AI_DISCLOSURE.md` and
`explanations/policies/ai-coding-policy.md`).

## Fill in, or ask

| Placeholder | Source |
| --- | --- |
| `__TOOLS__` | the agent tool in use (for example `OpenCode`) |
| `__MODELS__` | models that materially contributed to this repository: the current model from the model announcement, plus any earlier ones **the user names**. One list item per model |
| `__PROVIDERS__` | the providers of those models (for example `Anthropic`) |
| `__LEVEL__` | usually `ai-assisted`; ask if unsure |
| `__SCOPE_HUMAN__`, `__SCOPE_AI__` | **ask the user**: what is human-authored (policy, decisions, live validation) and what is AI-assisted (code, tests, docs, all reviewed) |
| `__PURPOSE__` | one sentence on why AI is used here; ask |
| `__INPUT_DATA__` | see below; ask whether the repository handles secrets or personal data and, for an existing repository, whether earlier AI sessions could have seen secrets |
| `__DATE__` | today, `YYYY-MM-DD` |

Never guess the scope, earlier models or data handling; a wrong disclosure
is worse than a question. For list fields with several values, repeat the
`- item` line.

## Input data wording

Make the secrets statement conditional; never assert it without evidence:

- **New repository:** state that no secrets, tokens, credentials or
  decrypted vault values are submitted to any AI service. This applies from
  now on (going forward).
- **Existing repository:** ask the user whether any earlier AI session could
  have seen credentials or decrypted vault values. Write the no-secrets
  statement only if the user confirms it for the whole history. Otherwise
  describe the handling the user gives, or say that handling is uncertain
  (for example "Earlier AI sessions may have had access to credentials;
  handling is uncertain; secrets are not submitted going forward."). Never
  reproduce any sensitive value in the file.

Then, depending on the answer:

- No personal data: "No personal data was submitted."
- The repository or its tools deliberately bring personal data into the
  agent session (for example a directory lookup skill): say which data
  (names, e-mail, life/guest numbers, ...) and that it is retrieved only to
  answer the user's query.
- Live secrets are used by the code: say how they were validated outside
  the AI session (direct CLI checks, never pasted into a prompt).

## When it already exists

Update `models-used` and `last-updated` if a new model contributed, and add
missing sections; never rewrite existing scope statements without asking.
