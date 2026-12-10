# Phase 2.5.A – Chart of Accounts Mapping and Synchronization

Read-only toward T24. No T24 change, no ERPNext account created, no balances synchronised, nothing posted, no mapping approved automatically.

## 1. Page
`Chart of Accounts Mapping` (Arabic: ربط الشجرة المحاسبية), route `/app/chart-of-accounts-mapping`, in the workspace card of the same name. Three panels: ERPNext chart (right), mapping details (centre), T24 directory (left); stacked on narrow screens; CSS flips with `[dir=rtl]`. Top row: statistics cards. Filters: company, T24 profile, account type, accounting classification, currency, mapping status, asset category.

## 2. ERPNext tree
Native `Account` records of the chosen company, hierarchy from `parent_account`, expandable, searchable; per leaf: number, name, type, currency and a status badge (Unmapped / Pending / Verified / Approved / Rejected / Invalid / Ambiguous). Not-eligible leaves (disabled, Temporary, Round Off) are marked. Groups are never counted.

## 3. T24 directory
Synchronised categories with their accounts (code, description, account reference, currency, company, mapping status). Grouping by the first two digits of the category code is a **local categorised view, not the official T24 hierarchy** (stated on the page). T24 classification is "not available" (CATEGORY-LIST returns none; nothing invented). By default only categories with accounts or mappings are listed (15 of 1,695 categories now).

## 4. Mapping functions
Create / Edit / Remove / Verify / Approve / Reject act on the existing `T24 Account Mapping` DocType (no second module). Types: Internal Account, P&L Category, optional Asset Category. New rules in the DocType: ambiguity prevention (an account may not have both a generic and an asset-category-specific mapping for the same direction); Verification Status is changed only by Verify (reset by material edits); approved mappings cannot be removed (reject first).

## 5. Native Account form
`Account` form (hook `doctype_js`, no core change): section "T24 Mapping" (status, mapping, type, category, T24 account, asset category, direction, verification, approval, last synchronisation) and buttons View T24 Mapping, Open T24 Account Details, Open Chart of Accounts Mapping. Multiple mappings are listed.

## 6. Suggestions
`suggest_mappings` needs >= 2 independent signals (name words, accounting-nature keyword, asset category text, approved mapping of a similar account elsewhere); currency is shown only as a note. Results are explained, labelled "Suggested, unverified", never saved. Live: Depreciation - TMB -> P&L 64999 / 64500 (name + nature); Furniture and Equipment - TMB -> 11205 accounts (name + asset category). Accumulated Depreciation - TMB gets **no** suggestion (only the nature keyword matches; T24 descriptions are abbreviated such as "ProvDepr Fur/Eq"). The existing 64605 mapping is therefore not reproduced by the suggestion engine.

## 7. Statistics (actual, T24 Model Bank Test / Aljedar)
TMB: 71 leaf, 69 eligible, 2 mapped, 67 unmapped, 0 verified, 0 approved, 2 pending, 0 currency mismatches, 0 ambiguous, completion (approved/eligible) 0.0%, mapped 2.9%. Aljedar: 80 leaf, 78 eligible, 0 mapped. Counts now: 1,695 categories, 39 T24 accounts, 2 mappings.

## 8. Synchronisation
Buttons reuse existing verified paths: Refresh Categories (`run_sync` Category, CATEGORY-LIST, confirmation first), Sync Accounts by Category and Refresh Selected Account (`sync_accounts_by_category`, criterion `CATEGORY:EQ=<code>`, cap 50), View Synchronization Logs. Not run live in this phase (no new T24 call was needed); the criteria are asserted by a test.

## 9. Approval workflow
Create -> Verify (button, authorised roles) -> Approve (a different user than the creator and the last user who materially changed it) . Material edits reset verification and approval and make the editor ineligible to approve. T24MAP-01014/01015 stay Pending/Unverified (their `last_changed_by` was back-filled with the owner).

## 10. Permissions (server-side, tested)
View endpoints: System Manager, T24 Integration Manager, Accounts Manager, Accounts User. Sales User denied. Accounts User can view but cannot create or review. Review roles: System Manager, T24 Integration Manager, Accounts Manager. Because approval needs a second user, a reviewer other than the creator must exist.

## 11. Browser verification
**Not done.** The ERPNext site showed its login page in the browser pane and I do not enter passwords. Verified at code level only: JS passes `node --check`, page/workspace records exist, API calls run against live data.

## 12. Automated tests
46 tests pass (36 existing + 10 new: tree/company filter, directory, mapping types/currency/asset category, duplicate and ambiguity, maker/checker and resets, status/statistics, suggestion rules, sync criteria, roles, Arabic/RTL code-level). The Arabic/RTL test checks the translation and CSS rule only, not rendering. Existing tests were adjusted so approvals use an independent reviewer user (segregation of duties).

## 13. Limitations
No browser check; classification not available from T24; suggestions are conservative; eligibility rule (leaf, enabled, not Temporary/Round Off) is a local definition; "Refresh Selected Account" refreshes the account's category (no verified `@ID` filter for %ACCOUNT); live sync buttons untested in this phase; Aljedar LYD accounts cannot map to USD T24 accounts (currency validation).
