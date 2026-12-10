# Phase 2.7 – Central Accounting and Journal Entry Integration

Local preparation only. No T24 call is made by this feature (tests patch the T24 HTTP layer to fail), no OFS, no ERP.OFS/ERP.MAKER, posting disabled, Aljedar and the existing draft asset untouched, existing mappings still Pending/Unverified.

## 1. Native ERPNext accounting workflow discovery (installed v16.55)
* **Journal Entry**: `on_submit` -> `make_gl_entries` (builds the GL map from the rows; `merge_similar_account_heads` may merge rows, so GL rows can differ from JE rows but totals match), `update_asset_value` (depreciation entries link the schedule row), then doc_events. `on_cancel` -> `make_gl_entries(cancel=1)` and unlink. **Amendment**: a new Journal Entry with `amended_from` set (new name, new submit).
* **Values**: row `debit/credit` (company currency), `debit/credit_in_account_currency`, `account_currency`, `exchange_rate`, `cost_center`, accounting dimension fields, `reference_type/name`; header `voucher_type`, `posting_date`, `finance_book`, `multi_currency`, `reversal_of`, `is_system_generated`.
* **GL Entry** references its source by `voucher_type`, `voucher_no`, `voucher_detail_no` (row), plus `finance_book`, `is_cancelled`, `account_currency`, transaction-currency fields.
* **Not every transaction is a Journal Entry**: Purchase/Sales Invoice, Payment Entry, Stock Entry, Expense Claim, Asset Capitalization post GL Entries directly from their own controllers. Future path: a source adapter on the SOURCE document (never a GL Entry hook), so a source and the GL it generated stay one event.

## 2. Central architecture (`accounting_engine.py`)
source adapter (only `Journal Entry` is registered; any other doctype raises "no adapter yet") -> common source dict -> `evaluate` (mapping, currency, company, balance, classification, voucher-specific validators) + GL cross-check -> **T24 Accounting Event** (idempotent) -> existing **T24 Posting Batch** (one per event) -> dry run -> status. Mapping rules, batch and dry run are the existing DocTypes; the asset layer's duplicate logic was refactored onto the engine (no second validation engine).

## 3. Journal Entry integration
Hooks on Journal Entry submit/cancel for T24-enabled companies only (TMB yes, Aljedar never touched), wrapped in a savepoint; a failure never blocks ERPNext, is logged, and leaves a visible failed event. Drafts are not events; **Prepare T24 Preview** evaluates a draft/submitted JE and saves nothing (labelled PREVIEW ONLY). JE form section "T24 Integration" (التكامل مع النظام المصرفي) shows status, T24 company, mapping/validation status, batch, totals, difference, last attempt, reconciliation status, errors; buttons: Prepare T24 Preview, View Accounting Event, View T24 Posting Batch, View Validation Errors, Run Dry Run, Reprocess Integration (permission-controlled).

## 4. Accounting event model (`T24 Accounting Event`)
Key `company|source doctype|source name` (unique); company, T24 company, source doctype/doc/event type/status, posting date, company currency, account currencies, multi-currency flag, finance book, cost center, total debit/credit/difference, integration/mapping/validation/cancellation status, batch link, amended-from event, fingerprint (SHA-256 of the accounting rows), first-processed and last-attempt timestamps, errors, posting blockers, immutable snapshot (accounts, amounts, rates, references only). A changed source (fingerprint mismatch) is flagged Validation Failed and the snapshot is never overwritten. `Posted`/`Reconciled` cannot be saved. `T24 Asset Event` stays the asset context record and now links to the central event (`accounting_event`) and shares its status and batch.

## 5. Mapping resolution
Existing `T24 Account Mapping`: company + account + direction, context-specific (Asset Category from the referenced Asset) first, else generic; >1 hit = ambiguous; mapping validity, currency, T24 company, transaction code, verification, approval and verified P&L classification are checked per row. Nothing is approved automatically.

## 6. Multi-line transactions
Every JE row becomes exactly one batch entry with `source_row`/`source_reference` for traceability; no merging, no splitting (one batch per JE). Entries with more than two lines carry the posting blocker "atomic posting of N lines in one T24 transaction is unverified"; a balanced batch is never assumed atomic in T24.

## 7. Multi-currency
Company/account currency, both amounts, base amounts and exchange rate are preserved in the snapshot. Multi-currency JEs are not mapped or batched: status Validation Failed, mapping "Not Evaluated", blocker "multi-currency posting semantics unverified". No conversion is performed.

## 8. Asset integration deduplication
Depreciation JEs go through the same engine: one accounting event, one posting batch (reference `ASSET-DEP-...`), one asset event linked to them; the amount is counted once. Both hook orders (engine first / asset first) were tested to produce 1/1/1 records. Asset-specific checks (single asset, schedule row link, asset duplicate) are validators registered in the engine.

## 9. Posting batch generation and 10. Dry run results
Batch via the existing model (`prepare_batch`), dry run via its existing checks. Live: no Journal Entries exist for the test company, so no live event. In rolled-back fixtures: unmapped -> Missing Mapping (no batch); unapproved candidates -> Pending Mapping Approval with a PREVIEW ONLY batch (Dry Run Failed, balanced); verified+approved mappings with P&L classification -> Dry Run Completed (Dry Run Passed); currency/ambiguity/multi-currency/unbalanced/changed source -> Validation Failed; multi-line 2+2 -> Dry Run Completed with the atomicity blocker.

## 11. Missing event detection and 12. Recovery
`get_missed_events` (scans only T24-enabled companies, default last 90 days, max 200 JEs) lists submitted JEs with: no event, a failed integration (hook error), an event marked cancelled while the JE is submitted, or an incomplete batch. `recover_missed_events` (System Manager / T24 Integration Manager / Accounts Manager) reprocesses them idempotently, logs the action, and never sends anything to T24. Live now: none missed (no JEs).

## 13. Cancellation and amendment
Cancel -> event Source Cancelled, cancellation status Cancelled, readiness removed, batch invalidated (Dry Run Failed + message); the Posting Batch dry run now also fails permanently while its source JE is cancelled. Amend -> new JE, new event with `amended_from_event` pointing to the cancelled one, new batch; the cancelled event/batch remain as audit trail. **No T24 reversal is created.** Future reversal/reconciliation requirements: a verified T24 reversal mechanism with its own Maker/Checker, an idempotent link to the original T24 reference, same company/currency/accounts, reconciliation of both legs, and handling of cancellation after authorisation.

## 14. Dashboard
Page "Accounting Integration Dashboard" (لوحة متابعة التكامل المحاسبي) with eligible JEs, captured events, missing events, mapped / missing-mapping / pending entries, draft batches, failed validations, completed dry runs, ready for review, cancelled, posting disabled, totals by currency, the missed-event list with a local recovery button; filters: company, dates, JE type, finance book, cost center, integration status, mapping status, currency. All counts come from records; nothing is shown as posted/reconciled.

## 15. Asset readiness
Category/asset info now returns `depreciation_readiness`, `cost_readiness`, `full_readiness`; the Asset Integration Dashboard shows the three counts. Live: the existing draft asset is depreciation "Not ready" (Pending), cost "Missing", **full "Missing"** (not ready). Tested: approved depreciation mappings alone never make an asset fully ready.

## 16. Permissions
Server-side. View: System Manager, T24 Integration Manager, Accounts Manager, Accounts User. Manage (preview, reprocess, recovery): the first three. Sales User denied everything; Accounts User cannot recover/reprocess/preview (tested). Mapping approval workflow unchanged (independent verify/approve, no bypass).

## 17. Automated tests
91 pass (74 existing + 17 new): native JE capture, draft preview, mapping missing/pending/approved, ambiguity and currency, multi-line rows, unbalanced, multi-currency block, company isolation, fingerprint change, idempotency, depreciation dedup in both hook orders, missed-event detection and recovery, cancellation and amendment (including permanent batch invalidation), dashboard numbers, permissions, posting disabled / no T24 write capability / no adapter for other sources, asset readiness. Real native ERPNext flow on rolled-back fixtures; synthetic, not live T24.

## 18. Browser verification
Not performed (ERPNext login required; I do not enter passwords). JS passes `node --check`; backend verified by tests and live read-only calls.

## 19. Actual database changes
Schema only: new DocType `T24 Accounting Event`; new fields `source_row`/`source_reference` on `T24 Posting Entry` and `accounting_event` on `T24 Asset Event`; pages/form script/workspace links/Arabic strings. Data: nothing permanent was created: 0 accounting events, 0 asset events, 0 Journal Entries and GL entries for the test company, one asset (the original draft), 2 mappings (Pending/Unverified), 64605 still Unknown, Aljedar GL unchanged (180).

## 20. Remaining financial posting blockers
T24 posting application, write-authorised OFS source, Maker/Checker workflow and batch controls unverified; atomic multi-line posting unverified; multi-currency semantics unverified; reversal not implemented; mappings (and 64605 classification) not verified/approved; no read-only enquiry confirms final GL posting; transport is plain HTTP; dashboards/forms not browser-verified; other source documents (Purchase Invoice, Payment Entry, Stock Entry, Expense Claim, Asset Capitalization) have no adapter yet.
