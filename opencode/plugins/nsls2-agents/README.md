# nsls2-agents

OpenCode 2 plugin that loads the shared NSLS-II agents
([`../../agents/`](../../agents/)) so that each user can still choose their
`mode` and `model`. Every agent is opt-in: the plugin creates only the agents a
user names in its options, and nothing without them.

## Why

OpenCode reads its managed directory last: an agent file in
`/etc/opencode/agents` wins over every other setting, a user's own
`opencode.json` included. Tested on OpenCode 2.3.0: with the shared agents
there, `"agents": { "code-critic": { "mode": "all" } }` in a user's
`opencode.json` was ignored, so nobody could put a shared subagent in their
agent cycle or give it a model. The [OpenCode documentation](https://opencode.ai/docs/config)
says the same: managed settings cannot be overridden by users or projects.

A plugin works the other way round. Agents a plugin creates are the base that
all configuration is applied on top of, so the deployment publishes the agent
files into this plugin's own `agents/` folder, which OpenCode does not read, and
the plugin creates the agents from them.

## When it is active

OpenCode loads it from `/etc/opencode/plugins` on every host and in the
`bwopencode2` sandbox, so it needs no switch, and it does nothing until a user
names agents in its options. The deployment fills `agents/` next to `index.js`
from `opencode/agents/` of this repository. In a clone of the repository the
folder does not exist, and the plugin does nothing. This is the one plugin that
is not switched on by a launcher variable (rule 1 in
[`../README.md`](../README.md)): with no options it creates nothing, makes no
request, reads no credential and changes no other setting.

A session that has no `opencode.json` of its own, such as a beamline agent
started with `bla` (its `$HOME` is empty, and `bwopencode2` does not pass on the
host's configuration), gets no shared agent unless its launcher supplies a
configuration that lists the plugin.

## Turning on agents

A user lists the plugin in their own `opencode.json` with the agents they want:

```json
{
  "plugins": [
    {
      "package": "/etc/opencode/plugins/nsls2-agents",
      "options": { "agents": ["docs-writer", "presentation-plan"] }
    }
  ]
}
```

- `"agents": "*"` turns on every shared agent, including ones added later.
- Without `agents`, or with an empty list, no agent is created.
- A name with no agent file logs one warning for that name and is ignored; the
  other names in the list still turn on their agents, so a typo does not switch
  off the rest. An `agents` value that is not `"*"` or a list of strings logs one
  warning and turns nothing on.
- **The `package` path must be exactly `/etc/opencode/plugins/nsls2-agents`.**
  OpenCode identifies a plugin by the path it is loaded from. The same path in
  the user's configuration replaces the automatic entry, so the plugin loads
  once with the options. A different path to the same folder (a link, or
  `/nsls2/agents/opencode/plugins/nsls2-agents`) loads a second entry, OpenCode
  keeps the first, and the options are ignored without an error.

## What it does

For each `<name>.md` in `agents/` that the options ask for (lowercase letters,
digits and single hyphens), it reads the YAML frontmatter with OpenCode's own
parser (`Bun.YAML`) and creates the agent `<name>` with:

| Agent field | From the file |
| --- | --- |
| `description` | `description` (required) |
| `mode` | `mode`; `subagent` if missing or not `primary`, `subagent` or `all` |
| `color` | `color`, if set |
| `permissions` | `permissions` (required, not empty), every rule in order |
| `system` | the Markdown body |

It skips, with one warning in the server log, a file without frontmatter or a
`description`, a file with no `permissions` (missing, blank or empty), and a
file whose `permissions` are not all `{ action, resource, effect }` rules.
OpenCode allows every action that no rule denies, so an agent with none or
only some of its rules would be allowed more than its file says. It never
replaces a built-in agent (`build`, `plan`, `explore` and the others). OpenCode
without `Bun.YAML` gets one warning and no shared agents.

## What a user can change

Everything in the user's own configuration is applied after the plugin, the
same way it is for any other agent:

- `mode` and `model` in `"agents": { "<name>": { ... } }` replace the file's;
- `permissions` there are added after the file's rules, and the last matching
  rule wins, so a user can loosen a shared agent **for themselves**. That is the
  same as copying the file under another name, which anyone can do, so it is
  not prevented;
- an agent file of the same name in the user's own agents directory is applied
  on top as well: its description, mode and instructions replace the shared
  ones, and its rules are added after the shared rules.

Tested on OpenCode 2.3.0 with `opencode debug agents --standalone`, with the
plugin discovered from a plugins directory (as `/etc/opencode/plugins` is) and
copies of the agents renamed `zz-*`:

- no `plugins` entry, and an entry with no options: no shared agent;
- `"agents": ["<name>"]` with the exact path: that agent, with all its rules;
- `"agents": "*"`: every shared agent;
- an unknown name: one warning and no agent; a list with one valid and two
  unknown names: the valid agent and one warning per unknown name;
  `"agents": 5`: one warning and no agent;
- a user's `"mode": "all"` and a user's model took effect;
- a different path to the same folder: loaded once, options ignored (above);
- files without a description, with missing, blank or empty `permissions`, or
  with an unreadable rule were skipped with a warning (earlier version); `build`
  was never changed.

## Files

`index.js` is the plugin. There are no dependencies: the published tree is
read-only. `agents/` is created by the deployment, not kept in this repository.
