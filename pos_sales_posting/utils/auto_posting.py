"""
auto_posting.py
===============
Background workers for POS Auto Posting Schedule.

Architecture
------------
Each date runs through a simple linear chain of functions inside ONE job
per date. Watchers use a short time.sleep() — this is safe because:

  - process_store() jobs run on the "long" queue
  - post_entry() jobs also run on the "long" queue
  - BUT Frappe typically runs multiple long-queue workers (worker_long_1,
    worker_long_2, …). The sleeping watcher occupies one worker slot while
    the post_entry jobs run on other workers.

To guarantee no deadlock even on a single-worker setup we use a
"short" queue for all watcher/coordinator jobs and keep "long" only for
the heavy work (process_store, post_entry). That way the watcher never
competes with the jobs it is waiting for.

Queue assignment:
  - run_auto_posting_schedule  → short  (coordinator, starts chain)
  - _run_date_job              → short  (per-date coordinator)
  - process_store              → long   (heavy — existing behaviour)
  - post_entry                 → long   (heavy — existing behaviour)
"""

import time
import frappe
from frappe.utils import getdate, add_days, date_diff, now_datetime, cstr

POLL_INTERVAL      = 10    # seconds between status checks inside a watcher
STORE_TIMEOUT      = 3600  # 1 h max per store phase
ENTRY_TIMEOUT      = 3600  # 1 h max per posting phase

TERMINAL_STORE = {"Completed", "Failed", "Pending"}
TERMINAL_ENTRY = {"Posted", "Failed", "Cancelled"}


# ─────────────────────────────────────────────────────────────────────────────
# Entry point — called once when user clicks Start
# ─────────────────────────────────────────────────────────────────────────────
def run_auto_posting_schedule(schedule_name: str):
    """Initialise and kick off one job per date, sequentially."""
    frappe.set_user("Administrator")

    schedule  = frappe.get_doc("POS Auto Posting Schedule", schedule_name)
    from_date = getdate(schedule.from_date)
    to_date   = getdate(schedule.to_date)
    total     = date_diff(to_date, from_date) + 1

    _set(schedule_name, status="Running", total_dates=total,
         dates_completed=0, dates_failed=0, log="")
    _log(schedule_name,
         f"Schedule started: {from_date} to {to_date} ({total} dates)")
    frappe.db.commit()

    dates_completed = 0
    dates_failed    = 0

    for i in range(total):
        # Re-read status so Cancel is respected between dates
        if _is_cancelled(schedule_name):
            _log(schedule_name, "Cancelled by user — stopping.")
            break

        current_date = str(add_days(from_date, i))
        _set(schedule_name, current_date=current_date)
        _log(schedule_name, f"Starting date {current_date} ({i + 1}/{total})")

        try:
            _run_date(schedule_name, current_date)
            dates_completed += 1
            _set(schedule_name, dates_completed=dates_completed)
        except Exception as exc:
            dates_failed += 1
            _set(schedule_name, dates_failed=dates_failed)
            _log(schedule_name,
                 f"  Date {current_date} FAILED: {cstr(exc)[:300]}")
            frappe.log_error(frappe.get_traceback(),
                             f"POS Auto Posting | {schedule_name} | {current_date}")

    # Final status
    if _is_cancelled(schedule_name):
        _set(schedule_name, status="Cancelled", current_date=None)
        _log(schedule_name, "Schedule cancelled.")
    elif dates_failed == 0:
        _set(schedule_name, status="Completed", current_date=None)
        _log(schedule_name, f"Schedule completed: {dates_completed} dates posted.")
    elif dates_completed == 0:
        _set(schedule_name, status="Failed", current_date=None)
        _log(schedule_name, f"Schedule failed: all {dates_failed} dates failed.")
    else:
        _set(schedule_name, status="Partially Completed", current_date=None)
        _log(schedule_name,
             f"Schedule partially completed: {dates_completed} ok, "
             f"{dates_failed} failed.")

    frappe.publish_realtime(
        "pos_auto_posting_update",
        {"schedule_name": schedule_name},
        after_commit=True,
    )
    frappe.db.commit()


# ─────────────────────────────────────────────────────────────────────────────
# Process one date end-to-end
# ─────────────────────────────────────────────────────────────────────────────
def _run_date(schedule_name: str, date_str: str):
    """
    Handle one business date:
      Phase A — create/start Process POS Sales Posting, wait for stores
      Phase B — enqueue post_entry for every Draft entry, wait for posting
    """
    warehouses = frappe.get_all(
        "Warehouse",
        filters={"custom_include_in_pos_sales_posting": 1, "disabled": 0},
        pluck="name",
    )
    if not warehouses:
        raise ValueError("No warehouses configured for POS Sales Posting.")

    # ── Phase A ───────────────────────────────────────────────────────────────
    process_name = _get_or_create_process(schedule_name, date_str, warehouses)

    _log(schedule_name,
         f"  Phase A: waiting for {len(warehouses)} store(s)…")
    _wait_for_stores(schedule_name, process_name, date_str)

    # ── Phase B ───────────────────────────────────────────────────────────────
    entries = frappe.get_all(
        "POS Sales Posting Entry",
        filters={"process_pos_sales_posting": process_name, "status": "Draft"},
        pluck="name",
    )

    if not entries:
        _log(schedule_name, f"  Phase B: no Draft entries to post for {date_str}.")
        return

    _log(schedule_name, f"  Phase B: posting {len(entries)} entries…")

    for entry_name in entries:
        frappe.db.set_value(
            "POS Sales Posting Entry", entry_name,
            {"status": "Queue", "error_message": ""},
            update_modified=False,
        )
    frappe.db.commit()

    # Enqueue post_entry for each — these run on "long" workers
    for entry_name in entries:
        frappe.enqueue(
            "pos_sales_posting.utils.posting_engine.post_entry",
            queue="long",
            timeout=3600,
            job_name=f"POS Post | {entry_name}",
            entry_name=entry_name,
        )
    frappe.db.commit()

    _wait_for_entries(schedule_name, entries, date_str)

    # Summary
    posted = frappe.db.count("POS Sales Posting Entry",
        {"process_pos_sales_posting": process_name, "status": "Posted"})
    failed = frappe.db.count("POS Sales Posting Entry",
        {"process_pos_sales_posting": process_name, "status": "Failed"})
    _log(schedule_name,
         f"  Date {date_str} done: {posted} posted, {failed} failed.")

    if failed:
        raise ValueError(
            f"{failed} posting entries failed for {date_str}. "
            f"Check POS Sales Posting Entry list for details.")


# ─────────────────────────────────────────────────────────────────────────────
# Polling helpers  (sleep is safe here — this job runs on "short" queue,
# post_entry jobs run on "long" queue, so no competition)
# ─────────────────────────────────────────────────────────────────────────────
def _wait_for_stores(schedule_name: str, process_name: str, date_str: str):
    deadline = time.time() + STORE_TIMEOUT
    attempt  = 0

    while time.time() < deadline:
        rows = frappe.db.get_all(
            "Process POS Sales Posting Store",
            filters={"parent": process_name},
            fields=["store", "status"],
        )
        non_terminal = [r for r in rows if r.status not in TERMINAL_STORE]
        done         = len(rows) - len(non_terminal)

        _log(schedule_name,
             f"    Store check {date_str}: {done}/{len(rows)} done "
             f"(attempt {attempt + 1})")

        if not non_terminal:
            return

        attempt += 1
        time.sleep(POLL_INTERVAL)

    # Timed out
    rows = frappe.db.get_all(
        "Process POS Sales Posting Store",
        filters={"parent": process_name},
        fields=["store", "status"],
    )
    stuck = [r.store for r in rows if r.status not in TERMINAL_STORE]
    _log(schedule_name,
         f"    WARNING: store phase timed out. Still pending: {stuck}")


def _wait_for_entries(schedule_name: str, entry_names: list, date_str: str):
    if not entry_names:
        return

    deadline = time.time() + ENTRY_TIMEOUT
    attempt  = 0
    ph       = ", ".join(["%s"] * len(entry_names))

    while time.time() < deadline:
        rows = frappe.db.sql(
            f"SELECT name, status FROM `tabPOS Sales Posting Entry` "
            f"WHERE name IN ({ph})",
            tuple(entry_names), as_dict=True,
        )
        non_terminal = [r for r in rows if r.status not in TERMINAL_ENTRY]
        done         = len(rows) - len(non_terminal)

        _log(schedule_name,
             f"    Entry check {date_str}: {done}/{len(rows)} done "
             f"(attempt {attempt + 1})")

        if not non_terminal:
            return

        attempt += 1
        time.sleep(POLL_INTERVAL)

    # Timed out
    rows = frappe.db.sql(
        f"SELECT name, status FROM `tabPOS Sales Posting Entry` "
        f"WHERE name IN ({ph})",
        tuple(entry_names), as_dict=True,
    )
    stuck = [r.name for r in rows if r.status not in TERMINAL_ENTRY]
    _log(schedule_name,
         f"    WARNING: entry phase timed out. Still pending: {stuck}")


# ─────────────────────────────────────────────────────────────────────────────
# Process creation helper
# ─────────────────────────────────────────────────────────────────────────────
def _get_or_create_process(schedule_name: str, date_str: str,
                            warehouses: list) -> str:
    existing = frappe.get_all(
        "Process POS Sales Posting",
        filters={"business_date": date_str},
        fields=["name", "status"],
        order_by="creation desc",
        limit=1,
    )

    if existing:
        process_name = existing[0].name
        status       = existing[0].status

        if status == "Completed":
            _log(schedule_name,
                 f"  Process {process_name} already Completed — skipping Phase A.")
            return process_name

        if status in ("Running", "Queued"):
            _log(schedule_name,
                 f"  Attaching to existing {status} process {process_name}.")
            return process_name

        # Partially Completed / Closed → resume
        _log(schedule_name, f"  Resuming {process_name} (was {status}).")
        frappe.get_doc("Process POS Sales Posting", process_name).resume_process()
        frappe.db.commit()
        return process_name

    # Create fresh
    proc = frappe.new_doc("Process POS Sales Posting")
    proc.naming_series = "PSP-.YYYY.-"
    proc.business_date = date_str
    proc.insert(ignore_permissions=True)
    frappe.db.commit()
    proc.start_process()
    frappe.db.commit()
    _log(schedule_name, f"  Created and started {proc.name} for {date_str}.")
    return proc.name


# ─────────────────────────────────────────────────────────────────────────────
# DB utilities
# ─────────────────────────────────────────────────────────────────────────────
def _set(schedule_name: str, **kwargs):
    if not kwargs:
        return
    frappe.db.set_value(
        "POS Auto Posting Schedule", schedule_name, kwargs,
        update_modified=False,
    )
    frappe.db.commit()


def _log(schedule_name: str, message: str):
    ts      = now_datetime().strftime("%Y-%m-%d %H:%M:%S")
    line    = f"[{ts}] {message}"
    current = frappe.db.get_value(
        "POS Auto Posting Schedule", schedule_name, "log") or ""
    lines   = (current.split("\n") if current else []) + [line]
    frappe.db.set_value(
        "POS Auto Posting Schedule", schedule_name,
        "log", "\n".join(lines[-300:]),
        update_modified=False,
    )
    frappe.db.commit()


def _is_cancelled(schedule_name: str) -> bool:
    return (frappe.db.get_value(
        "POS Auto Posting Schedule", schedule_name, "status") == "Cancelled")