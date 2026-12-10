# Phase 2.4 – Financial Verification and Reconciliation (read-only)

Live T24 results are marked LIVE; fixtures in the automated tests are SYNTHETIC.

## 1. %STMT.ENTRY (LIVE)
* `ACCOUNT.NUMBER:EQ=EURUSD1401800010001` → 12 records (matches BrowserWeb). Mix of tx codes 130 (small positive amounts, reference 112798) and 131 (-39,153.60 and -54,423.50 EUR/-36000, -50040).
* `ACCOUNT.NUMBER:EQ=USD1620500010001` → "No records were found" (the server adds `COMPANY.CODE = "GB0010001"` itself).
* Returned columns: @ID, ACCOUNT.NUMBER, AMOUNT.LCY, EXCHANGE.RATE, CURRENCY, AMOUNT.FCY, VALUE.DATE, TRANS.REFERENCE, TRANSACTION.CODE, BALANCE.TYPE (empty), SOFT.ACCTNG.DTLS (empty).
* NOT returned over OFS: Company Code (only as an implicit filter), Booking Date, Position Type, Our Reference, Product Category, Department Code, System ID, THEIR.REFERENCE. They are not invented.
* Numbers use thousands separators ("-39,153.60"); the parser strips them.

## 2. %CATEG.ENTRY (LIVE)
* `@ID:EQ=198450167473518.040001` works → 1 record: category shown as "51-000" (normalised to 51000), product 20020, dept 1, LCY 56.87, GBP 43.63, reference FX2208016992, tx code 300.
* `CATEG.ENTRY.ID:EQ=198450167473518.040001` also works and returns the same single record; the code uses `@ID`.
* `PL.CATEGORY:EQ=64605` → no records (confirmed). 64500/64999 were not re-queried over OFS (BrowserWeb observations only).
* The 51000 category (2,862 entries) was not fetched. The UI preview requires an entry ID; code refuses any result above 50 rows. A category-only query is used only for the expected P&L target of a posting batch during reconciliation.
* Columns: @ID, PL.CATEGORY, PRODUCT.CATEGORY, ACCOUNT.OFFICER (= Dept), AMOUNT.LCY, CURRENCY, AMOUNT.FCY, TRANS.REFERENCE, TRANSACTION.CODE, BALANCE.TYPE, SOFT.ACCTNG.DTLS.

## 3. Batch enquiries (LIVE)
| Batch | Balanced | Record status | Items used / not auth. | Interpretation |
|---|---|---|---|---|
| DC221090001001 | NO | INAU | 1 / 1 | not authorised, unbalanced |
| DC221090001002 | NO | IAUT | 1 / – | authorised but unbalanced: not reconciled |
| DC221090001003 | YES | INAU | 0 / – | empty: balanced says nothing about posting |
Posting is always reported "Not verified": no enquiry confirms GL posting.
`DATA.CAPTURE.BATCH` has no verified selection field, so it is read without criteria (capped, filtered in memory, nothing persisted). `%DC.BATCH.CONTROL` is filtered by `@ID:EQ`.

## 4. DATA.CAPTURE.JOURNAL `DATE` (LIVE)
`DATE:EQ=20220419` returns the DC221090001002 entry (code 1, 51000 Interest Income, D, -17.30). `DATE:EQ=20990101` returns "No entries to display", so the filter is enforced. (Earlier `ACCOUNTING.DATE` was not a valid field.)

## 5. Feature
* DocTypes `T24 Financial Reconciliation` (+ child `T24 Reconciliation Line`); button *Run Reconciliation Check* reads the posting batch mappings, queries only the mapped target (`%STMT.ENTRY` by account, `%CATEG.ENTRY` by P&L category), and compares reference, transaction code, currency, amount (currency amount), debit/credit sign, optional value date, T24 company. Entry IDs and a message are kept; no balances/customer data.
* Page *Financial Verification*: statement preview (by account), category preview (by entry ID), batch verification.
* Statuses: Not Checked, No Matching Entries, Partially Matched, Fully Matched, Amount/Currency/Reference Mismatch, Possible Duplicate, Inconclusive, Verification Failed. Matching amounts alone are never accepted (no expected reference → Inconclusive). Sign convention (debit = negative, seen only on one journal row) is unverified: until `t24_sign_convention_verified` is set in site config no line can be Fully Matched.
* The local posting batch is never modified (always "Not Posted - Dry Run Only").

## 6. Depreciation scenario (LIVE, record T24REC-01059)
Debit P&L 64605 / 116 / 100 USD → 0 entries. Credit USD1620500010001 / 166 / 100 USD → 0 entries. Overall **No Matching Entries**. Mappings T24MAP-01014/01015 remain Pending/Unverified. 116 (Provision, Debit) and 166 (Provision, Credit) are manually verified in BrowserWeb per the request; their suitability for depreciation is not approved.

## 7. Interface
Workspace card "Financial Reconciliation": Account Mapping, Posting Batch, Entry preview/Batch verification page, Reconciliation Results, Synchronization Logs. Arabic strings added. **Browser verification was not done**: the browser pane showed the login page and I do not enter passwords; JS files pass `node --check` and the page/workspace records exist.

## 8. Blockers for posting
Posting application and write-authorised OFS source for DATA.CAPTURE,LCL; batch controls; Maker/Checker workflow; sign convention; approval of the two mappings; no enquiry confirming GL posting beyond STMT/CATEG entries.
