# Repo-shaped queue: tiers, who, and route chips

Status: implemented, 2026-10-18; see below.

> **Since then** (checked against the code on 2026-10-25):
> - The agent writes the description with the `declare_eyeball_dimensions` MCP tool.

## Intent

Eyeball is meant to sit on top of any repo, but its idea of how a check
varies is fixed: one optional role name from a declared list, and a
free/paid flag. Real products do not fit that. Take a
gym-management app: it has four ordered tiers — `free`, `extra`,
`pro`, `max` — whose included services decide which **duties** exist
(classes in every tier, coaching from `pro`, analytics at `max`). Roles
there are workplace-defined names with no fixed meaning; what changes
behaviour is the set of duties an employee's role carries. For example,
everyone in a gym may book a class and check its members
in, but once it is booked only someone with the classes
duty may edit it.

The owner asked whether the repo's own agent could build or change the
database tables to fit each repo. The answer this design takes is: the
agent shapes a **description** of how checks vary in its repo, and
eyeball stores tasks against it. The agent never changes eyeball's
database schema. This keeps one stable store (and verdict history safe)
while giving each repo its own dimensions.

The second half is the queue itself: the human wants to work a pass
tier by tier, and within a tier, account by account, and to cut across
all of that by page.

## Goals

1. A repo declares, in `.eyeball/config.json`, its ordered **tiers** and
   its **who** dimension: either plain **roles** (as today) or
   **duties**.
2. Every task carries at most one tier and one "who" value (a role, or
   a set of duties), validated against the declaration.
3. The queue — dashboard and mobile app — is grouped **tier first, then
   who**. Inside a group, checks keep the pending → failed → passed order.
   Groups with no checks are hidden.
4. A row of **route chips** (one per page path among the visible checks)
   filters every group at once. Several chips can be on; tapping an
   active chip turns it off; no chip on means no filter.
5. The eyeball skill teaches the agent to describe the repo and to file
   tasks against that description, including **one task per tier** when a
   feature exists in several tiers.
6. A repo that declares nothing (like eyeball itself today) sees one flat
   group, i.e. no visible change beyond the route chips.

## Non-goals

- The agent creating or altering eyeball's database tables. Ruled out
  above.
- Eyeball storing or showing test-account credentials. Logins are passed
  in the room chat; a group with no known login is the human's business.
- Modelling services, workplaces, or role names. Only tiers and duties
  reach eyeball; services matter only as the reason a duty exists in a
  tier.
- Arbitrary numbers of grouping levels. Exactly two: tier, then who.

## Anti-goals (would make this a failure even if it works)

- **Invented names for duty sets.** The owner explicitly rejected
  persona names ("Receptionist", "Class keeper") as confusing. A group is
  labelled by its duties: *Max · employee with bookings + classes
  duties*. Never a made-up name.
- Losing or reinterpreting existing verdicts when tasks are migrated.
- The same check appearing in two groups.

## Decisions

### The description (config)

The owner decided: tiers are ordered; "who" is roles or duties; one task
per tier. The exact shape is my call:

```json
{
  "tiers": ["free", "extra", "pro", "max"],
  "duties": {
    "classes": "free",
    "bookings": "free",
    "lockers": "free",
    "coaching": "pro",
    "analytics": "max"
  }
}
```

- `tiers`: ordered list of names, lowest first. Optional.
- `duties`: map from duty name to the **lowest tier where it exists**;
  because tiers are ordered and inclusive, a duty exists in that tier and
  every tier above it. With no `tiers`, the value is `null`. Optional.
- `roles` stays as today (a list of names). A repo declares **either**
  `roles` or `duties`, not both — config validation refuses both. *(My
  call; no case for both has come up.)*
- Who writes it: the agent proposes, the human agrees, then the agent
  writes it — the same rule the skill already has for `roles`.

### Task fields

- `tier`: one declared tier name, or `null` meaning "the same on every
  tier".
- `role`: unchanged — one declared role, or `null`.
- `duties`: a non-empty set of declared duty names, or `null` meaning
  "anyone in the workplace". Stored sorted, so the same set always
  groups together.
- Validation at filing time (MCP `create_eyeball` / `update_eyeball`):
  unknown tier or duty names are refused with the valid list, as `role`
  is today. A duty used under a tier below its starting tier is refused
  ("coaching does not exist on extra; it starts at pro").
- `role` and `duties` on the same task: refused.
- A task whose duties start above the lowest tier must name a tier:
  `tier = null` with `duties = [coaching]` is refused, because "every tier"
  would include tiers where coaching does not exist. *(My call.)*
- Tasks filed once per tier are **independent**: each has its own
  verdict, and `feature` ties them together as it does today. *(My call.)*
- Removing a tier, role or duty from the declaration, or switching a repo
  from `roles` to `duties`, is refused while **open** tasks (pending,
  screened, failed) still use the value. Passed and archived tasks keep
  their value and show under a "<value> (undeclared)" label. *(My call:
  history never blocks cleanup, and is never rewritten.)*

### Migrating `paid`

*(My call.)* The `paid` column becomes `tier`:

- `paid = 1` → `tier = "paid"`; `paid = 0` → `tier = null`.
- A repo with no `tiers` declared but with `paid` tasks behaves as if it
  declared `["free", "paid"]` until it declares its own. Declaring tiers
  that do not include `paid` leaves those tasks visible under a
  **"paid (undeclared)"** group rather than hiding or deleting them.
- `create_eyeball(paid=true)` keeps working as an alias for
  `tier="paid"` in repos with no declared tiers; in a repo that declares
  tiers it is refused with a pointer to `tier`.
- Verdict history, notes and previews are untouched.
- No remap (the owner's decision): in a repo that declares its own tiers,
  old `paid` tasks stay in the "paid (undeclared)" group until the agent
  re-files them under the right tier with `update_eyeball` once the
  updated skill is in that repo. The skill tells it to do so.

### Grouping

- Order of tier groups: declared order, highest tier first? **No —
  lowest first**, matching the declaration. *(My call.)* Tasks with
  `tier = null` form an **"Any tier"** group shown before the declared
  tiers.
- Inside a tier: who-groups. For roles: declared role order, then
  "Anyone" for `role = null`. For duties: "Anyone in the workplace"
  (`duties = null`) first, then sets ordered by size, then
  alphabetically.
- Labels: *Pro · admin*, *Max · employee with bookings + classes
  duties*, *Any tier · anyone*.
- Inside a who-group: the existing zones (pending, screened, failed,
  passed) in today's order, each check showing its route. The current
  per-page rows inside a zone are replaced by the route chips. *(My
  call — four nested levels would be too deep; flag if the page rows
  are missed.)*
- Groups collapse and expand; the dashboard remembers which per browser,
  the app per server. *(My call.)*
- Keyboard order (j/k) and "next after verdict" follow the new grouping:
  the next pending check in the same group first, then the next group.

### Route chips

- One chip per distinct `path` among checks that survive any other
  filter, sorted by path; previews (hosted HTML) share one **"Previews"**
  chip.
- Multi-select; OR between chips; tap again to turn off; "All" clears.
- Each chip shows a count of pending checks under it.
- Dashboard: remembered per browser. App: per server tab.

### What replaces the pickers

The role picker and the free/paid tier picker are removed; the groups
do their job (a tester works one group at a time). Token visibility never
depended on them: `remoteauth.visibility` filters only on probes and
sharing, so tester and probe tokens see the same tasks as before. *(My
call.)*

A repo with nothing declared shows its checks as one list with no group
header, exactly as today minus the page rows. *(My call.)*

### Screener

The screener's task block today prints `role:` and `tier: paid`. It
prints `tier: <name>` and either `role: <name>` or
`duties: <a>, <b>` instead, with its prompt wording updated to say the
human left the browser signed in as an employee with exactly those
duties on a workplace of that tier.

### The skill

The eyeball skill's "One role per task" and "Paid tiers" sections are
rewritten around the description:

- Look at the repo for tiers/plans and for how permissions work (fixed
  roles vs. assignable duties). Propose `tiers` and `roles` *or*
  `duties` to the human; write them only after agreement.
- One task per tier the check applies to. One task per who-value.
- `what_to_check` assumes the human is signed in as an employee with
  exactly the task's duties, on a workplace of the task's tier; it never
  includes login or setup steps and never names a persona.
- The agent can update the description later (a new duty, a new tier);
  removing a value that tasks still use is refused by the tools.

### Mobile app

Same grouping, labels, chips and collapse behaviour on the app's queue
screen, from the same task fields. The app gets the declaration from the
server it already polls (the `/api/config`-style payload carrying
`roles` today).

## Left to the builder

- Database migration mechanics (new columns vs. a JSON column for
  `duties`), API field names beyond `tier`/`duties`, and how the
  declaration travels to the web and app.
- Exact visuals of groups, chips and collapse controls, within the
  existing dashboard and app styles.
- Whether `update_eyeball` can move a task between tiers (it should be
  able to; status stays as is).

## Not in this design

- An "Ask in room" button on a group that posts "Need a login: Max ·
  employee with bookings + classes duties". Suggested, not agreed.
