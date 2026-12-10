# Phase 2.8 – Financial Posting Queue and Approval Workflow

Local workflow only. "Approved - Posting On Hold" is a LOCAL approval of the preparation; it is not a T24 authorization, nothing is sent to T24 (tests patch the T24 HTTP layer to fail), posting stays disabled, no ERP.OFS/ERP.MAKER, existing mappings still Pending/Unverified, 64605 Unknown, the original asset still a draft, Aljedar untouched.

## 1. Financial Posting Queue
Page "Financial Posting Queue" (قائمة انتظار الترحيل المالي) in the workspace: filters, server-side pagination (20/page, max 100), search, status pills, a **Review** dialog, a **Dashboard** tab and a **T24 Execution Readiness** tab. Every column you listed is returned (event, source document/doctype, company, T24 company, posting date, currency, debit/credit/difference, mapping/validation/dry-run/review/approval status, posting availability, last attempt, created by, reviewed by, approved by, current errors).

## 2. Architecture
No new transaction model: the queue is the existing **T24 Accounting Event** (+ its **T24 Posting Batch**) with added workflow fields (`queue_status`, `review_status`, `approval_status`, maker, reviewer, approver, signatures, last material editor). `financial_queue.py` holds the workflow; the engine calls it after every (re)processing and cancellation. New DocType `T24 Integration Audit` (append-only). The workflow fields are read-only and guarded: a direct edit or API write that changes them is rejected unless it comes from the workflow code; event write permission was removed from all roles.

## 3. Maker/Checker workflow
Captured -> mapping validation -> financial validation -> dry run (engine) -> **Submit for Review** (Maker role; needs a clean dry run) -> Pending Review -> **Start Review** (Checker) -> Pending Approval -> **Approve** (Checker) -> Approved - Posting On Hold. **Reject** and **Return for Correction** (reason mandatory). Statuses: Draft, Missing Mapping, Pending Mapping Approval, Validation Failed, Dry Run Completed, Pending Review, Pending Approval, Rejected, Approved - Posting On Hold, Source Cancelled. Reserved and unassignable: Posting, Posting Failed, Posted, Reconciled, Reversal Pending, Reversed. There is no Send to T24: a disabled button on the client and a server function that always refuses and writes a "Posting Blocked" audit entry.
Independence: the approver cannot be the Maker who submitted, the event/batch/source-document creator, or the last material editor. System Manager alone does not confer approval: the explicit Checker role is required (Administrator holds every role by design).

## 4. Approval validation
Before approval the event is re-processed and these must hold: source submitted and valid, not cancelled, fingerprint unchanged, batch balanced, mappings exist/verified/approved, transaction codes present, currency (mapping validated, same currency, not multi-currency), company, P&L classification verified, no duplicate, successful dry run, validation passed, and the batch unchanged since submission. Failures are listed and written to the audit trail. T24 execution blockers are shown separately and are never cleared by local approval (tested: the 11 blockers are identical before and after approval, all "Unresolved").

## 5. Material change protection
A signature (hash of source fingerprint/state, posting date/company/currency, batch lines and amounts, every involved mapping's target, code, direction, currency, position type, verification and approval, connection target) is stored at submission/approval. Any change invalidates the review/approval (status Invalidated, back to the base state, maker must resubmit, an independent approval is needed again). Triggered by hooks on T24 Account Mapping (change, revocation, delete), T24 Connection Settings, T24 Posting Batch, Journal Entry cancellation, and re-checked on every re-processing and at approval. A batch under review or approved cannot be edited directly. History is never overwritten: each invalidation is an audit entry that records the previous approval and what changed.

## 6. Batch review interface
Source (document, date, company, currency, finance book, cost center, status, dimensions); **ERPNext Accounting Entries** (actual: account, debit, credit, account currency, cost center, reference, asset category); **Proposed T24 Entries** (proposal: side, target type, internal account, category, transaction code, direction, amount, currency, position type, mapping); validation checks (balance, currency, company, mapping, classification, duplicate, fingerprint, dry run); T24 execution blockers; audit history.

## 7. Filters
Company, T24 company, connection profile, source document type, journal entry type, asset category, currency, posting date, date range, queue status, validation status, mapping status, approval status, maker, checker, text search. All server-side, restricted to the user's permitted T24-enabled companies.

## 8. Audit trail
Entries: Event Captured, Batch Prepared, Validation Completed/Failed, Dry Run Completed, Submitted for Review, Review Started, Approved, Rejected, Returned for Correction, Reprocessed, Approval Invalidated, Source Cancelled, Posting Blocked. Each stores user, timestamp, event, previous/new status, reason, record fingerprint, small details (no credentials). Records cannot be edited or deleted (validation and on_trash), and no role has write/delete permission.

## 9. Recovery
`get_missed_events` / `recover_missed_events` (Phase 2.7) now also report: cancelled source documents not yet reflected, invalidated approvals awaiting resubmission, events requiring revalidation (outdated mappings/batch/approval). Recovery reprocesses locally, is idempotent, scans only T24-enabled companies and never contacts T24.

## 10. Dashboard
Total events, draft batches, missing mappings, pending mapping approvals, validation failures, successful dry runs, pending review, pending approval, rejected, approved on hold, cancelled sources, invalidated approvals, integration exceptions, unresolved T24 blockers; totals per currency and status (never summed across currencies); ageing buckets (<1, 1-3, 3-7, >7 days) for pending review/approval. Live now: all zero (no Journal Entries exist for the test company).

## 11. Security and permissions
Roles created, assigned to nobody: **T24 Posting Maker**, **T24 Posting Checker**, **T24 Integration Auditor**. Read-only accounting = Accounts User; integration administrators = System Manager / T24 Integration Manager / Accounts Manager (validate, dry run, reprocess, recovery; they cannot approve without the Checker role); Maker submits; Checker reviews/approves/rejects/returns; Auditor reads queue, review and audit only. Cross-company access is refused through the company list and the user's Company User Permissions. All checks are server-side.

## 12. Automated tests
113 pass (91 existing + 22 new): queue loading and columns, 12 filters and pagination, maker submission, independent checker approval, self/maker/last-editor/unauthorised approval prevention, pending mappings, unverified classification, failed dry run, duplicate, material-change invalidation (mapping edit, mapping revocation, amount/fingerprint, connection change, cancellation, direct batch edit blocked), reasons required, audit immutability and history, review screen, queue recovery categories and idempotency, dashboard accuracy, currency separation and ageing, company isolation, read-only roles, reserved statuses, no T24 calls. Real native ERPNext flows in rolled-back transactions; synthetic, not live T24.

## 13. Browser verification
Not performed (ERPNext login required; I do not enter passwords). JS passes `node --check`; backend verified by tests and live read-only calls.

## 14. Actual database changes
Schema: new DocType `T24 Integration Audit`; workflow fields on `T24 Accounting Event` (permissions now read-only); read permission on batch/audit for the new roles; hooks; queue page; workspace links; Arabic strings. Data: three Roles created (no users assigned); no events, audit rows, Journal Entries, batches or asset events remain from testing; mappings (Pending/Unverified), category 64605 (Unknown), the draft asset and Aljedar GL (180 entries) are unchanged.

## 15. Remaining T24 execution blockers
All 11 stay unresolved: write-authorised OFS source (ERP.OFS absent), dedicated integration user (ERP.MAKER not created), secure transport (HTTP in use), verified T24 posting application, verified T24 Maker/Checker, verified transaction codes, verified target classifications (64605 Unknown), verified batch atomicity, verified multi-currency semantics, verified final GL posting enquiry, verified reversal process. In addition: mappings still need independent verification/approval and the pages are not browser-verified.
