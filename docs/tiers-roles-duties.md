# Tiers, roles and duties

Eyeball sits on any repo, so each repo describes how its checks vary: by
role, or by plan tier and duty. Back to the [README](../README.md).

## Contents

- [Declaring dimensions](#declaring-dimensions)
  - [Who writes the declaration](#who-writes-the-declaration)
  - [Plain roles](#plain-roles)
  - [Tiers and duties](#tiers-and-duties)
- [Filing tasks against them](#filing-tasks-against-them)
  - [One task per tier](#one-task-per-tier)
  - [Duties, not personas](#duties-not-personas)
- [The grouped queue](#the-grouped-queue)
  - [Groups](#groups)
  - [Route chips](#route-chips)
  - [Test account logins](#test-account-logins)
- [Changing the declaration](#changing-the-declaration)
  - [Removing a value](#removing-a-value)
  - [Tasks from the old paid flag](#tasks-from-the-old-paid-flag)

## Declaring dimensions

### Who writes the declaration

The agent proposes, you agree, and the agent writes the declaration to
`.eyeball/config.json` with the `declare_eyeball_dimensions` tool. Each list
or map it passes replaces the whole existing one, so the agent reads the
file first. It never touches eyeball's database: tasks are stored against
the description.

### Plain roles

```json
{ "roles": ["guest", "customer", "admin"] }
```

### Tiers and duties

When a workplace names its own roles and only the permissions matter,
declare ordered tiers plus duties instead. Each duty maps to the lowest
tier where it exists. For a gym-management app:

```json
{
  "tiers": ["free", "extra", "pro", "max"],
  "duties": {
    "classes": "free",
    "bookings": "free",
    "coaching": "pro",
    "analytics": "max"
  }
}
```

A repo declares roles or duties, never both.

## Filing tasks against them

### One task per tier

In the gym, everyone may book a class and check members in. Once a class
is booked, only someone with the `classes` duty may edit it. The agent
files that as one task per tier it applies to: one with no duties, and one
with `duties=["classes"]`. A coaching check exists only from `pro` upward.

### Duties, not personas

Tasks name duties, never an invented persona.

## The grouped queue

### Groups

The queue, on the dashboard and in the [mobile app](mobile-app.md), is
grouped by tier and then by who, with labels like
`Max · employee with bookings + coaching duties`. Checks that don't depend
on the plan go in an `Any tier` group. You sign in once per group and work
through it. Groups with no checks are hidden, and a repo that declares
nothing shows one flat list.

### Route chips

A row of route chips, one per page, filters every group at once. Several
can be on at the same time. Tapping an active chip turns it off, and with
none on there is no filter.

### Test account logins

Logins for the test accounts are passed to you in the
[room chat](sharing.md#the-room), never stored in a task.

## Changing the declaration

### Removing a value

Removing a tier, role or duty is refused while open tasks use it. Verified
tasks keep their value under an "(undeclared)" label. The
[tester token](sharing.md#the-tester-token) can see the queue but can't
change the declaration.

### Tasks from the old paid flag

Tasks filed with the old paid flag appear as tier `paid` until the agent
files them again under your own tiers.
