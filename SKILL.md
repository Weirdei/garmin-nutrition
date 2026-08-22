---
name: garmin-nutrition
version: 1.0.0
description: Read and write the Garmin Connect food log — daily totals, macros, meal slots, add and delete Quick Add entries. Requires a Garmin Connect+ subscription.
homepage: https://github.com/weirdei/garmin-nutrition
metadata: {"openclaw":{"emoji":"🍽️","requires":{"bins":["uv"]},"install":[{"id":"uv","kind":"brew","formula":"uv","bins":["uv"],"label":"Install uv via Homebrew"}]}}
---

# Garmin Nutrition

Read the user's Garmin Connect food log, add entries to it, and delete them.

Food logging is a **Garmin Connect+** (paid) feature. Without the subscription `status` returns no meal slots and nothing can be logged.

## Setup

This skill reuses the Garmin OAuth tokens in `~/.garminconnect/`. If they are missing, run the setup of [garmin-pulse](https://github.com/weirdei/garmin-pulse) (or any skill using `python-garminconnect`) once:

```bash
uv run scripts/sync_garmin.py --setup --email you@example.com
```

## Reading

Subscription status, calorie/macro goals and the day's meal slots:

```bash
uv run {baseDir}/scripts/garmin_nutrition.py status [--date YYYY-MM-DD]
```

What is logged: totals, percent of goal, and every entry with macros and `log_id`:

```bash
uv run {baseDir}/scripts/garmin_nutrition.py show [--date YYYY-MM-DD]
```

Both print JSON and are read-only — run them without asking.

## Adding food

```bash
uv run {baseDir}/scripts/garmin_nutrition.py add \
  --name "Chicken and rice" --kcal 620 --protein 48 --fat 14 --carbs 70 \
  --meal lunch [--date YYYY-MM-DD] [--yes]
```

**Dry-run by default**: without `--yes` the command prints the payload and writes nothing. Confirm the numbers with the user, then re-run with `--yes`.

When the user describes food without weights, estimate, state the assumptions in your reply, and prefer values the user has confirmed before over generic database numbers.

- `--meal` picks the slot by name (breakfast/lunch/dinner/snack), not by the current time, so backfilled entries land where they belong. Defaults to snack.
- Timestamps are normalised into the target slot's window; Garmin rejects out-of-window times with HTTP 400.
- If an entry with the same name exists on that date, `add` refuses with `refused_duplicate` (exit 2). Use `--force` only if the user wants a genuine second entry.
- If a write reports `unknown_after_write`, do **not** retry — check `show` first, since a retry can duplicate.

## Deleting food

```bash
uv run {baseDir}/scripts/garmin_nutrition.py delete --name "Chicken and rice" [--yes]
uv run {baseDir}/scripts/garmin_nutrition.py delete --log-id <logId> --yes
```

Also dry-run by default. If several entries share a name, the command refuses and lists them; pass `--log-id` (from `show`) to pick one, or `--all` to remove every match.

There is no update operation: to correct an entry, delete it and add the corrected one.

## Related

- [garmin-pulse](https://github.com/weirdei/garmin-pulse) — syncs the full daily health picture (sleep, HR, HRV, body battery, training status, activities, and nutrition totals) into markdown files. Use it for reading health history; use this skill to write food into Garmin.

## Notes

The nutrition endpoints are private and undocumented; Garmin can change them without notice. Reads fail with an error message, writes are dry-run by default.
