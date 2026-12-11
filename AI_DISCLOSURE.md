---
tools-used:
  - OpenCode
models-used:
  - claude-opus-5-5
  - claude-sonnet-5-5
  - claude-sonnet-4-6
  - claude-opus-4-8
  - gpt-5.6-terra
  - gpt-6-astra
  - gpt-6.1-terra
  - gpt-6.2-astra
  - claude-fable-5-2
  - gpt-6.1-sol
  - claude-fable-5-2-fast
providers:
  - GitHub Copilot
  - Anthropic
  - OpenAI
scope:
  human-authored: >
    The skills added up to 2026-09-24 (the git history records no AI attribution for them), the repository scope and design decisions, and the review and live validation of everything merged.
  ai-assisted: >
    Skills and tooling added since then, including the install and validation scripts, the lint setup and the code-safety skill. Each AI-assisted commit names its models in an `Assisted-by` trailer, and a person reviews it before merging.
last-updated: 2026-12-10
---

# AI Disclosure

This file describes how AI tools are used in this repository. It is provided
for transparency in accordance with the
[BNL AI Policy](https://intranet.bnl.gov/itd/ai-policy.php) Transparency
principle and the BNL Generative AI Usage Guidelines.

## Disclosure levels

This repository uses the vocabulary of the
[W3C AI Content Disclosure Community
Group](https://www.w3.org/community/ai-content-disclosure/)
(a community-group effort, not a ratified W3C standard):

| Level | Meaning |
| --- | --- |
| `none` | No AI tools were used. |
| `ai-assisted` | AI contributed, but a human authored and reviewed. |
| `ai-generated` | AI generated the content; a human reviewed it. |
| `autonomous` | AI generated and published without human review. |

This repository is **`ai-assisted`**.

## Scope of AI use

- **Human-authored:** The skills added up to 2026-09-24 (the git history
  records no AI attribution for them), the repository scope and design
  decisions, and the review and live validation of everything merged.
- **AI-assisted:** Skills and tooling added since then, including the install
  and validation scripts, the lint setup and the code-safety skill. Each
  AI-assisted commit names its models in an `Assisted-by` trailer, and a person
  reviews it before merging.

## Tools and models

- Tools: OpenCode.
- Models: listed in the front matter. Each AI-assisted commit names the
  models in an `Assisted-by` trailer.

## Purpose of use

AI tools help draft and review skills, scripts and documentation. A person
decides what is merged.

## Input data

No secrets, tokens, credentials or personal data are submitted to external AI
services.

## Limitations

AI output can be wrong or incomplete. Review AI-assisted changes as you
would any other change.

## Reviewer disclaimer

A human reviews every change before it is merged. The reviewer is
responsible for the result, not the AI tool.
