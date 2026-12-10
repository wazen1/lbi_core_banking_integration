# Phase 2.5.A.1 – Accounting Mapping Improvements and Validation

Read-only toward T24 (only the already verified `%ACCOUNT` by category and `%CATEG.ENTRY` by entry ID were called). No mapping created/verified/approved, no ERPNext account created, Aljedar untouched, posting disabled. T24MAP-01014/01015 remain Pending/Unverified.

## 1. Directory visibility
View filter on the T24 panel: All synchronized categories (1,695) / With synchronized accounts (14) / With mappings (2) / Unmapped (1,693) / Without synchronized account records (1,681). Server-side pagination (100 per page, 17 pages for "all"), search over code, description and account. Per category the page now says one of: *accounts synchronized*, *confirmed: no accounts in T24 (date)*, *accounts exist in T24 but are not synchronized*, *accounts not checked in T24*. New fields on `T24 Category` (`accounts_checked_on`, `accounts_found`) are written by the existing category sync; the nine 64xxx categories (64500, 64505, 64530, 64535, 64605, 64610, 64615, 64620, 64999) were re-checked with the verified `CATEGORY:EQ=` criterion and are now "confirmed: no accounts" (checked 2026-12-01). All other categories are "not checked", not "no accounts".

## 2. Terminology dictionary and suggestion engine
* New DocType `T24 Accounting Term` (term, meaning, language, enabled), 49 defaults including all listed ones (Depr, Prov, Furn, Equip, Accum, Exp, Inc, FA, Fur/Eq, ProvDepr) plus common T24 abbreviations (Bldg, Sware, Hwre, Veh(s), Gen(l), Spc, Oth(s), Mov, Asst, Acct) and Arabic wording (إهلاك، مجمع، مخصص، أثاث، معدات، مباني، سيارات، برمجيات، مصروف، إيراد، أصول ثابتة ...). Defaults are inserted only if missing, never overwrite administrator edits; edits apply immediately (cache cleared).
* Normalisation: compound splitting (ProvDepr -> prov depr), case, punctuation, Arabic letter/diacritic normalisation and prefix removal (ال، وال), longest-phrase-first term expansion (also phrase synonyms: "accumulated depreciation" = "depreciation provision"), filler words, singularisation.
* Matching (`suggest_mappings`): needs >= 2 independent signals: normalised name words, accounting nature (Depreciation must express *depreciation* and not *provision*; Accumulated Depreciation must express both; Fixed Asset must express neither), asset category words, approved mapping of a similar account elsewhere. Wrong-nature candidates are dropped. Currency and numeric ranges are not evidence. Reasons are shown with each suggestion. No relationship is hardcoded.
* Live evaluation (Asset Category "Furniture and Equipment"):
  * Depreciation - TMB -> top result **64605** (3 signals); 64500, 64505, 64529 ... follow with 2.
  * Accumulated Depreciation - TMB -> top results **16205**: USD162050001 and **USD1620500010001** (3 signals); other provision categories (16005, 16210, 16215 ...) rank lower.
  * Furniture and Equipment - TMB -> **11205**: USD112050001 and USD1120500010001.
  The same ranking is also tested on synthetic categories with unrelated codes (90001-90007), showing it does not depend on the live numbers.
* Limitation: without an Asset Category a plain account such as "Furniture and Fixtures" yields only one signal and therefore no suggestion.

## 3. Accounting classification
Shown as: *Internal Account category* (T24 ACCOUNT records exist for the category), *Balance Sheet* / *Profit and Loss* (only from stored evidence with a source), *Unknown* (everything else). Evidence rule implemented: a category for which `%CATEG.ENTRY` returns entries becomes Profit and Loss (source recorded). Live: **51000** is now Profit and Loss (entry 198450167473518.040001 returned for it). 64605 and the other 64xxx categories stay **Unknown** (CATEG.ENTRY returned nothing), so their suggestions carry the note "Classification unverified". Classification is never derived from the numeric range, and no T24 hierarchy is implied (the first-two-digit grouping is labelled as a local view).

## 4. Native ERPNext Account form
The "T24 Mapping" section lists T24 account reference, category code, **T24 description**, **currency**, mapping type, asset category, direction, verification, approval and last synchronization; buttons unchanged. Verified at data level (`get_account_summary` for Accumulated Depreciation - TMB returns USD1620500010001 / 16205 / USD / Unverified / Pending). Native accounting behaviour is untouched (form hook only; no core change, no stored fields).

## 5. Browser verification
**Not performed.** The ERPNext site still shows its login page in the browser pane and I do not enter passwords or bypass authentication. Not verified in a browser: page layout, LTR/RTL rendering, tree expansion, directory filters/pagination, suggestion display, Account form section, responsive layout and role-restricted views. Code-level checks: JS passes `node --check`; server APIs exercised by tests and live calls.

## 6. Tests
59 pass (46 existing + 13 new): normalisation (abbreviations, compounds, punctuation, English/Arabic), configurable dictionary, defaults not overwriting edits, directory views/pagination/search, accounts-state wording, account-sync check recording, evidence-based classification (including P&L marking only on returned entries), suggestion ranking on synthetic data, no auto-creation, currency not evidence, live evaluation of 64605 / 16205 (+USD1620500010001) / 11205, account summary fields. Two existing tests were adjusted only for the API/behaviour change (directory call signature; classification no longer always null).

## 7. Limitations / next
Browser verification outstanding; classification evidence exists for 51000 only; "confirmed: no accounts" only for the nine rechecked categories; abbreviations outside the dictionary are not understood (add them in `T24 Accounting Term`); 64605 stays Unknown until a verified P&L signal exists.
