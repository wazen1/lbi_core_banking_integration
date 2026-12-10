# DWH Phase 1.1 – Banking Data Discovery and Live Extraction

Read-only extraction from the live T24 Model Bank test environment (existing connection profile, SOAP/OFS enquiries only, sequential, throttled 0.5 s, single attempt per call). Nothing was written to T24, no financial transaction or ERPNext accounting entry was created, no mapping was changed, no scheduled extraction was started. **All figures describe the extracted sample, not the whole bank.** This report contains aggregate counts only; no customer names, full account numbers or credentials.

## 1. Actual database baseline (before -> after)
| Record | Before | After |
|---|---|---|
| T24 categories | 1,695 | 1,695 (unchanged) |
| T24 accounts | 39 | 539 |
| T24 customers | 6 | 101 |
| Account mappings | 2 (Pending, Unverified) | 2 (unchanged) |
| Synchronization logs | 269 | 277 (8 DWH runs) |
| Customer-account links | – | 508 |
| Balance observations | – | 538 |
| Statement entries | – | 36 |
| Reference data records | – | 1,916 |
| Data source verification records | – | 278 |
| TMB Journal Entries / Aljedar GL entries | 0 / 180 | 0 / 180 |

## 2–3. Verified T24 sources and live experiments
All counts are real responses. "Imported/updated/skipped" are records written to local tables; skipped = already present or not stored. Durations are averages per call.

| Enquiry | Criteria | Result | Calls | Records returned | Imported | Updated | Skipped | Avg s | Notes / limitations |
|---|---|---|---|---|---|---|---|---|---|
| `%CUSTOMER` | `@ID:LK=<4-digit prefix>...` (new) | OK | 12 | 123 | 95 | 5 | 23 | 0.18 | **Bounded discovery method**: a 4-digit prefix of the 6-digit ID returns at most 100 ids (14 for 1116..., 58 for 1002...). Returns 8 columns only. |
| `%CUSTOMER` | `@ID:EQ=<id>` | OK | 1 | 1 | – | – | – | 0.25 | previously verified |
| `%CUSTOMER` | `@ID:EQ=<id>,SECTOR:EQ=<description>` | OK, 0 rows | 1 | 0 | – | – | – | – | Sector is not selectable by the returned description (it stores a code). |
| `CUST.BASIC.SCV.PVT` | `@ID:EQ=<id>` | OK | 101 | 101 | – | 100 | 1 | 0.22 | label/value layout; date of birth, gender, marital status, dependents deliberately ignored |
| `CUSTOMER.DETAILS` | `CUSTOMER.CODE:EQ=<id>` | OK | 1 | 1 | – | – | – | 0.13 | same six columns as `%CUSTOMER`; not needed |
| `%ACCOUNT` | `CUSTOMER:EQ=<id>` (verified) | OK | 94 | 512 | 500 | 8 | 4 | 0.48 | Relationship source (see 6). No customer, company, branch, status or date column. |
| `%ACCOUNT` | `CATEGORY:EQ=<c>,CUSTOMER:EQ=<id>` (new, two criteria) | OK | 30 | 91 | – | – | 91 | 0.27 | confirms PRODUCT = category code for 30 products |
| `%ACCOUNT` | `CATEGORY:EQ=<c>,CUSTOMER:EQ=` (empty customer) | OK | 15 | 30 | – | 30 | – | 0.27 | internal accounts; contrasted below |
| `%ACCOUNT` | `CATEGORY:EQ=1001,CUSTOMER:EQ=` | OK, 0 rows | 1 | 0 | – | – | – | – | **negative control**: a customer-account category returns nothing for an empty customer |
| `%ACCOUNT` | `CATEGORY:EQ=14018,CUSTOMER:NE=` | OK, 0 rows | 1 | 0 | – | – | – | – | all 6 accounts of an internal category have an empty customer |
| `%STMT.ENTRY` | `ACCOUNT.NUMBER:EQ=<a>,VALUE.DATE:GE=<d>,VALUE.DATE:LE=<d>` (new, source-side date window) | OK | 5 | 36 | 36 | 0 | 0 | 0.83 | the server applies the window (GE alone: 2 of 12; GE+LE: 6 of 12) |
| `%EB.CONTRACT.BALANCES` | `@ID:EQ=<id>` | OK, **only @ID** | 2 | 1 | – | – | – | 0.2 | exists; exposes no balance columns |
| `%ACCT.ACTIVITY` | `@ID:EQ=<id>` | OK | 1 | 0 | – | – | – | 0.2 | columns ID, DAY.NO, VALUE.DAY; no data for the sample account |
| Reference: `%SECTOR` 113, `%INDUSTRY` 95, `%COUNTRY` 259, `%CURRENCY` 49, `%COMPANY` 7, `%CUSTOMER.STATUS` 28, `%DEPT.ACCT.OFFICER` 156, `%TRANSACTION` 1,028, `%ACCOUNT.CLASS` 154, `%POSTING.RESTRICT` 23, `%LANGUAGE` 4 | none (small tables, 0.1–1.1 s) | OK | 11 | 1,916 | 1,916 | 0 | 0 | 0.14–1.13 | read without selection; the server cannot limit them (largest response 76 KB) |
| `%DEPARTMENT`, `%PRODUCT`, `%ACCOUNT.STATUS`, `%CUSTOMER.TYPE` | none | **Not available** (MISSING ENQUIRY) | 4 | 0 | – | – | – | – | candidate names tried; they do not exist on this T24 |

Targets: 100 customers (reached), 500 accounts (reached: 508 customer accounts + 30 internal; the cap is checked per customer so it was slightly exceeded), 5 statement accounts (reached) but only **36 of the 1,000 target entries exist** in the chosen window (2022-01-01..2022-12-31) for those accounts; more entries would need more accounts, not a wider window.

## 4. Customer extraction (100 customers + 1 pre-existing)
`%CUSTOMER` returns ID, mnemonic, short name, account officer, nationality, residence, sector, industry (sector/nationality/residence/industry/officer come back as **descriptions truncated by the display width**, not IDs). `CUST.BASIC.SCV.PVT` adds full name, target group, client status, client since. No phone, e-mail, address, identity document, date of birth, gender, marital status or dependents were requested or stored. (One customer record from an earlier phase still holds contact details because the connection profile's personal-data switch is still on; that profile was not changed. Recommendation: turn it off.)

## 5. Account extraction
`%ACCOUNT` returns 10 columns (+ the balance column): account id, mnemonic, account officer, product name, currency, limit reference, posting restriction, interest booking, condition group, product code. 539 accounts stored: 508 customer accounts, 30 internal, 1 unresolved. 15 currencies (USD 328, EUR 110, GBP 72, others < 10 each); 45 category codes (top: 1001 = 207, 3304 = 60, 3302 = 36). Category is set only where a `CATEGORY:EQ` selection confirmed that the PRODUCT value equals the category code (30 of 30 products confirmed; 538/539 accounts have a code).

## 6. Customer-account relationships (primary objective)
**Authoritative source found:** `%ACCOUNT` with the selection `CUSTOMER:EQ=<id>` – T24 itself evaluates ACCOUNT.CUSTOMER. The response has no customer column, so the relationship is stored with its source criterion and verification text ("Verified: returned by T24 for the selection CUSTOMER EQ customer id"). Internal accounts are established the same way with an empty `CUSTOMER:EQ=` selection (checked against the negative control above). Nothing is inferred from account numbers, names, mnemonics or categories. Joint holders: no verified source.
- Customers with verified linked accounts: **64**; customer accounts: **508**; internal accounts: **30**; accounts with unresolved ownership: **1**.
- Customers with multiple accounts: **45** (distribution: 19 with one, 8 with two, 7 with three, 7 with four … up to 103); multiple currencies and categories per customer are present.
- Coverage: 92 of 101 customers were queried for accounts; **28 of them have no accounts (verified, because their account query completed)**; 9 customers were not queried (cap reached), so no "no accounts" conclusion is made for them.

## 7. Banking reference data
Stored in `T24 Reference Data` with lineage: Sector, Industry, Country, Currency, Company, Customer Status, Account Officer (department list), Transaction Code, Account Class, Posting Restriction, Language (1,916 records). **Not available:** branch (no branch enquiry; `%COMPANY` has 7 companies and `%DEPT.ACCT.OFFICER` has an "Area" column, neither is verified as a branch), product master (`%PRODUCT`), account status, customer type. Customer attributes are descriptions, so linking them to these tables by ID is not possible without a verified mapping.

## 8. Balance fields
Only **ONLINE.ACTUAL.BAL** (display class POSNEG) is returned, by `%ACCOUNT`. No available, working, opening, closing, value-dated, historical or local-currency-equivalent balance field was found (`%EB.CONTRACT.BALANCES` returns only its id). Documented per observation: source field, currency (the account currency), effective date **not returned**, retrieval timestamp stored, current/historical **unverified**, sign convention **unverified**, meaning **unverified**. Observed values: 538 returned (194 zero, 135 positive, 209 negative, 0 missing); negative is not asserted to mean overdrawn. Observations are append-only (a re-run adds new rows).

## 9. Statement entries
36 entries from 5 accounts: columns returned are id, account, local amount, exchange rate, currency, foreign amount, value date, reference, transaction code, balance type, soft accounting. **Not returned:** booking date, processing date, customer, narrative, reversal reference, debit/credit direction. Original raw strings and signs are kept; numeric copies are stored as text so that an empty amount stays empty (19 entries – local-currency ones – have an empty foreign amount; a first version stored 0 for them and was corrected). Observed signs, taken from the foreign amount or, when none is returned (local-currency entries), from the local amount: 16 negative, 20 positive (the Customer 360 work corrected an earlier version that left the 19 local-currency entries without a sign). Duplicate prevention by the source entry id (re-run stored 0 new). Statement entries are accounting entries, not business transactions.

## 10. Field completeness matrix (counts of fields by status)
| Entity | Verified and available | Unverified meaning | Returned but empty | Not returned by the enquiry | Restricted |
|---|---|---|---|---|---|
| Customer (19 fields) | 7 | 5 | 0 | 6 | 1 |
| Account (21 fields) | 9 | 4 | 0 | 8 | 0 |
| Statement entry (16 fields) | 7 | 2 | 0 | 7 | 0 |
Selected: customer number/mnemonic/short name/full name/client status/target group 100 %; customer-since 10.9 % (11 of 101); account mnemonic 40.4 %; limit reference 30.8 %; posting restriction 0.6 % (3 accounts, meaning unverified); interest booking 0.2 %. Not returned: customer type/status/branch/opening date/language/last modification, account branch/opening date/status/dormancy/position type/available/working balance/last transaction date, statement booking/processing date/narrative/direction. The full matrix is in the *DWH Field Completeness Report*.

## 11. Data quality results
Duplicate accounts 0; duplicate customers 0; missing identifiers 0; invalid currencies 0 (against `%CURRENCY`); inconsistent company references 0; accounts without category 1; unresolved ownership 1; customers not queried 9; failed/partial DWH runs 0; stopped or truncated extractions 0; balance observations with unverified semantics 538; statement entries with unverified sign convention 36. Quality caveats: descriptions are truncated by T24's display width; the sample (prefixes 1110–1119 and 1001–1002) is not random.

## 12. Implemented storage structure
Master records reused: `T24 Customer`, `T24 Account` (+ mnemonic, limit reference, posting restriction, interest booking, condition group, product name, ownership status, source enquiry/run), `T24 Category`. New: `T24 Customer Account Link` (verified relationships), `T24 Statement Entry`, `T24 Balance Observation` (append-only observations), `T24 Reference Data`, `T24 Data Source` (verification registry: enquiry, criteria, outcome, columns, counts, duration, limitations). Every new record carries lineage (connection, T24 company, source enquiry, criteria, synchronization run, retrieval timestamp, verification status). Operational masters and historical observations are separate; new observations never overwrite old ones. Multi-criteria support was added to the existing client (max three validated criteria).

## 13. Reports (29, all on the sample and labelled so)
Customers: directory, by nationality/sector/industry/residence/client status/account officer, account summary, multiple verified accounts. Accounts: directory, by currency/category/product/officer, branch (empty: not available), customer accounts, internal accounts, unresolved ownership, posting restrictions. Statements: directory, by date/account/transaction code/currency (counts and observed signs only; amounts are never summed). Balances: observation report and balance data-quality report. Data quality: field completeness, data quality, data source verification. No active/dormant/closed classification and no deposit totals are produced.

## 14. Dashboard and workspace
Workspace **Banking Analytics Center** (مركز التحليلات المصرفية) with the 11 sections you listed, and an overview page (customers, accounts, categories, verified relationships, currency/category/sector/nationality distributions, statement entries, balance observations, missing-field counts, unresolved relationships, coverage, last successful synchronization). All values come from stored records and are labelled as sample figures.

## 15. Security and permissions
Roles: System Manager, T24 Integration Manager, Accounts Manager (full view); T24 Integration Auditor (masked view: names "Restricted", ids and account numbers partially masked); others denied (Sales User, Accounts User, Maker, Checker tested). Company isolation uses T24-enabled companies narrowed by Company User Permissions. Export is limited to System Manager and T24 Integration Manager; the new DocTypes cannot be written or deleted by any role through the desk. Report access is logged. No banking data leaves the system.

## 16. Automated tests
155 tests pass: the 138 existing plus 17 new (the full run was slowed by another project's tests running on the same machine). The 17 new tests are SYNTHETIC (fake client fixtures shaped like the live responses, stored under a TEST- connection and removed afterwards). They cover customer/account/statement extraction, field mapping, missing fields, duplicates, verified/unresolved/multiple relationships, currency grouping, balance storage (empty never zero), data quality, lineage, reports, masking, company isolation, permissions, export, caps, stop conditions (authentication single attempt, oversized, unexpected structure, repeated failures) and read-only enforcement. They are not evidence of live extraction; the live results are the experiment table above.

## 17. Browser verification
Not performed (ERPNext requires a login that I do not enter). JS passes `node --check`; all 29 reports and the overview API were executed against the live data.

## 18. Actual database changes
Schema: five new DocTypes, new fields on `T24 Account`/`T24 Customer`, new sync-log types, two numeric text conversions, 29 reports, 1 page, 1 workspace, translations. Data: see section 1. Untouched: categories, mappings, Aljedar, financial records. Existing customers' non-empty fields were never overwritten.

## 19. Remaining limitations
Statement coverage is tiny (36 entries); no balance date, no verified balance meaning/sign; no branch/product/status data; customer attributes are truncated descriptions; no joint-holder source; 9 sampled customers were not queried for accounts; the sample is not representative; enquiries cannot be limited by record count at source (only by selection); the reference tables were read without selection (small).

## 20. Recommendations for DWH Phase 1.2
1. Query accounts for the 9 remaining customers and widen the customer sample with more 4-digit prefixes in small batches.
2. Ask the T24 team for a balance enquiry that exposes available/working/closing balances with a date, and confirm the sign convention.
3. Obtain the T24 meaning of ONLINE.ACTUAL.BAL and the POSTING.RESTRICT / INT.NO.BOOKING / CONDITION.GROUP codes (decode with the reference tables).
4. Find an enquiry returning booking date, narrative and reversal reference for statement entries; then extend the statement sample by account and month.
5. Find a source for account status/dormancy, branch and product master.
6. Turn off the personal-data switch on the connection profile.
7. Add an incremental extraction design (high-water marks per source) before any scheduling.
