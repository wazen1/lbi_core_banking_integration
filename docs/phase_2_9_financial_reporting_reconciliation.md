# Phase 2.9 – Financial Reporting and Reconciliation Center

Read-only reporting and reconciliation evidence. Nothing was posted or authorised in T24, no balances were synchronised, no adjustment entries exist, no ERPNext GL/TB/BS/P&L was rebuilt. Posting stays disabled. Tests patch the T24 HTTP layer to fail and use a fake read-only client.

## 1. Financial Integration Center
Workspace and page **Financial Integration Center** (مركز التكامل المالي), sections: Overview, Accounting Mapping, Accounting Operations, Posting Queue, Approvals, Reconciliation, Exceptions, Audit and Compliance, Synchronization, Execution Readiness. It reuses the existing pages (Chart of Accounts Mapping, Posting Queue, Accounting/Asset dashboards, Financial Verification) and adds 13 reports. The page shows the management summary (all counts you listed, amounts per currency, reconciliation results, KPI definitions with numerator/denominator, "Executed in T24 = 0", "11/11 blockers unresolved").

## 2. Reports (native Script Reports, all bounded to 1,000 rows with a truncation message, server-side permission checks, print/PDF/export via the Frappe framework)
Account Mapping; Unmapped Accounts; Accounting Events; Posting Queue; Integration Exceptions; Pending Transactions Ageing; Approval History; Financial Audit Trail; Transaction Reconciliation; Account Balance Reconciliation; Asset Depreciation Reconciliation; Synchronization Activity; Execution Readiness.

## 3. Filters and permissions
Filters: company, T24 company, connection profile, date range, currency, account, account type, asset category, finance book, cost center, source DocType, mapping/integration/approval/reconciliation status (plus maker, checker, user, event, action, exception type where relevant). Access: System Manager, T24 Integration Manager, Accounts Manager, Accounts User, T24 Posting Maker/Checker, T24 Integration Auditor; Sales User denied. Company isolation uses T24-enabled companies narrowed by the user's Company User Permissions (applies to every report, the summary and recovery scans). T24 account references are shown only to System Manager / T24 Integration Manager / Accounts Manager ("Restricted" for others). **Export** (Excel/CSV/PDF) follows the export permission of the report DocType: only System Manager, T24 Integration Manager, Accounts Manager and the Auditor; Accounts User, Maker and Checker cannot export (tested). No role was assigned to any user.

## 4. Mapping reports
Account Mapping Report lists all requested columns; the new `verified_on`/`verified_by` fields on `T24 Account Mapping` supply "last verification date" (empty for the two existing mappings, which were never verified). Unmapped Accounts Report shows one row per issue: Missing mapping, Incomplete mapping, Unverified, Unapproved, Currency mismatch, Ambiguous, Unknown T24 classification, and (optional) Not eligible. Eligibility rule (reused from Chart of Accounts Mapping): leaf, enabled, not Temporary/Round Off. Limitation: it is structural; it cannot know which accounts the bank actually books to. Live (test company): 69 eligible accounts, 67 with no mapping.

## 5. Accounting events / 6. Posting queue reports
Events report: every requested column plus workflow and reconciliation status, drill-down links to the source document and posting batch, totals per currency in the report summary (never added across currencies). Queue report: batch, source, date, company, currency, totals, maker, checker, review/approval status, pending days, validation result, blockers; local approvals read **"Approved — Posting On Hold"** and are never labelled posted.

## 7. Approval and audit reports / ageing
Approval History reconstructs submission cycles from the append-only audit records (maker, checker, submission/review/approval timestamps, decision, rejection/return reason, invalidation, previous approvals). Audit Trail report lists the immutable records read-only. Ageing: age = whole days between the Maker's submission timestamp and today; buckets <1, 1-3, 4-7, 8-15, 16-30, >30; only events currently Pending Review/Pending Approval (rejected, returned, cancelled, invalidated and approved events are excluded); filters company, currency, maker, checker.

## 8. Exception reporting
One report with the 12 exception types (missing accounting events, failed integration events, missing mappings, invalid mappings, failed validations, incomplete batches, invalidated approvals, changed fingerprints, cancelled sources, currency mismatches, unverified classifications, ambiguous mappings), reusing the existing recovery engine. A recovery link (open the event / source) appears only for administrator roles; auditors see none. Nothing is retried or sent to T24.

## 9. Transaction reconciliation
New `T24 Reconciliation Evidence` (append-only) and `reconciliation_center.py`. Uses only verified read-only paths: `%STMT.ENTRY` with `ACCOUNT.NUMBER:EQ=`, `%CATEG.ENTRY` with `PL.CATEGORY:EQ=` (`DATA.CAPTURE.JOURNAL` is not used: it needs a T24 batch reference that does not exist). Result vocabulary: Not Attempted, Awaiting T24 Execution, No Matching Entries, Potential Match, Ambiguous Match, Amount/Currency/Date Mismatch, Insufficient Evidence, Verification Failed. **Reconciled is reserved and cannot be stored.** Rules: reference + transaction code + currency + amount + sign + value date must all agree; without a T24 reference nothing can match; an approved event with no entries is "Awaiting T24 Execution"; the strongest possible result is "Potential Match" (historical data, not proof of posting). Each check stores the connection, T24 company, enquiries and criteria, timestamp, entry IDs, source reference, matching rules, per-line results, limitations and an evidence class (local / historical T24 / proposed / verified final). Running a check needs an administrator role and never changes the event or batch.

## 10. Balance reconciliation
Report uses native ERPNext balances (`get_balance_on`) for Internal Account mappings only. **No T24 balance source has been verified**, so the registry is empty and every row reads "Not Comparable — Insufficient Evidence" with the reasons; the T24 balance and difference stay empty (never zero). The comparison function (tested synthetically) only compares when source verified, account, currency, company, date and accounting meaning are known, scope is a verified 1:1 mapping, and the date is fresh; otherwise it returns Not Comparable or "Stale or Different Date". P&L categories are never compared or inferred. No adjustments, no synchronisation into the GL.

## 11. Asset depreciation reconciliation
One row per native depreciation entry (T24 Asset Event joined to its accounting event): asset, category, company, finance book, schedule, Journal Entry, date, native amount, proposed T24 expense category and accumulated-depreciation account, mapping and validation status, batch, reconciliation status. Totals use these rows only; a depreciation entry is one accounting event, so it is never counted twice (tested, including the summary's "depreciation entries" being a subset).

## 12. Synchronization report
From the existing logs: connection, source, type ("Data retrieval (read-only)"), start/completion, received/created/updated/errors, skipped = received − created − updated − failed (derived, labelled), duration, last successful sync of that source. Retrieval is never presented as posting.

## 13. Dashboard KPIs (definitions on the page)
Mapping completion = eligible accounts with an approved mapping / eligible accounts. Integration coverage = captured events / eligible submitted Journal Entries in the period (default window last 90 days). Prepared batches = active events with a local batch. Status distributions, ageing, exceptions, reconciliation results, sync activity and readiness come from the existing records; zeros are shown honestly (no JEs exist for the test company). Depreciation entries are a subset, not an addition.

## 14. Execution readiness
All 11 blockers listed with status (Unresolved), available evidence, last verification date (only where a read-only check exists: OFS source 2026-12-01, transaction codes 2026-12-01, classification/GL evidence 2026-12-01) and remaining action. Local approval changes none of them (tested). The integration is not production-ready.

## 15. Automated tests
138 pass (113 existing + 25 new): mapping and unmapped reports, completion KPI, events totals and currency separation, queue labels, ageing buckets and exclusions, approval history, audit permissions and immutability, 12 exception categories and recovery links, reconciliation matching (potential/ambiguous/amount/currency/date/insufficient/none), evidence storage and immutability, Reconciled unassignable, balance eligibility/stale/missing, balance report, depreciation report, no double counting, sync report, readiness, company isolation, export permissions, KPI accuracy, no T24 write capability. Fixtures are synthetic and rolled back; no live T24 call was made in this phase.

## 16. Browser verification
Not performed (ERPNext login required; I do not enter passwords). JS passes `node --check`; all 13 reports executed against live data through the framework's report runner.

## 17. Actual database changes
Schema: new DocType `T24 Reconciliation Evidence`; fields `verified_on`/`verified_by` on mappings; export permission narrowed on event/audit/batch/reconciliation/asset-event DocTypes; 13 reports, 1 page, 1 workspace, Arabic strings. Data before/after identical: 1,695 categories, 39 T24 accounts, 2 mappings (Pending/Unverified), 0 events/audit rows/Journal Entries/evidence, 1 batch, 1 reconciliation record, 269 sync logs, 108 Aljedar accounts and 180 Aljedar GL entries, 98 test-company accounts, 1 draft asset; 64605 Unknown. No test users remain.

## 18. Limitations
No browser verification; no verified T24 balance source; reconciliation can never reach Reconciled; DATA.CAPTURE.JOURNAL not used for evidence; eligibility rule is structural; summary window defaults to 90 days; "last verification date" is empty for existing mappings; reports are bounded at 1,000 rows.

## 19. Remaining posting blockers
Unchanged, all 11: write-authorised OFS source, dedicated integration user, secure transport, verified posting application, verified T24 Maker/Checker, verified transaction codes, verified target classifications, verified batch atomicity, verified multi-currency semantics, verified final GL posting enquiry, verified reversal process; plus independent verification/approval of the two mappings.
