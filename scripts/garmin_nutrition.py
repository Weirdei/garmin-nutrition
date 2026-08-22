# /// script
# requires-python = ">=3.10"
# dependencies = ["garminconnect>=0.2.38"]
# ///
"""Read and write Garmin Connect Nutrition (food log) entries.

Food logging is a Garmin Connect+ feature. The write path uses Garmin's private
Quick Add endpoint: entries can be created but NOT updated or deleted through
the API, so writes are dry-run by default and guarded against duplicates.
"""

import argparse
import json
import sys
from datetime import date, datetime, time, timezone
from pathlib import Path

from garminconnect import Garmin

TOKEN_DIR = Path.home() / ".garminconnect"
QUICK_ADD_PATH = "/nutrition-service/food/logs/quickAdd"

# Garmin rejects a quickAdd whose mealTime falls outside the target slot's
# window (HTTP 400), so out-of-window times are snapped to these defaults.
MEAL_DEFAULT_TIME = {
    "BREAKFAST": "08:00:00",
    "LUNCH": "12:00:00",
    "DINNER": "19:00:00",
    "SNACKS": "21:00:00",
}

MEAL_ALIASES = {
    "breakfast": "BREAKFAST",
    "lunch": "LUNCH",
    "dinner": "DINNER",
    "snack": "SNACKS",
    "snacks": "SNACKS",
}


def connect() -> Garmin:
    if not TOKEN_DIR.exists() or not any(TOKEN_DIR.iterdir()):
        print(
            f"Error: No cached Garmin tokens in {TOKEN_DIR}.\n"
            "Run the setup of a Garmin auth skill first, e.g.:\n\n"
            "  uv run scripts/sync_garmin.py --setup --email you@example.com\n"
            "  (from the garmin-pulse skill)\n",
            file=sys.stderr,
        )
        sys.exit(1)
    client = Garmin()
    try:
        client.login(str(TOKEN_DIR))
    except Exception as e:
        print(f"Error: Garmin authentication failed — {e}", file=sys.stderr)
        sys.exit(1)
    return client


def fetch_log(client: Garmin, day: str) -> dict:
    try:
        return client.get_nutrition_daily_food_log(day) or {}
    except Exception as e:
        print(f"Error: could not read nutrition log for {day} — {e}", file=sys.stderr)
        sys.exit(1)


def meal_slots(log: dict) -> list[dict]:
    """Return the day's meal slots: id, name and (optional) time window."""
    slots = []
    for detail in log.get("mealDetails") or []:
        meal = detail.get("meal") or {}
        if meal.get("mealId") is None:
            continue
        slots.append(
            {
                "meal_id": int(meal["mealId"]),
                "name": meal.get("mealName"),
                "start_time": meal.get("startTime"),
                "end_time": meal.get("endTime"),
            }
        )
    return slots


def logged_foods(log: dict) -> list[dict]:
    """Flatten the day's logged foods across meal slots."""
    entries = []
    for detail in log.get("mealDetails") or []:
        slot_name = ((detail.get("meal") or {}).get("mealName")) or "?"
        for food in detail.get("loggedFoods") or []:
            meta = food.get("foodMetaData") or {}
            nutrition = food.get("nutritionContent") or {}
            entries.append(
                {
                    "meal": slot_name,
                    "name": meta.get("foodName"),
                    "calories": nutrition.get("calories"),
                    "protein": nutrition.get("protein"),
                    "fat": nutrition.get("fat"),
                    "carbs": nutrition.get("carbs"),
                    "log_id": food.get("logId"),
                    "meal_time": food.get("mealTime"),
                }
            )
    return entries


def pick_slot(slots: list[dict], label: str | None) -> dict:
    """Pick a meal slot by explicit label.

    Slot is chosen by label rather than wall-clock time: the time an entry is
    logged is often not the time the food was eaten (backfills land in the
    wrong slot otherwise).
    """
    if label:
        wanted = MEAL_ALIASES.get(label.lower())
        if wanted is None:
            print(
                f"Error: unknown meal '{label}'. Use one of: breakfast, lunch, dinner, snack.",
                file=sys.stderr,
            )
            sys.exit(1)
        for slot in slots:
            if slot["name"] == wanted:
                return slot
        print(f"Error: Garmin has no '{wanted}' slot on this date.", file=sys.stderr)
        sys.exit(1)

    for slot in slots:
        if slot["name"] == "SNACKS":
            return slot
    if slots:
        return slots[-1]
    print(
        "Error: no meal slots returned. Nutrition is a Garmin Connect+ feature —\n"
        "check that the subscription is active and food logging is enabled.",
        file=sys.stderr,
    )
    sys.exit(1)


def slot_timestamp(day: str, slot: dict) -> tuple[str, str]:
    """Return (mealTime, ISO-Z logTimestamp) valid for this slot."""
    default = MEAL_DEFAULT_TIME.get(slot["name"] or "", "21:00:00")
    start, end = slot.get("start_time"), slot.get("end_time")
    chosen = default
    if start and end:
        try:
            if not (time.fromisoformat(start) <= time.fromisoformat(default) <= time.fromisoformat(end)):
                chosen = start
        except ValueError:
            chosen = start
    local = datetime.fromisoformat(f"{day}T{chosen}")
    utc = local.astimezone(timezone.utc) if local.tzinfo else local
    return chosen, utc.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def build_payload(day: str, slot: dict, name: str, macros: dict) -> dict:
    meal_time, log_timestamp = slot_timestamp(day, slot)
    return {
        "mealDate": day,
        "quickAddItems": [
            {
                "name": name,
                "logId": None,
                "logTimestamp": log_timestamp,
                "logSource": "GCW",
                "logCategory": "QUICK_ADD",
                "mealTime": meal_time,
                "mealId": slot["meal_id"],
                "action": "ADD",
                "calories": str(macros["kcal"]),
                "carbs": str(macros["carbs"]),
                "protein": str(macros["protein"]),
                "fat": str(macros["fat"]),
            }
        ],
    }


def cmd_status(client: Garmin, args) -> None:
    log = fetch_log(client, args.date)
    try:
        settings = client.get_nutrition_daily_settings(args.date) or {}
    except Exception:
        settings = {}
    goals = log.get("dailyNutritionGoals") or {}
    print(
        json.dumps(
            {
                "date": args.date,
                "nutrition_status": settings.get("nutritionStatus"),
                "calorie_goal": goals.get("adjustedCalories") or goals.get("calories"),
                "macro_goals": {
                    k: goals.get(k) for k in ("protein", "fat", "carbs") if goals.get(k) is not None
                },
                "meal_slots": meal_slots(log),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def cmd_show(client: Garmin, args) -> None:
    log = fetch_log(client, args.date)
    content = log.get("dailyNutritionContent") or {}
    goals = log.get("dailyNutritionGoals") or {}
    print(
        json.dumps(
            {
                "date": args.date,
                "totals": {
                    "calories": content.get("calories"),
                    "protein": content.get("protein"),
                    "fat": content.get("fat"),
                    "carbs": content.get("carbs"),
                    "percent_of_goal": content.get("caloriesPercentage"),
                },
                "goal_calories": goals.get("adjustedCalories") or goals.get("calories"),
                "entries": logged_foods(log),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def cmd_add(client: Garmin, args) -> None:
    log = fetch_log(client, args.date)
    slots = meal_slots(log)
    slot = pick_slot(slots, args.meal)

    macros = {
        "kcal": max(0, round(args.kcal)),
        "protein": max(0, round(args.protein)),
        "fat": max(0, round(args.fat)),
        "carbs": max(0, round(args.carbs)),
    }
    payload = build_payload(args.date, slot, args.name, macros)

    duplicates = [e for e in logged_foods(log) if (e.get("name") or "").strip() == args.name.strip()]
    if duplicates and not args.force:
        print(
            json.dumps(
                {
                    "action": "refused_duplicate",
                    "reason": (
                        "An entry with this name is already logged on this date. "
                        "Garmin's API cannot delete or update entries, so a duplicate "
                        "would be permanent. Re-run with --force to add it anyway."
                    ),
                    "existing": duplicates,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        sys.exit(2)

    if not args.yes:
        print(
            json.dumps(
                {
                    "action": "dry_run",
                    "note": "Nothing was written. Re-run with --yes to send this to Garmin.",
                    "target_meal": slot,
                    "payload": payload,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    # The underlying garth session moved between garminconnect releases.
    session = getattr(client, "garth", None) or getattr(client, "client", None)
    if session is None:
        print("Error: cannot reach the underlying Garmin HTTP session.", file=sys.stderr)
        sys.exit(1)

    try:
        response = session.put("connectapi", QUICK_ADD_PATH, json=payload)
        http_status = getattr(response, "status_code", None)
    except Exception as e:
        print(f"Error: Quick Add request failed — {e}", file=sys.stderr)
        sys.exit(1)

    written = [e for e in logged_foods(fetch_log(client, args.date)) if (e.get("name") or "").strip() == args.name.strip()]
    result = {
        "action": "added",
        "http_status": http_status,
        "target_meal": slot["name"],
        "entry": written[-1] if written else None,
    }
    if not written:
        result["action"] = "unknown_after_write"
        result["note"] = "Request returned but the entry was not found on re-read. Check the Garmin app before retrying — a retry may duplicate."
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_delete(client: Garmin, args) -> None:
    entries = logged_foods(fetch_log(client, args.date))

    if args.log_id:
        matches = [e for e in entries if e.get("log_id") == args.log_id]
    else:
        matches = [e for e in entries if (e.get("name") or "").strip() == args.name.strip()]

    if not matches:
        target = args.log_id or f"named '{args.name}'"
        print(f"Error: no entry {target} logged on {args.date}.", file=sys.stderr)
        sys.exit(1)
    if len(matches) > 1 and not args.all:
        print(
            json.dumps(
                {
                    "action": "refused_ambiguous",
                    "reason": "Several entries match. Pass --log-id to pick one, or --all to delete every match.",
                    "matches": matches,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        sys.exit(2)

    if not args.yes:
        print(
            json.dumps(
                {
                    "action": "dry_run",
                    "note": "Nothing was deleted. Re-run with --yes to remove these from Garmin.",
                    "would_delete": matches,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return

    session = getattr(client, "garth", None) or getattr(client, "client", None)
    if session is None:
        print("Error: cannot reach the underlying Garmin HTTP session.", file=sys.stderr)
        sys.exit(1)

    log_ids = [e["log_id"] for e in matches]
    try:
        response = session.request(
            "DELETE",
            "connectapi",
            f"/nutrition-service/food/logs/{args.date}",
            api=True,
            json={"logIds": log_ids},
        )
        http_status = getattr(response, "status_code", None)
    except Exception as e:
        print(f"Error: delete request failed — {e}", file=sys.stderr)
        sys.exit(1)

    remaining = [e for e in logged_foods(fetch_log(client, args.date)) if e.get("log_id") in log_ids]
    print(
        json.dumps(
            {
                "action": "deleted" if not remaining else "delete_failed",
                "http_status": http_status,
                "deleted": [e["name"] for e in matches],
                "still_present": remaining,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Read and write Garmin Connect Nutrition entries.")
    sub = parser.add_subparsers(dest="command", required=True)
    today = date.today().isoformat()

    p_status = sub.add_parser("status", help="Nutrition subscription status, goals and meal slots")
    p_status.add_argument("--date", default=today)
    p_status.set_defaults(func=cmd_status)

    p_show = sub.add_parser("show", help="Show the day's logged food and totals")
    p_show.add_argument("--date", default=today)
    p_show.set_defaults(func=cmd_show)

    p_add = sub.add_parser("add", help="Add a Quick Add entry (dry-run unless --yes)")
    p_add.add_argument("--name", required=True, help="Entry name as it appears in Garmin")
    p_add.add_argument("--kcal", type=float, required=True)
    p_add.add_argument("--protein", type=float, default=0)
    p_add.add_argument("--fat", type=float, default=0)
    p_add.add_argument("--carbs", type=float, default=0)
    p_add.add_argument("--meal", help="breakfast | lunch | dinner | snack (default: snack)")
    p_add.add_argument("--date", default=today)
    p_add.add_argument("--yes", action="store_true", help="Actually write to Garmin")
    p_add.add_argument("--force", action="store_true", help="Write even if a same-named entry exists")
    p_add.set_defaults(func=cmd_add)

    p_del = sub.add_parser("delete", help="Delete a logged entry (dry-run unless --yes)")
    group = p_del.add_mutually_exclusive_group(required=True)
    group.add_argument("--name", help="Delete the entry with this exact name")
    group.add_argument("--log-id", help="Delete the entry with this logId")
    p_del.add_argument("--date", default=today)
    p_del.add_argument("--all", action="store_true", help="Delete every entry matching the name")
    p_del.add_argument("--yes", action="store_true", help="Actually delete from Garmin")
    p_del.set_defaults(func=cmd_delete)

    args = parser.parse_args()
    args.func(connect(), args)


if __name__ == "__main__":
    main()
