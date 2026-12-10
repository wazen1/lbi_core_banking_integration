# Phase 2.5.1 – T24 Financial Integration Source and User Configuration

STATUS: PARTIAL. Nothing was created, saved or changed in T24. Financial posting remains disabled.

## 1. BrowserWeb inspection results
* BrowserWeb is reachable from the built-in browser (`/BrowserWeb/` redirects to `BrowserServlet`; the `BrowserLoginServlet` URL alone returns an error page).
* The user signed in manually (I do not type passwords). The menu tree (Admin Menu > System Administration > Security Management System > System Users Management: User Group Management, User Role Management, User Profile Management, Reset User, Reset Password ...) is navigable.
* **Blocker:** every leaf menu item and the command line open the application in a new browser window. The Browser pane blocks popups that are not a direct user click, and the session returned to the sign-in page after the blocked popup. Therefore the OFS.SOURCE form, the USER form, VERSION records and field help could **not** be inspected by me. I did not work around the popup block.
* Existing form state of `OFS.SOURCE I ERP.OFS` (unsaved, from the user's own session) is not visible to me.

## 2. Facts confirmed through the existing read-only connector (`%OFS.SOURCE`, only ID/DESCRIPTION/SOURCE.TYPE are returned)
| Source | Description | Source type |
|---|---|---|
| ERP.OFS | – | **absent** ("No records were found") |
| MB.OFS | Browser. | TELNET |
| TWS | Browser | TELNET |
No other OFS.SOURCE field (Login ID, Generic User, Same Authoriser, routines, Attributes ...) is exposed by that enquiry. `%VERSION` could not be queried: the connector's criteria validator rejects the comma in `DATA.CAPTURE,LCL` (and I did not loosen it).

## 3. Proposed ERP.OFS configuration (PROPOSAL – every field below is UNVERIFIED for R22)
| Field | Proposal | Status |
|---|---|---|
| Description | ERPNext Financial Integration | from request |
| Source Type | **Undetermined.** TELNET is used by MB.OFS/TWS (Browser) but that is not evidence for the SOAP connector. Public docs found only say each source type has its own rules and that TELNET is one type; the type used by `OFSConnectorServiceWS` in this TAFJ install must be read from the web-service / OFS connector configuration (and field help) | unverified |
| Log Detail Level | Except (keeps failures without logging message bodies); Full only temporarily and never in production | proposal |
| Syntax Type | OFS | from request |
| Same Authoriser | unchecked (Maker cannot authorise own input) | required by design |
| Generic User | leave empty (a generic user would sign messages with a privileged identity) | required by design |
| Login ID | leave empty so the signed-on ERP.MAKER user applies | unverified |
| Max Connections, Restrict Link, Initial/Close routines, In/Out Msg Rtn, Msg Pre/Post Rtn, Log File Dir, Offline Queue, Maint Msg Dets, Det Prefix, Version, IB User Check, EOD Validate, Field Val, Attributes, Channel, Password Encrypted, OFS Message Decrypt | not populated; requirements must be read from the R22 field help and the Temenos documentation | unverified |
Do not copy values from MB.OFS/GCS (generic user AUTHORISER, Same Authoriser = Yes).

## 4. ERP.MAKER requirements (to be confirmed in USER / USER.ROLE / EB.USER.ROLE records)
Dedicated new user (not a copy of an existing one), company GB0010001 only, no authorisation, delete, reverse, system-configuration or user-administration rights, access limited to DATA.CAPTURE,LCL input and to the read enquiries already used (`%STMT.ENTRY`, `%CATEG.ENTRY`, `%DC.BATCH.CONTROL`, `DATA.CAPTURE.*`). The R22 records (menu shows User Profile / User Role / User Group Management) and the exact application/version permission model must be read by an administrator; creating the user needs an administrator.

## 5. Maker/Checker design
ERP.MAKER inputs via `DATA.CAPTURE,LCL` (No Of Auth 1). A different human checker authorises in T24 with `DATA.CAPTURE,AUTH`. ERPNext never sends authorise requests. Never use `DATA.CAPTURE,MB.OFS.AUTH` (No Of Auth 0). To verify with an administrator: the checker is a different user; the source has Same Authoriser unchecked; the version's authoriser count is enforced when the source is used; the signed-on user, not the source, defines the identity.

## 6. SOAP compatibility, transport and logging
* Unverified: how `OFSConnectorServiceWS` selects an OFS.SOURCE (our profile field "OFS Source" exists but is empty and unused). It must be read from the service's documented configuration; I will not test alternative request formats.
* Transport: the current connection is plain HTTP on an isolated test network; credentials and entries travel unencrypted. HTTPS (TLS at JBoss or a reverse proxy) is a prerequisite before any financial write; password never logged; log level Except.

## 7. Batch/posting workflow (documented, not verified)
`DATA.CAPTURE,LCL` input -> batch in `DC.BATCH.CONTROL` -> authorise with `DATA.CAPTURE,AUTH` -> check `DATA.CAPTURE.BATCH/JOURNAL/AU/NAU` -> confirm with `%STMT.ENTRY` / `%CATEG.ENTRY`. Whether balance is enforced before authorisation and how partial posting is prevented are unverified (Multi Possible = Y is not an atomicity guarantee). Balanced=YES or Authorised alone is never proof of posting.

## 8. Changes performed
None in T24. No ERPNext change. Existing records T24MAP-01014/01015 (Pending, Unverified), T24PB-01016, T24REC-01059 unchanged.

## 9. Requires administrator action
Read/confirm the OFS.SOURCE field help and the SOAP source-selection mechanism; create ERP.MAKER and its permission records; create/designate an independent checker; review and save ERP.OFS; enable HTTPS.

## 10. Blockers and readiness for 2.5.2
Not ready. Open: source type, source selection by the SOAP service, user/permission records, independent checker, HTTPS, batch atomicity, sign convention, mapping approval.
