# Phase 1 review (step 1.12)

Run on 2026-12-12 against commit a7e9790, in a Linux sandbox with PostgreSQL 16 and Redis.

| Command | Result |
|---|---|
| `.venv/bin/python -m pytest -q` | 142 passed |
| `ruff check .` / `ruff format --check .` | All checks passed / 146 files formatted |
| `mypy .` (strict, django-stubs) | Success: no issues in 122 source files |
| `docker compose --env-file .env.example config -q` | Valid (exit 0) |
| `docker compose up` | NOT RUN: the sandbox cannot pull or build images. Must be checked on a real machine. |

## Definition of done

| # | Item | Status | Evidence |
|---|---|---|---|
| 1 | Fresh install with `empty` pack: setup wizard creates first admin; admin builds tree, people, settings, logo in UI; nothing factory-specific in code; export/import JSON/Excel | PASS | `core/tests/test_setup_and_config.py::test_wizard_with_empty_pack_makes_usable_install`, `::test_export_import_round_trip_into_clean_database`, `::test_config_export_and_import_via_ui`, `org/tests/test_tree_page.py::test_tree_export_import_round_trip`, `identity/tests/test_people.py::test_apply_import_matches_posts_and_encrypts_national_id` |
| 2 | "Executive" cannot read others' data even with raw SQL | PASS | `core/tests/test_rls.py::test_executive_sees_only_self_even_with_raw_sql`, `::test_app_role_is_not_owner_and_cannot_bypass` |
| 3 | Org tree page like the reference: first two levels open, open all / close all, "N posts" counters, keyboard, `aria-expanded` | PASS (counters/levels by test; keyboard and toggles by template review) | `org/tests/test_tree_page.py::test_counters_match_reference`; `templates/org/_node.html` uses native `<button>` (Enter/Space) with `aria-expanded`; open/close-all buttons in `templates/org/tree.html` |
| 4 | New role + missing upstream in one wizard; all-or-nothing; loops rejected | PASS | `org/tests/test_roles.py::test_create_role_with_two_new_upstreams`, `::test_failed_create_rolls_back_every_post`, `::test_wizard_end_to_end_with_upstream_in_place`, `org/tests/test_tree.py::test_loop_is_rejected_by_database_trigger` |
| 5 | Excel/CSV import preview applies nothing until confirmed; bulk assignment with preview and undo | PASS (bulk tested with a smaller set, not exactly 50 people) | `identity/tests/test_people.py::test_dirty_file_preview_counts_and_applies_nothing`, `::test_bulk_set_superior_preview_apply_undo`, `::test_bulk_shift_and_move_unit_with_undo` |
| 6 | Persian search: محمد / مُحمّد, ی/ي, ک/ك, half-space | PASS | `core/tests/test_text.py::test_variants_match`, `identity/tests/test_people.py::test_persian_search_variants` |
| 7 | MFA none/SMS/TOTP and change; required templates cannot choose none; login SMS with Jalali date and "it wasn't me" lock; invite links once and 24h | PASS | `identity/tests/test_login.py::test_totp_login_and_no_bypass`, `::test_mfa_cannot_be_disabled_for_required_accounts`, `::test_step_up_unlocks_second_factor_pages`, `::test_login_notice_and_deny`, `::test_invite_token_is_hashed_single_use_and_expires`, `::test_two_people_racing_for_one_link_only_one_wins` |
| 8 | pytest, ruff, mypy clean; `docker compose up` starts everything | PARTIAL | pytest/ruff/mypy clean (above). Compose file validates, but `up` was not run here. |

## Notes and intentionally postponed

- The race test checks the single conditional UPDATE sequentially (stale read, then two claims). A true two-connection test would need the
  test runner to truncate the append-only `activity_events` table, and changing that trigger was not done.
- Real Iranian SMS provider: only the `SmsProvider` interface and a mock exist.
- Request types, tasks, shift handover: phase 2. Messenger "پیام" button and "افزودن به همکاران من" on the profile: phase 3.
- CEO is limited by the permission ceiling (cannot hand out the admin/"head" template); only admin is exempt.
- MinIO image is built from source (community images were removed from Docker Hub).
