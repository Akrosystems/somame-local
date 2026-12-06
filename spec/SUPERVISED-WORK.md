# The Supervised Work Specification, version 1.0

An open specification for software agents that act on behalf of people:
what they may do on their own, what must come back to a person, how that is
decided, and how it is recorded so anyone can check it later. Somame Local
(MIT) and Somame Cloud implement it; any system may.

## 1. Actions

Every action an agent takes belongs to one class:

| Class | Changes anything? | Examples |
| --- | --- | --- |
| `read` | No | Read a file, search, list records |
| `draft` | No | Write a draft for a person to use |
| `create` | Yes | Create a record, a page, a task for someone |
| `update` | Yes | Change a record or a file |
| `delete` | Yes | Delete anything |
| `move_money` | Yes | Pay, refund, transfer |
| `publish_external` | Yes | Post, send or publish outside the organisation |
| `change_access` | Yes | Grant or remove permissions |
| `execute` | Yes | Run a command or code |

Each action is also **reversible**, **costly** to reverse, or
**irreversible**.

## 2. Supervision levels

| Level | Name | Behaviour |
| --- | --- | --- |
| 0 | Read only | Writes are blocked; reads and drafts are allowed |
| 1 | Approve every write | Every write waits for a person (the default) |
| 2 | Notify and undo | Writes land, a person is told, an undo is kept |
| 3 | Autonomous, audited | Routine writes proceed and are logged |

## 3. The decision

For an action, its reversibility and the agent's level, in this order:

1. `read` and `draft` are allowed at every level (rule `inert`).
2. At level 0 every other action is blocked: it cannot run and nobody can
   approve it into running (rule `read_only`).
3. `delete`, `move_money`, `publish_external` and `change_access` need a
   person at every other level, however trusted the agent (rule
   `mandatory`). An implementation may add to this set; it may never
   remove from it.
4. An irreversible action needs a person at every other level (rule
   `irreversible`).
5. At level 1 any other write needs a person; at levels 2 and 3 it is
   allowed (rule `supervision`); at level 2 an undo must be kept.

So a mandatory or irreversible action is never allowed on an agent's own
authority at any level.

`spec/conformance.json` lists the decision for every combination (108
cases). An implementation conforms only if it reproduces every row:

```bash
somame-local conform spec/conformance.json
```

## 4. Approvals

An action that needs a person is held, with the exact change (before and
after where there is one), the rule that held it and the reason in plain
words. The first answer from a named person decides it. No answer within
the implementation's stated time is a refusal, never an approval.

## 5. The record

Every decision and action is written to an append-only log in which each
entry carries the hash of the one before it, so editing or deleting any
entry breaks the chain from that point. A conforming implementation exports
the log as JSON lines that `somame-local verify FILE` checks independently.
Each executed action records at least: who acted, on whose behalf, the
action class, the target, the rule that decided, and who approved it.

## 6. Figures

A number an agent reports carries where it came from: measured from a
named source, stated by a person, or estimated with its method. A figure
with no source is shown as unknown with the reason, never as zero.

## 7. Versioning

This is version 1.0. A later version may add action classes or rules that
ask more often; it will never make a mandatory escalation optional.
