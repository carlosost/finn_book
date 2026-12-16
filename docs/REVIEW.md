# Review of the original project, and how each finding was closed

The original apps are preserved at the git tag `baseline` (without the commercial fonts, environments and logs).
Their folders (`finances/`, `stocks/`) were removed after the cutover. To look at them again without touching the
working tree: `git worktree add ../finn_book-baseline baseline`.

Evidence: **R** reproduced on a scratch copy, **V** verified against data or tools, **C** found by reading.

## Verdict on the original

| Area | State | Main reason |
| --- | --- | --- |
| Documentation | Partial | Good run instructions for finances; nothing for stocks, data, backup or architecture |
| Architecture | Broken | The browser owned the data; import-time I/O; logic in callbacks; relative paths |
| Data integrity | Critical | More than five independent silent-loss paths |
| Correctness | Critical | Wrong balance, filters, returns and index weights |
| Security | High | Unauthenticated ledger overwrite; debugger on 0.0.0.0; known CVEs |
| Libraries | Fair / poor | finances modern but with CVEs; stocks on 2024 pins and a scraper its source prohibits |
| Testing | Poor | 9 passing tests that caught none of this; stocks had none |
| Features | Incomplete | No edit or delete, no income statement, mock controls |

Kept: uv and its lockfile, the Makefile approach, the multi-stage non-root image, the layout and the pt-BR copy.

## Critical

| ID | Finding | Ev. | Fix | Proof |
| --- | --- | --- | --- | --- |
| C1 | Duplicate CSV index hid 3 expenses; balance 22,570 instead of 19,470 | R | SQLite primary keys | `test_c1_all_rows_and_true_balance` |
| C2 | The first save deleted those rows for good | R | Row-level writes | `test_c2_the_three_hidden_rows_survive_a_save` |
| C3 | Save, reload, save erased the first save | R | Layout built per request | `test_c3_save_reopen_save_keeps_both`, `test_c3_reload_shows_what_was_saved_not_boot_state`, `test_entry_crud_survives_reload` |
| C4 | A second tab erased the first | R | `(epoch, id, version)` on every write | `test_c4_two_tabs_cannot_overwrite_each_other`, `test_c4_concurrent_writes_all_survive`, `test_c4_two_tabs` |
| C5 | A page load rewrote categories | R | Rendering never writes | `test_c5_rendering_every_page_writes_nothing`, `test_c5_category_survives_reads_and_reopen` |
| C6 | One missing CSV blanked its sibling | R | One database, created by migration | `test_c6_fresh_start_has_defaults`, `test_reopen_keeps_everything` |
| C7 | One POST replaced the whole ledger | R | No client-held records; Host, Origin and JSON checks | `test_c7_browser_never_holds_records`, `test_c7_forged_posts_are_refused`, `test_c7_non_json_posts_are_refused` |
| C8 | An unreadable book counted as empty and was overwritten | C | Refuse and leave untouched | `test_c8_unreadable_database_is_never_treated_as_empty` |
| C9 | Debug server on 0.0.0.0 | C | Loopback, no debug | `test_c9_loopback_and_no_debug` |

## High

| ID | Finding | Ev. | Fix | Proof |
| --- | --- | --- | --- | --- |
| H1 | `1.500` saved as 1.50; comma crashed; nan, inf and negatives accepted | R | Strict pt-BR parser | `test_h1_parses_brazilian_amounts`, `test_h1_rejects_invalid_or_ambiguous_amounts`, `test_h1_invalid_amount_is_an_error_in_the_form` |
| H2 | Date filter compared text and excluded the start | R | DATE columns, inclusive period | `test_h2_period_is_inclusive`, `test_h2_date_filter_is_inclusive_and_chronological` |
| H3 | Pending counted as paid | R | Realized, pending and projected | `test_h3_balance_counts_only_paid` |
| H4 | Cumulative chart ignored the filter and merged years | R | Computed from the filtered rows | `test_h4_accumulated_respects_filter`, `test_report_totals_and_filters` |
| H5 | Recorrente always saved 0 | R | A working "Fixo" label and filter | `test_h5_fixed_is_saved_and_filterable` |
| H6 | Remove re-added the last category | R | One callback per action | `test_h6_removing_does_not_re_add` |
| H7 | No income category bricked startup | R | Empty states | `test_h7_no_income_category_still_works`, `test_every_view_renders_empty_and_full` |
| H8 | "Saved" on failure; null category; description "0" | R/C | Service result drives the message | `test_h8_category_is_required_and_description_stays_empty`, `test_h8_form_defaults_a_category`, `test_h1_bad_amount_keeps_the_form_open` |
| H9 | Filters reset on save; categories leaked across kinds | C | Filter by id; refresh options only | `test_h9_same_name_in_both_kinds_does_not_leak`, `test_h9_refresh_changes_options_only`, `test_h2_h9_filters_are_inclusive_and_survive_a_save` |
| H10 | Adding a trade crashed | R | Real dates | `test_h10_adding_a_trade_to_the_existing_book` |
| H11 | No network meant no startup | R | Network only on click; atomic per ticker | `test_h11_start_and_render_never_touch_the_network`, `test_h11_failed_refresh_changes_nothing` |
| H12 | Stale history crashed every period | R | Periods end at the newest data | `test_h12_stale_history_works_for_every_period`, `test_h12_stale_prices_still_value` |
| H13 | Duplicate days with mixed split bases | V | Nominal prices and explicit events | `test_h13_seed_has_one_price_basis`, `test_h13_refresh_stores_prices_as_traded`, `test_h13_split_creates_no_jump` |
| H14 | IBOV weighted by share count; corrupted column | V | Repaired published weights | `test_h14_index_uses_published_weights` |
| H15 | Broken return; division by zero | R/C | Average cost and time-weighted return | `test_h15_sold_out`, `test_h15_sold_out_has_no_division_by_zero`, `test_h15_sellout_and_reentry` |
| H16 | Substring tickers; shared default; empty book crashed | R | Exact validated tickers | `test_h16_exact_tickers`, `test_h16_empty_portfolio` |
| H17 | Sectors by share count and split by spelling | V/C | Market value; normalized names | `test_h17_sectors_by_market_value_and_not_split_by_spelling` |
| H18 | Four cards only; palette overflow; silent failures | C | Full table; capped series; errors in the dialog | `test_h18_all_positions_are_listed_and_palette_never_overflows`, `test_h18_invalid_trade_keeps_the_dialog_open` |

## Operations, libraries, licensing

| ID | Finding | Ev. | How it was closed | Proof |
| --- | --- | --- | --- | --- |
| O1 | The copied environment ran another project's Python | V | New root `.venv` from the lock | Cold install from a clean copy |
| O2 | `make stop` killed whatever held the port | C | Kills only a verified own pid | Exercised with a bystander on the port and a stale pid file |
| O3 | `docker rm -f mybudget` could destroy a foreign container | C | Compose project `finn-book` | No `docker rm` left |
| O4 | CSVs baked into the image; no volume | C | Allow-list context; named volume | Exercised: data survived recreate and down/up |
| O5 | Data location followed the working directory | R | Anchored path | `test_o5_data_location_ignores_working_directory` |
| O6 | Known CVEs | V | Upgraded, with security floors | `make audit` |
| O7 | Deprecated DataTable; old majors | V | Dash AG Grid; current versions | `uv.lock`; warnings fail the tests |
| O8 | CDN assets | V | Vendored assets and strict CSP | `test_offline_page_has_no_external_references`, `test_empty_start_every_page_offline` |
| O9 | TradingView scraper against its terms | V | Removed; optional yfinance, off by default | Absent from `uv.lock` |
| O10 | Commercial fonts, branding, no git | C | System fonts; credit in README; git | `baseline` tag |
| O11 | Dead code, mock profiles, bare excepts | C | Not carried over | Ruff rules E, F, BLE |

## Intentional behavior changes

- The 26 CDN themes became an offline light and dark switch.
- The profile mock-up is gone, and "Recorrente" is now "Fixo", a label without repetition.
- Amounts such as `1000.50` and `12.345,678` are rejected instead of guessed.
- The balance shown first is cash: opening balance, settled entries and trades paid from cash (32,203 on the demo
  data; 41,470 counting entries alone, 19,470 with pending entries).
- Category pies became ranked bars, and the sector radar became grouped bars, so values can be compared.
- The app starts empty. The old CSVs are available only as demo data.

## Changes to the approved design found during execution

- **Return formula.** The planned `(V + sells) / (Vprev + buys) - 1` reported a 10% gain as 0.09% on a day with a
  large purchase. Purchase days are now two periods. The return on the demo seed of that time was 53.13%, cross-checked independently.
- **Quote source limit.** A live test showed that Yahoo also back-adjusts for events it does not report (rights
  issues), so some old "as traded" prices cannot be reconstructed. Documented in the README and in the app.

## Independent review of the rebuilt app

A separate reviewer audited the rebuild and reported 18 defects (R1 to R18), all fixed with tests written first
(`tests/integration/test_review.py`, named `test_rNN_*`):

| ID | Severity | Defect in the rebuild | Fix |
| --- | --- | --- | --- |
| R1 | Critical | The poll renewed a form's epoch, undoing stale-tab protection after a restore | Epoch only from when the form opened |
| R2 | High | Restore accepted content that broke the app | Every value and every position validated |
| R3 | High | Extreme split ratios dropped or altered | Exact ratios, or an error |
| R4 | High | Conflicting manual and imported events corrupted values | Disagreement stops the refresh |
| R5 | High | Reinvested sales and uncashed fractions distorted the return | Netted; fractions at market |
| R6 | High | Empty or damaged files opened; no recovery path | Refused on open; restore sets the file aside |
| R7 | High | Price and event deletes ignored concurrent changes | Compare what the user saw |
| R8 | High | A busy file could hang restore forever | Deadline |
| R9 | Medium | Double restore reported the wrong safety copy | Epoch check |
| R10 | Medium | IBOV compared over a different window | Coverage required |
| R11 | Medium | Old manual prices were unreachable | Filter by asset |
| R12 | Medium | Large backups could not be restored | 50 MB in the UI, no limit in the CLI |
| R13 | Medium | Demo mixed with leftover events | Counts as non-empty |
| R14 | Low | Overflow and slowdown at extremes | Safe sums, formatting and cost resolution |
| R15 | Low | An intraday price was stored as a close | Only after the session |
| R16 | Low | Port and host variables, zero cash | Honored |
| R17 | Medium | Category could disagree with the chosen kind | Validated |
| R18 | Low | A saved asset selection was erased | Options at mount |

## Pre-1.0 audit, part A: safe for real money

A later audit of the published app found that it was not yet safe for real records. Eight items were fixed
(`tests/integration/test_real_money.py`, A1 to A8): trades move cash, opening balance, future entries are pending,
a same-day return bug introduced by R5, editable events, data outside the repository, no silent empty book,
automatic backups.

An independent review of that change then found 15 defects, 4 of them critical
(`tests/integration/test_money_review.py`, M01 to M15), and a second pass over those fixes found 9 more, 2 critical
(`tests/integration/test_money_review2.py`, N1 to N9). The worst could replace a healthy but busy database, restore
stale data, or import an incomplete book. All were fixed before merging. A third pass found no critical or high
issue and four smaller ones, also fixed (`test_p1_*` to `test_p3_*`, and one hint).

One design change came from it: data in the old `data/` folder is never copied automatically. The app stops and
prints the command that brings it over.

## Pre-1.0 audit, part B: a good public 1.0

| Item | Fix | Proof |
| --- | --- | --- |
| B9 accessibility | Labels, ARIA, focus and contrast fixed | `test_b9_accessibility` |
| B10 Enter | Submits every form (not restore) | `test_b10_enter_submits` |
| B11 `PETR4F` | Stored as `PETR4` | `test_b11_*` |
| B12 prices | Filter refreshes; one asset shows all prices (closes R11) | `test_b12_*` |
| B13 order | Empty months shown; accent-aware sort | `test_b13_*` |
| B14 Docker | Debian 13, patched; optional quotes; built and scanned in CI | `make image-scan` |
| B15 new CVEs | Weekly CI; grouped fix PRs | `test_b15_*` |
| B16 public docs | Clone step, contributing, security, changelog | `test_b16_*` |
| B17 TradingView prices | Synthetic demo prices; earlier history is unchanged | `test_b17_*` |

The image still carries Debian CVEs that have no fix available. The scan fails only on those that can be fixed.

## 1.0.1: the backup that did not hold the work

An acceptance test of the released 1.0.0 lost a month: the daily backup was taken at start-up, so the printed
recovery command restored an empty book and reported success. The existing tests asserted that a backup file
existed, never what was in it.

| Fix | Proof |
| --- | --- |
| V1 back up after changes and on every kind of stop | `test_v1_*` |
| V2 failures and delays shown in the app | `test_v2_*` |
| V3 recovery says what each backup holds | `test_v3_*` |
| V4 the acceptance test runs in CI | `tests/e2e/test_acceptance.py` |

An independent review of that fix reproduced 9 defects before release (1 critical, 4 high), covered by `test_w*` in
`tests/integration/test_backup_review.py`: a stop signal that could leave the server unstoppable, ordering by clock,
rotation evicting good history, a silent failed last backup, warnings leading to dead ends. The fix was redesigned:
signals only set a flag, each backup carries a sequence number, and one definition of "restorable" is shared by
restore, the read-back of every backup and the suggestions.

A second pass found no critical and 2 high defects in the redesign (an unverified copy preferred by dedupe, commits
missed in WAL mode), plus mediums; covered by `test_x*` in `tests/integration/test_backup_review2.py`.
A third pass found one high regression from those fixes and two smaller issues (`test_y*`), also fixed.

## 1.0.2: a closed terminal that stopped nothing

Found after 1.0.1 was released. When make is the session leader, only make receives the hangup, and it waits for
its child without passing the signal on. The earlier probe waited longer than the 30 s periodic backup, so it
passed while the server was still running.

| Fix | Proof |
| --- | --- |
| V5 the server sees that its parent make was hung up (`finn_book/hangup.py`) | `test_v5_*` in `tests/e2e/test_acceptance.py` and `tests/unit/test_hangup.py` |
| An ignored SIGHUP is copied back from make, which 3.81 resets in its children | `test_v5_nohup_make_*` |
| A failed last backup exits 3 with the terminal gone | `test_v5_failed_last_backup_exits_3_*` |

Two drafts watched the terminal instead and were rejected before release: the first killed `nohup make serve`, the
second was shown by an independent review to stop trap, setsid and disown runs and to miss redirected output,
`/dev/tty` and a signal sent only to make. The guard tests run those real commands.

When no descriptor holds the terminal open, macOS sends no hangup to anyone, so there is nothing to react to.
A second review pass found that `nohup make serve` under an ordinary shell still died (in 1.0.1 too), because the
guard test had no shell in it. It now types the command into real bash and zsh sessions.

Only a direct parent named make, gmake or gnumake is recognised: a nested make, or another wrapper that keeps a
hangup to itself, is not. Another program named make that
leaves SIGHUP at its default would be taken for a hung-up make.

A third pass found no critical, high or medium issue. Its four lows are accepted limits: a terminal closed in the
first half second of `nohup make serve`, nohup around a nested make, exit 120 on a crash or start-up error with a
dead terminal, and guard tests that are weaker with GNU make 4, which does not reset an ignored SIGHUP.
