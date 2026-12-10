# Phase 2.3 – ERPNext Accounting Test Environment
* Company `T24 Model Bank Test` (TMB, USD, United Kingdom, T24 Company ID GB0010001, profile linked via custom fields on Company). Aljedar untouched.
* Chart: ERPNext Standard template. Reused: Accumulated Depreciation - TMB, Depreciation - TMB (expense), CWIP Account - TMB, Creditors - TMB (payable, company default), Gain/Loss on Asset Disposal - TMB, Capital Stock - TMB. Created: Furniture and Equipment - TMB (Fixed Asset), Bank Account - TMB (default bank).
* Asset Category "Furniture and Equipment" with the four TMB accounts. Masters created for the asset: Location "T24 Test Location", Item T24-TEST-FURNITURE (non-stock fixed asset).
* Draft Asset ACC-ASS-2026-00001 "Office Furniture Test": 6000 USD, straight line, 60 monthly depreciations, residual 0; draft schedule 60 x 100.00. Not submitted; 0 GL entries, 0 Journal Entries in TMB.
* Mappings T24MAP-01014 (Depreciation - TMB -> P&L 64605, 116, Debit) and T24MAP-01015 (Accumulated Depreciation - TMB -> USD1620500010001 / 16205, 166, Credit, TR): Validated, Unverified, Pending.
* `%TRANSACTION` (name derived from the `%<APPLICATION>` pattern, not a documented enquiry) returned for 116 and 166: narrative "Provision", Data Capture Y, no debit/credit column. Debit/credit nature therefore NOT verifiable through it.
* Dry run T24PB-01016: balanced (100/100/0) but Dry Run Failed because both mappings are Pending and Unverified. Not posted, not authorised.
* Bug fixed: Posting Entry currency took the system default (LYD); it is now always the batch currency.
