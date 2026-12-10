# Phase 2.1 — Accounting discovery and GL mapping preparation

Read-only discovery. Nothing was posted, no ERPNext account was created or changed, and no mapping was saved or approved.
Status legend: **Suggested – unverified** = a proposal for human review only.

## 1. Relevant T24 categories (from the 1,695 synchronized)
69 categories matched the keyword list. The accounting-relevant ones:

| Category | Description | Purpose (inferred, unverified) | Accounts synchronized |
|---|---|---|---|
| 11000 | Fixed Assts | Fixed assets header | 0 (none returned by T24) |
| 11010 | Land | Land (asset) | 1 |
| 11100 / 11199 | Buildings | Buildings header | 0 |
| 11105 | Building - Own | Own buildings (asset) | 2 |
| 11205 | Furniture/Equip | Furniture and equipment (asset) | 2 |
| 11210 | IT Hardware | IT hardware (asset) | 2 |
| 11215 | Software | Software (asset) | 2 |
| 11220 | Vehicles | Vehicles (asset) | 2 |
| 11221 | Movable Asset1 | Other movable asset | 1 |
| 16000 / 16100 / 16200 | Prov for Dep / ProvDeprBldg / ProvDeprMA | Provision for depreciation headers | 0 |
| 16005 | Prov Depr Land | Accumulated depreciation, land | 1 |
| 16105 | ProvDep BldgOwn | Accumulated depreciation, own buildings | 2 |
| 16205 | ProvDepr Fur/Eq | Accumulated depreciation, furniture/equipment | 2 |
| 16210 | ProvDepr ITHwre | Accumulated depreciation, IT hardware | 2 |
| 16215 | ProvDepr Sware | Accumulated depreciation, software | 2 |
| 16220 | ProvDepr Vehs | Accumulated depreciation, vehicles | 3 |
| 64500 / 64999 | Depreciation | Depreciation expense (P&L) | 0 |
| 64505, 64530, 64535 | Depr on Land / Bldgs / Bldgs Own | Depreciation expense (P&L), by class | 0 |
| 64605, 64610, 64615, 64620 | Depr Furn/Equip / IT Hardwar / Software / Vehicles | Depreciation expense (P&L), by class | 0 |

No category matched ACCUMULATED, DISPOSAL, COMPUTER or PREMISES. The matching asset / provision / expense families
share a numeric suffix pattern (e.g. 11205 – 16205 – 64605). That is an observation about this Model Bank data, not a verified rule.

## 2. T24 accounts retrieved (`%ACCOUNT`, `CATEGORY:EQ=<code>`, 0–3 accounts per category)
Reference and currency only; no balances, no customer data. All returned accounts are USD.
Asset: 11010 USD110100001; 11105 USD111050001, USD1110500010001; 11205 USD112050001, USD1120500010001;
11210 USD112100001, USD1121000010001; 11215 USD112150001, USD1121500010001; 11220 USD112200001, USD1122000010001; 11221 USD1122100010001.
Provision: 16005 USD160050001; 16105 USD161050001, USD1610500010001; 16205 USD162050001, USD1620500010001;
16210 USD162100001, USD1621000010001; 16215 USD162150001, USD1621500010001;
16220 USD162200001, USD1622000010001, USD1622000100001.
Depreciation-expense categories (64xxx) returned **no** accounts: they are P&L categories, not account records.

## 3. Existing ERPNext accounts (company Aljedar, currency LYD; chart unchanged)
| Account | Type | Root | Parent | Kind |
|---|---|---|---|---|
| Buildings - A | Fixed Asset | Asset | Fixed Assets - A | leaf |
| Furniture and Fixtures - A | Fixed Asset | Asset | Fixed Assets - A | leaf |
| Office Equipment - A | Fixed Asset | Asset | Fixed Assets - A | leaf |
| Electronic Equipment - A | Fixed Asset | Asset | Fixed Assets - A | leaf |
| Software - A | Fixed Asset | Asset | Fixed Assets - A | leaf |
| Plants and Machineries - A, Capital Equipment - A | Fixed Asset | Asset | Fixed Assets - A | leaf |
| CWIP Account - A | Capital Work in Progress | Asset | Fixed Assets - A | leaf |
| Accumulated Depreciation - A | Accumulated Depreciation | Asset | Fixed Assets - A | leaf |
| Depreciation - A | Depreciation | Expense | Indirect Expenses - A | leaf |
| Gain/Loss on Asset Disposal - A | (none) | Expense | Indirect Expenses - A | leaf |
| Fixed Assets - A | – | Asset | Application of Funds (Assets) - A | **group** |

No Vehicles, Land or Computer Equipment account exists. There are **no Asset Categories**. The company defaults point to
Accumulated Depreciation - A, Depreciation - A, Gain/Loss on Asset Disposal - A and CWIP Account - A.

## 4. Proposed mapping (not saved, not approved)
All ERPNext accounts are LYD and all sampled T24 accounts are USD. Currency is **not** used as a matching criterion, and every row below fails currency validation.

| ERPNext account | Type | T24 category | T24 account reference(s) | Purpose | Matching reason | Status |
|---|---|---|---|---|---|---|
| Buildings - A | Fixed Asset | 11105 Building - Own | USD111050001, USD1110500010001 | Buildings | Same purpose; ERPNext type Fixed Asset; T24 asset-family category. 11100/11199 "Buildings" are headers with no accounts | Suggested – unverified |
| Furniture and Fixtures - A | Fixed Asset | 11205 Furniture/Equip | USD112050001, USD1120500010001 | Furniture | Same purpose | Suggested – unverified |
| Office Equipment - A | Fixed Asset | 11205 Furniture/Equip (shared) | same as above | Equipment | Only T24 equipment category is shared with furniture; needs a decision | Ambiguous – not suggested |
| Electronic Equipment - A | Fixed Asset | 11210 IT Hardware | USD112100001, USD1121000010001 | Computer equipment | Purpose (IT/electronic equipment), names differ | Suggested – weak, unverified |
| Software - A | Fixed Asset | 11215 Software | USD112150001, USD1121500010001 | Software | Same name and purpose | Suggested – unverified |
| (none in ERPNext) | – | 11220 Vehicles | USD112200001, USD1122000010001 | Vehicles | ERPNext has no vehicle account | **Missing in ERPNext** |
| Accumulated Depreciation - A | Accumulated Depreciation | 16105, 16205, 16210, 16215, 16220, 16005 | see section 2 | Accumulated depreciation | T24 keeps a separate provision category per asset class; ERPNext has one account, so a 1:1 map is not possible | **No single mapping** |
| Depreciation - A | Depreciation | 64500 or 64999 "Depreciation" (P&L); class split 64535/64605/64610/64615/64620 | none (P&L category) | Depreciation expense | Same purpose | Suggested – unverified, P&L category |
| Gain/Loss on Asset Disposal - A | Expense | none found | – | Asset disposal | No disposal category matched | **Missing in T24 discovery** |
| Plants and Machineries - A, Capital Equipment - A, CWIP Account - A | – | 11221–11230 "Movable Asset n" | 11221: USD1122100010001 | – | No basis to match | Not suggested |

Classification: 11xxx are asset (balance-sheet) categories with accounts; 16xxx are provision (balance-sheet) categories; 64xxx are P&L
categories with no account records; none of the headers (11000, 11100, 16000 …) is a posting target. These roles come from the descriptions and the
standard Temenos numbering convention and must be confirmed in T24.

## 5. First depreciation scenario (design only, nothing created)
Debit Depreciation Expense, Credit Accumulated Depreciation.
- ERPNext: Debit **Depreciation - A** (Expense); Credit **Accumulated Depreciation - A** (Asset). Both are leaf accounts and are the Company defaults.
- Potential T24 targets (unverified): Debit a P&L depreciation category (64500/64999, or per class 64535 own buildings, 64605 furniture, 64610 IT hardware,
  64615 software, 64620 vehicles); Credit the matching provision account (e.g. 16105 USD161050001 for own buildings, 16205 for furniture, 16210 IT hardware, 16215 software, 16220 vehicles).
- Needed before any posting: currency decision (LYD vs USD), a per-class ERPNext accumulated-depreciation strategy, Asset Categories, and a confirmed T24 posting mechanism.

## 6. Missing information and required T24 input
1. Confirmation of which category ranges are balance-sheet, provision and P&L in this T24 configuration.
2. How an OFS posting reaches a P&L category (no ACCOUNT record exists for 64xxx): the application or version, and the posting key.
3. The T24 application and version for a depreciation entry (e.g. a journal/ fixed-asset posting) and the OFS.SOURCE with write authority (not TWS).
4. Currency policy: ERPNext company currency is LYD, the sampled T24 accounts are USD.
5. A disposal-related category or account, if one exists.
6. Which of the two account-ID formats per category is canonical (9-digit vs 13-digit).
7. ERPNext side: Asset Categories, Vehicles/Land/Computer Equipment accounts, per-class accumulated depreciation accounts (to be decided by the accountants; nothing was created).
