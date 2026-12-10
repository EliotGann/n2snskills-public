---
name: skill-creator
description: Create new skills, modify and improve existing skills, and measure skill performance. Use when users want to create a skill from scratch, edit or optimize an existing skill, test a skill against realistic prompts, or iterate on skill quality. Also use when someone says "turn this into a skill" or asks to capture a workflow as a reusable skill.
---


# Skill Creator

A skill for creating new skills and iteratively improving them.

The process of creating a skill:

1. Decide what the skill should do and roughly how
2. Write a draft of the skill
3. Create test prompts and run them (with and without the skill)
4. Evaluate the results with the user — both qualitative review and
   quantitative assertions
5. Rewrite the skill based on feedback
6. Repeat until satisfied
7. Expand the test set and try again at larger scale

Your job is to figure out where the user is in this process and help them
progress. Maybe they want to make a skill from scratch — help them narrow
scope, write a draft, test it, and iterate. Maybe they already have a draft —
go straight to eval/iterate. Be flexible. If the user says "I don't need
evaluations, just vibe with me," do that instead.

## Communicating with the user

Skill creation attracts users across a wide range of technical familiarity.
Pay attention to context cues to understand how to phrase your communication.

- "evaluation" and "benchmark" are borderline but OK for most users
- For "JSON" and "assertion," look for cues that the user knows what those are
  before using them without explanation
- It's OK to briefly explain terms if you're in doubt

---

## Creating a skill

### Capture Intent

Start by understanding the user's intent. The current conversation might
already contain a workflow the user wants to capture (e.g., they say "turn
this into a skill"). If so, extract answers from the conversation history —
the tools used, the sequence of steps, corrections the user made,
input/output formats observed. The user may need to fill gaps and should
confirm before proceeding.

1. What should this skill enable the agent to do?
2. When should this skill trigger? (what user phrases/contexts)
3. What's the expected output format?
4. Should we set up test cases to verify the skill works? Skills with
   objectively verifiable outputs (file transforms, data extraction, code
   generation, fixed workflow steps) benefit from test cases. Skills with
   subjective outputs (writing style, art) often don't. Suggest the
   appropriate default based on the skill type, but let the user decide.

### Interview and Research

Proactively ask questions about edge cases, input/output formats, example
files, success criteria, and dependencies. Wait to write test prompts until
you've ironed this out.

If useful tools are available for research (searching docs, finding similar
skills, looking up best practices), use them. Come prepared with context to
reduce burden on the user.

### Write the SKILL.md

Based on the user interview, fill in these components:

- **name**: Skill identifier. It must be 1-64 characters, match
  `^[a-z0-9]+(-[a-z0-9]+)*$` (lowercase letters, digits, and single hyphens),
  and MUST equal the skill's directory name. Skills in the NSLS2/n2snskills
  repo are flat under `skills/` (agents only look one level deep, so never
  nest them), and beamline-specific skills are named
  `nsls2-<beamline>-<topic>` (for example `nsls2-smi-saxs-reduction`).
- **description**: When to trigger, what it does. It must be 1-1024
  characters. This is the primary triggering mechanism — include both what the
  skill does AND specific contexts for when to use it. All "when to use" info
  goes here, not in the body. Descriptions should be somewhat "pushy" to
  combat undertriggering. For example, instead of "How to deploy to Azure,"
  write "How to deploy to Azure. Use this skill whenever the user mentions
  Azure deployments, Bicep templates, container registries, or CI/CD
  pipelines targeting Azure, even if they don't explicitly ask for a
  'deployment.'"
- **The rest of the skill body**: The actual instructions, patterns,
  reference material

### Skill Writing Guide

#### Anatomy of a Skill

```text
skill-name/
├── SKILL.md (required)
│   ├── YAML frontmatter (name, description required)
│   └── Markdown instructions
└── Bundled Resources (optional)
    ├── scripts/    - Executable code for deterministic/repetitive tasks
    ├── references/ - Docs loaded into context as needed
    └── assets/     - Files used in output (templates, icons, fonts)
```

#### Progressive Disclosure

Skills use a three-level loading system:

1. **Metadata** (name + description) — Always in context (~100 words)
2. **SKILL.md body** — In context whenever skill triggers (<500 lines ideal)
3. **Bundled resources** — As needed (unlimited, scripts can execute without
   loading)

Key patterns:

- Keep SKILL.md under 500 lines. If approaching this limit, add hierarchy
  with clear pointers about where to look next.
- Reference files clearly from SKILL.md with guidance on when to read them
- For large reference files (>300 lines), include a table of contents

**Domain organization** — when a skill supports multiple domains/frameworks,
organize by variant:

```text
cloud-deploy/
├── SKILL.md (workflow + selection)
└── references/
    ├── aws.md
    ├── gcp.md
    └── azure.md
```

The agent reads only the relevant reference file.

#### Writing Patterns

Prefer using the imperative form in instructions.

**Defining output formats:**

```markdown
## Report structure
ALWAYS use this exact template:
# [Title]
## Executive summary
## Key findings
## Recommendations
```

**Examples pattern:**

```markdown
## Commit message format
**Example 1:**
Input: Added user authentication with JWT tokens
Output: feat(auth): implement JWT-based authentication
```

### Writing Style

Explain to the model *why* things are important rather than using
heavy-handed MUSTs. Use theory of mind and make the skill general rather than
overly narrow to specific examples.

If you find yourself writing ALWAYS or NEVER in all caps, or using super
rigid structures, that's a yellow flag — reframe and explain the reasoning so
the model understands why the thing you're asking for is important. That's a
more effective approach than brute-force instruction.

Start by writing a draft, then look at it with fresh eyes and improve it.

### Self-Improvement Section

Every skill should end with a self-improvement section that tells the agent
what to capture when it encounters gaps, failures, or new patterns, and how to
get the change into the skill. The installed copy of a skill is read-only and
shared, so the agent proposes the change: it tells the user and encourages a
pull request to `NSLS2/n2snskills`; it does not edit the installed copy.

Every section ends with the same "Proposing the change" paragraph, **copied
word for word** from the example below (or from any other skill). It is
repeated in each skill on purpose: an agent that loads one skill must see it
there, so do not replace it with a pointer to another skill or file. Do not
reword it per skill; add skill-specific guidance above it. The price is one
copy per skill, so when the wording changes, change every copy in one pull
request (`grep -rl "Proposing the change" skills/` lists them). Example:

````markdown
## Self-Improvement

After using this skill:
1. **If something failed or was wrong**: propose an update to the relevant
   section or a new gotcha.
2. **If a new pattern emerged**: propose adding it or a new section.
3. **If a workaround was needed**: propose documenting it inline where the
   original guidance was.

**Proposing the change.** The installed copy of this skill is read-only and
shared by every NSLS-II user, so do not edit it; the updates described above are
proposals. When something here was wrong or missing and the lesson would help
other users, tell the user at the end of the task what should change and why,
and encourage them to open a pull request to `NSLS2/n2snskills`. If they agree,
make the change in a worktree of that repository based on `upstream/main` and
follow the `nsls2-commit` skill to commit it and hand over the pull request
command. A lesson that only applies to one repository belongs in that
repository's `AGENTS.md` instead. Suggest this once per session and do not
interrupt the task for it.
````

---

## Test Cases

After writing the skill draft, come up with 2-3 realistic test prompts — the
kind of thing a real user would actually say. Share them with the user: "Here
are a few test cases I'd like to try. Do these look right, or do you want to
add more?"

Write every prompt, file and expected output with made-up values (see
"Tests, evals and examples hold no real data" under "NSLS2 Skills Repo
Conventions"): never a real host, address, person, proposal, channel or ID
from the session you tested in.

Save test cases to `evals/evals.json` in the skill's workspace directory:

```json
{
  "skill_name": "example-skill",
  "evals": [
    {
      "id": 1,
      "prompt": "User's task prompt",
      "expected_output": "Description of expected result",
      "assertions": [],
      "files": []
    }
  ]
}
```

---

## Running and Evaluating Test Cases

Put results in `<skill-name>-workspace/` as a sibling to the skill directory.
Within the workspace, organize results by iteration (`iteration-1/`,
`iteration-2/`, etc.) and within that, each test case gets a directory
(`eval-0/`, `eval-1/`, etc.). Create directories as you go.

### Step 1: Run all test cases (with-skill AND baseline)

For each test case, run two versions — one with the skill, one without. Launch
them in parallel using your subagent/task tool if available. If subagents
aren't available, run them sequentially.

**With-skill run:** Execute the task prompt while following the skill's
instructions. Save outputs to
`<workspace>/iteration-N/eval-ID/with_skill/outputs/`.

**Baseline run** (same prompt, no skill loaded):

- **Creating a new skill**: Run without the skill at all. Save to
  `without_skill/outputs/`.
- **Improving an existing skill**: Run with the old version. Before editing,
  snapshot the skill, then use the snapshot for the baseline. Save to
  `old_skill/outputs/`.

Write an `eval_metadata.json` for each test case. Give each eval a
descriptive name based on what it's testing.

```json
{
  "eval_id": 0,
  "eval_name": "descriptive-name-here",
  "prompt": "The user's task prompt",
  "assertions": []
}
```

### Step 2: Draft assertions while runs are in progress

Use the time productively — draft quantitative assertions for each test case
and explain them to the user. Good assertions are objectively verifiable and
have descriptive names. Subjective skills (writing style, design quality) are
better evaluated qualitatively — don't force assertions onto things that need
human judgment.

Update the `eval_metadata.json` files and `evals/evals.json` with the
assertions.

### Step 3: Capture timing and results

When each run completes, save timing data to `timing.json` in the run
directory:

```json
{
  "total_tokens": 84852,
  "duration_ms": 23332,
  "total_duration_seconds": 23.3
}
```

### Step 4: Grade and present results

Once all runs are done:

1. **Grade each run** — evaluate each assertion against the outputs. For
   assertions that can be checked programmatically, write and run a script.
   Save results to `grading.json`:

   ```json
   {
     "eval_id": 0,
     "expectations": [
       {"text": "Output contains valid JSON", "passed": true, "evidence": "Parsed successfully"},
       {"text": "Includes all required fields", "passed": false, "evidence": "Missing 'description' field"}
     ]
   }
   ```

2. **Aggregate results** — compute pass rates for with-skill vs baseline. Note
   time and token differences.

3. **Present to the user** — show a summary of each test case: the prompt, key
   outputs, assertion results, and any observations. Highlight patterns the
   aggregate stats might hide (assertions that always pass regardless of
   skill, high-variance results, time/token tradeoffs).

### Step 5: Get feedback

Ask the user to review the results. Empty feedback means they thought it was
fine. Focus improvements on test cases where the user had specific complaints.

---

## Improving the skill

### How to think about improvements

1. **Generalize from the feedback.** You're iterating on a few examples to
   move fast, but the skill will be used across many different prompts. Rather
   than putting in fiddly overfitty changes or oppressively constrictive
   MUSTs, try branching out with different metaphors or recommending
   different patterns.

2. **Keep the prompt lean.** Remove things that aren't pulling their weight.
   Read the transcripts, not just the final outputs — if the skill makes the
   model waste time on unproductive steps, trim those parts.

3. **Explain the why.** Try hard to explain the reasoning behind everything
   you're asking the model to do. Even if the feedback is terse, understand
   the task and transmit that understanding into the instructions.

4. **Look for repeated work across test cases.** If all test runs
   independently wrote similar helper scripts or took the same multi-step
   approach, the skill should bundle that script. Write it once, put it in
   `scripts/`, and reference it from the skill. Write it in Python and run it
   with `uv` or pixi, not as a long bash script (see "Scripts" under "NSLS2
   Skills Repo Conventions").

Take your time. Write a draft revision, then look at it fresh and improve it.

### The iteration loop

After improving the skill:

1. Apply improvements to the skill
2. Rerun all test cases into a new `iteration-N+1/` directory, including
   baseline runs
3. Present results to the user with comparison to previous iteration
4. Wait for feedback, improve again, repeat

Keep going until:

- The user says they're happy
- The feedback is all empty (everything looks good)
- You're not making meaningful progress

---

## NSLS2 Skills Repo Conventions

The [`NSLS2/n2snskills`](https://github.com/NSLS2/n2snskills) repo is for
**portable** best practices — skills that work across many repos — and for
single-beamline skills named `nsls2-<beamline>-<topic>`. Before adding a skill
there, check it's in scope: if the workflow only makes sense inside a single
non-beamline repo (its file layout, build commands, deployment config), it
belongs in that repo's own `AGENTS.md`, not here. Tell the user so rather than
adding it.

Keep site-specific facts (internal hostnames and endpoints, directory layout,
LDAP attribute meanings) out of a skill: they live in `_site/nsls2.md` (prose)
and `_site/nsls2.env` (data for scripts), rendered by the deployment beside the
skills and not in this repository. A skill reads them as `../_site/nsls2.md`
relative to its own directory, and a script resolves its own path through
symbolic links before looking for `_site`. It stops with a clear message if the
file is missing.
Facts from public sources may stay in the skill.

### Tests, evals and examples hold no real data

The repository is public, and the rule above applies to **everything** that
goes with the skill: `tests/test_<skill>.py`, `evals/evals.json`, eval
fixtures, examples in `SKILL.md` and `references/`, commit messages and the
pull request body. A test is where real values leak most easily, because it
is written from what a real run returned. Before committing, replace every
value copied from `_site/`, a live service, a log, a host, your mailbox,
calendar or Slack with an invented one:

- **Addresses:** the documentation ranges `192.0.2.0/24`, `198.51.100.0/24`,
  `203.0.113.0/24` and `2001:db8::/32`. Not `10.0.0.x` or any other private
  range: the site uses some of them.
- **Hosts:** names under `example.nsls2.bnl.gov`; workstations like
  `xf00id1-ws1`; invented switch, building, account and group names.
- **Directory:** `OU=Users` style names, made-up `extensionAttributeN`
  numbers.
- **People:** `Alice Example`, `alice@example.org`, never a colleague's (or
  your own) name, title, e-mail or username.
- **IDs:** obvious placeholders (`C0123456789`, `U0AAAAAAA`,
  `11111111-2222-3333-4444-555555555555`, `1600000000` for a meeting); never a
  real tenant, subscription, workspace, channel, proposal or meeting ID.
- **Secrets:** fake values that are clearly fake; see `.gitleaks.toml` before
  adding anything that looks like a key.

Run the `check-site-facts` pre-commit hook on an NSLS-II host (where it can
read the deployed site files) before handing over, and fix a finding by
changing the value, never by allowlisting it.

Structured data (lists, nested settings) goes in `_site/<scope>.json`, where the
scope is `nsls2` or a beamline "tla" or endstation name. Follow "Structured site
data" in the repo's `README.md`. The key points, which decide where each piece
of work goes:

- The code, the schema and the tests are in this repository, in the skill. The
  skill validates the file when it reads it and says clearly what is missing or
  invalid. Never copy skill code into another repository.
- The deployment (Ansible) supplies **data only**. Before finishing, list
  exactly which file and keys it must provide, with a synthetic example, and
  put that list in the pull request. Write no Ansible code, tests, validators or
  pixi and pre-commit changes, and do not touch roles that run on every host.
- Per-host facts (host name, account, home directory) are found by the skill at
  run time; `_site/` is one tree shared by every host.
- Never edit `/etc/opencode/AGENTS.md`. The skill's `description` is what
  selects it. Default context for one account or project belongs in that
  account's or project's own `AGENTS.md`.
- Keep a first pull request small enough to read: the skill core first, large
  reference material in later ones.

If a request would need more than data from the deployment, tell the user and
stop; do not build it into the skill.

### Scripts

Write scripts in Python. Use a shell script only when one is really needed, and
keep it to a few lines: do not write long bash (no hand-written option parsing,
no JSON or TOML handling in `sed` or `awk`, no nested conditionals). A shell
script that grows past about 30 lines is rewritten in Python. A script that
needs the site file, a token or a service uses the shared library (see "The
shared library" below), and every script is kept fast (see "Speed"). Follow
"Scripts in skills" in the repo's `README.md`:

- Run Python with `uv` or with pixi, not the system `python3` (3.6 on RHEL 8,
  3.9 on RHEL 9, 3.12 on RHEL 10). The `base` role installs both on every
  managed host.
- Default to `uv`: one executable file that starts with
  `#!/usr/bin/env -S uv run --script` and an inline `# /// script` block with
  `requires-python` and `dependencies` (an empty list for the standard library;
  otherwise pin each package with `==`). Example:
  `skills/satellite-read/scripts/satellite_read.py`.
- Use `pixi exec` when you need conda packages (OpenCV and other compiled
  libraries), through a thin wrapper such as
  `skills/image-enhancer/scripts/image-enhance`:
  `pixi exec --quiet -s "python=3.13" -s "<package>==<tested version>" --
  python "$here/<script>.py" "$@"`. List every package the script imports.
- Pin every package. Never use `pip`, a hand-made `venv` or user site-packages,
  never set `UV_CACHE_DIR` or `PIXI_CACHE_*` in a skill, and if `uv` or `pixi`
  is missing or the download fails, print the error and exit non-zero instead
  of using another `python3`.

#### The shared library

Before writing a script that reads the site file, uses a token or calls a
service, read `skills/_lib/n2sn_skills.py` and use it. Do not copy its code
into the script: a fix then has to be made in every copy.

- It holds the site file reader (`SiteFile`: data only, strict characters,
  https URLs under the site domain), `endpoint` (URL, role, scope and token
  file), `load_token` (read, retried while the host rewrites it, expiry
  checked, never printed), `Client` and `Transport` (GET only, no proxy, no
  redirects, one kept-alive connection, compressed answers, an overall time
  limit, a pause between requests, 401 and 403 messages), `show_failure`,
  `parse_time`, `parse_duration` and `eastern`.
- A script imports it from the directory beside the skills, which is published
  with them: `sys.path.insert(0, str(Path(__file__).resolve().parents[2] /
  "_lib"))` and `import n2sn_skills as lib`. It needs no package, so the script
  keeps `dependencies = []`.
- The library already refuses what a skill must refuse: a URL outside the site
  domain, a request that would leave the endpoint's host, an answer that is cut
  short or too large. Pass the paths the script may use as `allow`.
- Give the script a `run(argv, site_file=None, transport=None, clock=None)`
  function that returns the exit code, and test it as `tests/test_loki.py`
  does: a fake transport that records the request, a fake clock, a made-up site
  file and token. `tests/test_scripts_share_checks.py` runs the same site-file
  and token cases against every script that uses the library: add yours there.
- If several skills need something the library lacks, add it to the library in
  its own commit, with tests in `tests/test_lib.py`, and keep what a function
  already does: every script uses it. Do not add anything that sends a token
  anywhere but to the endpoint's own host.

#### Speed

A script runs in every agent session, so keep it fast without making it harder
to read. Most of a command's time is the service's answer, so save requests
first:

- Use the library's client: one HTTPS connection for all of a command's
  requests (about 10 ms saved per request) and compressed answers. Its pause
  between requests applies from the third request on; keep it.
- Make only the requests a command needs: stop as soon as the limit is
  reached, count windows or pages before building them, and read the token once.
- Load a heavy module only in the command that needs it: `asyncio`,
  `websockets`, `zoneinfo`, `subprocess` and the like are imported inside that
  command, not at the top of the file (the library already does this for
  `http.client` and `ssl`).
- Write plain loops, small functions and a table for simple commands. Do not add
  caching or tricks that save under a millisecond.
- Check it: `--help` should take well under 60 ms through `uv run --script`
  (the library alone is about 10 ms), a test should check that `--help`
  imports none of the heavy modules (see `StartUp` in `tests/test_loki.py`),
  and the fake-server tests should count requests so that extra ones are
  noticed. A command that makes one request takes about as long as `curl` and
  `jq` did (a Python start is 15 to 20 ms); it is faster when it makes several.

When a skill is in scope, follow the "Adding New Skills" steps in the repo's
`README.md` (create `skills/<name>/SKILL.md`, run `scripts/validate_skills.py`)
and include a Self-Improvement section that ends with the "Proposing the
change" paragraph, copied word for word from the example above (see
"Self-Improvement Section"). The validator checks that the
name equals the directory name, that the name matches the allowed pattern, and
that the description length is valid; the same check runs in pre-commit and
before every publish.

A new beamline needs a line in the repo's `CODEOWNERS` (pattern
`/skills/nsls2-<beamline>-*/` owned by that beamline's GitHub team), added in
the same PR as its first skill. The DSSI change advisory board
(`@nsls2/dssi-change-advisory-board`) owns everything else by default and
approves that PR.

Skills are published to every host when merged to main, so never put
credentials, tokens, private keys, or access-control bypasses in a skill.

---

## Self-Improvement

After using this skill to create or improve another skill:

1. **If the process was confusing or inefficient**: update the relevant
   section with clearer guidance.
2. **If a new pattern for skill writing emerged**: add it to the Writing
   Guide.
3. **If the test/eval workflow had gaps**: update the Running and Evaluating
   section.
4. **If repo conventions changed**: update the repo's `README.md` (the source
   of truth), then adjust the pointer in the NSLS2 Skills Repo Conventions
   section if needed.

**Proposing the change.** The installed copy of this skill is read-only and
shared by every NSLS-II user, so do not edit it; the updates described above are
proposals. When something here was wrong or missing and the lesson would help
other users, tell the user at the end of the task what should change and why,
and encourage them to open a pull request to `NSLS2/n2snskills`. If they agree,
make the change in a worktree of that repository based on `upstream/main` and
follow the `nsls2-commit` skill to commit it and hand over the pull request
command. A lesson that only applies to one repository belongs in that
repository's `AGENTS.md` instead. Suggest this once per session and do not
interrupt the task for it.
