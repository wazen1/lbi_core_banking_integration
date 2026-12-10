# Phase 2.6 – Native ERPNext Asset and Depreciation Integration

Local preparation only. No T24 request is made by this feature (tests patch the HTTP layer to fail), no OFS, no ERP.OFS/ERP.MAKER, posting disabled, existing draft asset and mappings untouched, Aljedar untouched.

## 1. Native asset integration
* `Asset` form: section **T24 Integration** (status, company, T24 company, category, cost account and its mapping, T24 asset category / internal account, depreciation-expense and accumulated-depreciation mappings with verification/approval, last event, last batch, reconciliation status). Hook `doctype_js`; nothing is stored on the Asset and no asset record is duplicated.
* `Company` carries `T24 Company ID` and `T24 Connection Profile` (Phase 2.3); only companies with a T24 Company ID take part (TMB yes, Aljedar no).

## 2. Native depreciation workflow (inspected in the installed ERPNext v16.55)
Asset Depreciation Schedule (child `Depreciation Schedule` rows) -> `erpnext.assets.doctype.asset.depreciation._make_depreciation_entry` (used by the scheduled `post_depreciation_entries`, the manual "Make Depreciation Entry" and `make_depreciation_entry`) -> a **Journal Entry** with `voucher_type = "Depreciation Entry"`, `finance_book` of the schedule, `posting_date` = schedule date, two rows (credit accumulated depreciation, debit depreciation expense) with `reference_type = Asset / reference_name`, then `submit()`. On submit the Journal Entry controller writes the Journal Entry name into the schedule row (`Depreciation Schedule.journal_entry`). Amounts and accounts come from ERPNext; this app recalculates nothing.

## 3. Integration hooks
`doc_events` on **Journal Entry**: `on_submit` / `on_cancel` (run after ERPNext's own handlers, so the schedule link already exists). They act only for Depreciation Entries of T24-enabled companies, run in a savepoint and never raise (a failure rolls back only the integration records and is logged). Whitelisted actions: process a Journal Entry, re-process, mark ready, request posting.

## 4. Asset Category integration
`Asset Category` form section lists, per company, the cost / depreciation-expense / accumulated-depreciation accounts with their T24 Account Mapping (status, category, account, code). Resolution reuses `T24 Account Mapping`: category-specific mapping first, otherwise a generic one; more than one hit = ambiguous. Different categories can map the same ERPNext account differently (tested). Live: cost account has no mapping ("Missing Mapping"); depreciation T24MAP-01014 and accumulated T24MAP-01015, both Pending.

## 5. Journal Entry transformation
`source_from_journal_entry`: company, asset, finance book, schedule row/reference, posting date, amount, currency and lines are read from the Journal Entry. `_prepare_batch` builds a `T24 Posting Batch` (existing DocType; external reference `ASSET-DEP-<hash>-<JE>`, journal entry reference set) with one debit and one credit entry, each tied to its mapping. Example (tested on a real native entry): debit 64605 / 116 / 100 USD, credit USD1620500010001 / 166 / 100 USD.

## 6. Posting-batch preparation, statuses and readiness
Event status (`T24 Asset Event`): Not Integrated, Missing Mapping, Pending Mapping Approval, Validation Failed, Draft Posting Batch, Dry Run Completed, Ready for Review, Posting Disabled, Source Cancelled (extra), and the reserved **Posted / Reconciled, which cannot be saved**. Precedence: missing mapping > validation failure (currency, company, ambiguity, unbalanced, duplicate, no transaction code, no connection, mapping invalid) > pending (mapping not verified/approved, P&L classification not verified) > Dry Run Completed. *Ready for Review* is set only manually and only after a clean dry run; *Request Posting* always ends in "Posting Disabled" with an error and no T24 call.

## 7. Dry run results
* **Live, existing draft asset ACC-ASS-2026-00001** (read-only check, nothing created): integration status "Pending Mapping Approval"; cost mapping missing; depreciation/accumulated mappings Pending/Unverified.
* **Isolated native fixture (rolled back)**: native depreciation of a fixture asset (6,000 USD, 60 months) produced Journal Entry 100 USD -> event "Pending Mapping Approval" with a PREVIEW ONLY batch (balanced 100/100/0, mappings 01014/01015, codes 116/166, batch dry run "Dry Run Failed"), reasons: mappings Pending and not Verified, 64605 classification Unknown. With both mappings verified and approved (and the category evidenced as P&L) inside the rolled-back test, the event reaches "Dry Run Completed" and then "Ready for Review"; posting stays disabled. This approval was never applied to the real mappings.

## 8. Validation
Debit = credit, currency (account, mapping, company), company (T24 ID vs mapping vs connection profile), mapping presence / verification / approval / ambiguity, posting date, source Journal Entry and asset reference, finance book (part of the key), duplicate processing, transaction code, P&L target classification.

## 9. Duplicate prevention
Idempotency key `company|asset|journal entry|finance book|schedule row|posting date` (unique); re-processing updates the same event and batch. A second active event for the same asset/finance book/schedule row/date is rejected as a duplicate.

## 10. Cancellation and amendment
Cancelling the Journal Entry sets the event to *Source Cancelled* and marks its batch unusable. Re-booking (or an amended entry) is a new Journal Entry and therefore a new event; the cancelled one is not a duplicate. **No T24 reversal is created.** Future reversal requirements: a verified T24 reversal mechanism (REV-type version with its own Maker/Checker), idempotent link to the original T24 reference, same company/currency/accounts, and reconciliation of both legs, before any reversal automation.

## 11. Permissions
Server-side: process/re-process/mark ready/request posting need System Manager, T24 Integration Manager or Accounts Manager; Accounts User can only view; Sales User is denied everything (tested). Mapping approval keeps the independent verify/approve workflow; no privileged bypass.

## 12. Tests
74 pass (59 existing + 15 new). The 15 run the real native Asset submit and depreciation flow in a rolled-back transaction, with HTTP to T24 patched to fail: source identification, hook conversion, idempotency, duplicate events, approved/ready/posting-disabled path, missing/ambiguous/currency failures, unbalanced and unconfigured company, company isolation, per-category mappings, two finance books, cancellation and amendment, dashboard numbers, asset form data, permissions, no T24 client in the module. These are synthetic fixtures, not live T24 results.

## 13. Browser verification
Not performed (the ERPNext site still requires a login I cannot provide). JS passes `node --check`; APIs verified in tests and live read-only calls.

## 14. Actual database changes
Schema: new DocType `T24 Asset Event`; doc_events hook; new pages/form scripts/workspace links/Arabic strings (code). Data: none created permanently — events 0, Journal Entries 0, GL entries 0 for TMB, assets still only the original draft, mappings still Pending/Unverified, category 64605 still Unknown, Aljedar GL unchanged (180).

## 15. Remaining blockers / limitations
Mapping verification/approval and P&L classification of 64605 still pending (so no event can reach Ready for Review for real); no mapping for the asset cost account (only needed for acquisition, out of scope); dashboard "complete/pending/missing" counts use the depreciation-expense and accumulated-depreciation mappings; T24 posting application, OFS source and Maker/Checker unverified; reversal not implemented; dashboard page and form sections not verified in a browser.
