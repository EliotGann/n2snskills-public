# Page skeletons for n2sndocs

Starting points for each section. Replace the angle-bracket text, delete
sections that do not apply, and match the structure of sibling pages in the
same directory. Pages have a single `#` title and normally no front matter.
Wrap prose at 80 columns.

After creating a page, add it to the `toctree` in the section's `index.md`:

````markdown
```{toctree}
:maxdepth: 1

existing-page
<new-page-stem>
```
````

## How-to guide (`how-to/<topic>/<task>.md`)

Task-oriented: the reader wants to get something done.

````markdown
# <Do the thing>

<One or two sentences: what this achieves and who needs it. Tag the first
acronym with {term}`ACRONYM`.>

## Prerequisites

- <Access, accounts or tools needed before starting>

## Steps

1. <First action.>

   ```bash
   <command>
   ```

2. <Second action. Say what the reader should see.>

## Verify

<How to confirm it worked, with the expected output.>

## Troubleshooting

<Known failures and fixes, or a link to the matching debugging page.>
````

## Debugging guide (`debugging/<system>.md`)

Diagnosis of a known failure mode.

````markdown
# Debugging <system>

<What the system does in one paragraph, and when to use this page.>

## Quick status check

```bash
<fastest command that shows whether it is healthy>
```

## Symptoms and causes

### <Symptom as the reader sees it>

<Likely cause, how to confirm it, and the fix.>

## Where things live

- {file}`<path to config>`: <what it controls>
- {file}`<path to logs>`: <what is logged>
````

## Explanation (`explanations/<topic>/<subject>.md`)

Background and reasoning, not steps.

````markdown
# <Subject>

<What this is and why it matters, in a short introduction.>

## Overview

<The main idea. A mermaid diagram is welcome here.>

```mermaid
flowchart LR
    A["<Node A>"] -->|"<label>"| B["<Node B>"]
```

## How it works

<The parts, how they interact, and the reasons for the design.>

## Related

- <Link to the how-to or reference page that puts this into practice.>
````

## Reference (`reference/<topic>/<subject>.md`)

Neutral facts and lookup tables.

````markdown
# <Subject>

<One paragraph saying what the page lists and how it is maintained.>

## <Category>

| Name | Description | Notes |
| --- | --- | --- |
| <item> | <what it is> | <constraint or owner> |
````

## Getting Started (`getting-started/`)

Only for content every newcomer needs before their first day. Keep it short,
ordered and link to how-to pages for detail. Check the existing
`getting-started/index.md` and match its toctree and tone; the playful voice
on that one page is intentional and is not to be copied into new pages.
