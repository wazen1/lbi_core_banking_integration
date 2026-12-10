# Phase 2.2 – Financial Integration Preparation and Dry Run

Status: preparation only. Posting is disabled. No OFS INPUT/AUTHORISE was sent, nothing was written to T24,
no ERPNext financial record or company was created or changed.

## 1. Connectivity
T24 host 172.16.35.39:9089 (profile `T24 Model Bank Test`, host already held in the profile): TCP open, read-only
ENQUIRY.SELECT authenticated on the first and only attempt per call (no retries, no credential fallback).

## 2. Financial enquiries (actual results, read-only)
| Enquiry | Criteria used | Result |
|---|---|---|
| %DC.BATCH.CONTROL | `@ID:EQ=<batch>` works | Columns: @ID, ITEMS.NOT.AUTH, ITEMS.USED, LCY.AMOUNT.DEBIT only |
| DATA.CAPTURE.BATCH | `@ID:EQ` rejected ("@ID cannot have EQ operand"); no criteria works | Columns: @ID, DEPARTMENT, BATCH, ITEMS.USED, POSITION.TYPE, LCY.AMOUNT.DEBIT/CREDIT, BALANCED, RECORD.STATUS |
| DATA.CAPTURE.JOURNAL | No criteria returns the entries. `ACCOUNTING.DATE:EQ=20220419`, `BATCH.ID:EQ`, `BATCH:EQ` all returned "No entries to display" | Layout: HEADER lines + TRANS.CODE, ACCT.NUM, TITLE, VAL.DATE, TIME, IND, LOC.CCY, CCY.AMT, NARR |
| DATA.CAPTURE.AU | none | @ID, VALUE.DATE, ACCOUNT.NUMBER, PL.CATEGORY, SIGN, AMOUNT.LCY, AMOUNT.FCY, CURRENCY, DATE.TIME, INPUTTER |
| DATA.CAPTURE.NAU | none | same columns as AU |

Not returned by any enquiry: Department/Company/Accounting Date on %DC.BATCH.CONTROL, Foreign-currency debit/credit totals,
Company and Accounting Date as columns. The journal enquiry takes its batch/date from the enquiry context, so the supported
selection field for it is not yet identified (unverified).

## 3. Existing batches (unchanged)
| Batch | Department | Items used | Items not auth. | LCY debit | LCY credit | Balanced | Record status | Position |
|---|---|---|---|---|---|---|---|---|
| DC221090001001 | 0001 | 1 | 1 | 10.00 | 0.00 | NO | INAU | TR |
| DC221090001002 | 0001 | 1 (control: 3) | blank | 17.30 | 0.00 | NO | IAUT | blank |
| DC221090001003 | 0001 | 0 | blank | 0.00 | 0.00 | YES | INAU | blank |

Observations (facts, not conclusions):
* Batch status (INAU/IAUT), balanced flag and authorisation are three separate things. Batch 003 is Balanced=YES but empty and INAU;
  batch 002 is IAUT yet Balanced=NO. Balanced = YES therefore says nothing about posting.
* `%DC.BATCH.CONTROL` ITEMS.USED for 002 (3) differs from `DATA.CAPTURE.BATCH` (1) – meaning of the two counters is unverified.
* Journal (no criteria) for DC221090001002: transaction code 1, account/category 51000 "Interest Income", value date 19 APR 2022,
  indicator D, CCY.AMT -17.30, narrative "Excess Interest Reversed"; batch totals LCY 0.00 / FCY 0.00 / total -17.30.
  `DATA.CAPTURE.AU` shows the entry DC221090001002003 (PL 51000, sign D, 17.30); `DATA.CAPTURE.NAU` shows DC22109000100100 (PL 51000, D, 10.00).
* A journal/AU/NAU row is **not** proof of final GL posting. No enquiry used here exposes posted GL/entries (e.g. STMT.ENTRY / CATEG.ENTRY);
  that verification is still open.

## 4. Account Mapping extension (implemented)
`T24 Account Mapping` now has: Asset Category (optional), T24 Target Type (Internal Account | P&L Category), T24 Account, T24 Category,
T24 Company, Currency, Transaction Code, Debit/Credit Direction, Position Type, Verification Status (Unverified/Verified), Approval Status
(Pending/Approved/Rejected). Rules: Internal needs a synchronised T24 account (currency/company taken from it); P&L needs a synchronised
category, currency and company; currency must equal the ERPNext account currency; approval only via Approve/Reject buttons (roles
System Manager, T24 Integration Manager, Accounts Manager), requires Validated + Verified, and any change to a key field resets it to Pending.
Existing mappings keep working (default target type Internal Account); none existed.

## 5. First scenario – candidate only (not saved: no USD ERPNext accounts exist)
| Side | Target | T24 target | Txn code | Position | Amount |
|---|---|---|---|---|---|
| Debit | P&L Category | 64605 "Depr Furn/Equip" (synchronised) | 116 | – | 100 USD |
| Credit | Internal Account | USD1620500010001, category 16205 "ProvDepr Fur/Eq" (synchronised, USD) | 166 | TR | 100 USD |

Suitability of both targets and of codes 116/166 is unverified; the transaction-code definitions were not read from T24.

## 6. Proposal – ERPNext test company (not created)
* Company `T24 Model Bank Test`, abbreviation e.g. `TMB`, default currency USD, separate from Aljedar (LYD). Chart: standard template, no changes to Aljedar.
* Minimum accounts (USD): `Furniture and Equipment - TMB` (Fixed Asset), `Accumulated Depreciation - TMB` (Accumulated Depreciation), `Depreciation Expense - TMB` (Depreciation, expense).
* Asset Category `Furniture and Equipment`: fixed asset account, accumulated depreciation account and depreciation expense account as above; depreciation method/rates set by the accountants.
* Mappings to create once the company exists: Depreciation Expense → P&L 64605 / 116 / Debit; Accumulated Depreciation → USD1620500010001 / 166 / Credit / TR, both left Unverified/Pending until approved.

## 7. T24 Posting Batch (dry run, implemented)
Fields as specified plus preview. Checks: debit = credit, mapping resolved (exact, approved only), mapping Approved/Verified/Validated, target/transaction
code/direction complete, direction matches side, currency (batch = entry = mapping = ERPNext account), company (batch = account = mapping = connection T24 company),
duplicate external reference / journal entry (hard block). Authorization status and posting status are forced to "Not Authorized" / "Not Posted - Dry Run Only";
there is no post or authorise method and the module never imports the T24 client.

## 8. Blockers
1. Posting application/version and an OFS source with write authority for DATA.CAPTURE,LCL are not approved or verified; MB.OFS must not be used.
2. Transaction codes 116/166 and targets 64605 / USD1620500010001 not verified in T24.
3. No read-only enquiry identified for final GL/entry verification.
4. Selection field for DATA.CAPTURE.JOURNAL not identified; %DC.BATCH.CONTROL lacks status/balance columns.
5. USD ERPNext test company, accounts and asset category do not exist yet (approval needed).
6. Authorisation workflow (1 authoriser) and DC batch/department rules not documented.
