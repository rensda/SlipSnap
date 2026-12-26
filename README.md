# SlipSnap

Capture receipts and documents with your phone or desktop browser and archive them in encrypted form: a "paperless office" for the family, as a single Docker container on Unraid. No cloud, no external services (except optional ones you turn on, such as cloud backup or AI recognition).

The app is available in English and German. It follows the language of the device; you can change this per device under *Settings → Display → Language*. This README uses the English labels.

## Architecture

![SlipSnap architecture](docs/architektur.svg)

Editable in [draw.io](https://app.diagrams.net): [`docs/architektur.drawio`](docs/architektur.drawio). Both files are generated from `docs/architektur.py` with `python docs/architektur.py docs` and are updated with every architecture change.

## Status

| Step | Content | Status |
|---|---|---|
| 1 | Foundation, users, passkeys, encryption, PWA, capture | ✅ |
| 2 | OCR (RapidOCR + Tesseract, local), recognition of merchant/date/amount | ✅ |
| 3 | Categories, tags, year/month, filters, overview with totals | ✅ |
| 4 | PDF export, printing, encrypted backup (OneDrive, Google Drive, iCloud) | ✅ |

## Usage

* **Start page:** The page you see first is made up of widgets: month so far against last year, the month as a receipt, calendar, to-dos, latest receipts, categories, year, favorites, status and more. With "Customize" you add, remove, move and resize them. Every user has their own start page, and it is the same on all of their devices. The arrows next to the month show an earlier month.
* **Capture in the background:** After "Save document", the form is ready for the next receipt right away. While a receipt is on its way, it is shown under "Capture" as "Saving…". If the upload fails, the receipt stays there with "Try again" and "Discard", and the camera button gets a red dot. Once the connection is back or you are signed in again, SlipSnap uploads it on its own. Do not fully close the app until then: unsaved photos are held only in memory. "Sign out" asks for confirmation as long as photos, uploads in progress or shared files are not saved yet.
* **Files already stored:** If some of the files are already stored when you save or share (same file hash), SlipSnap leaves out only those and saves the rest. The app tells you so after saving. The document's note lists only files that are also in a receipt set to "Everyone". If all files are already known, the existing document opens.
* **Your input is kept:** Photos, the "Only me" setting, title, date, document type and category stay in place when you switch views and after you sign in again. If someone else signs in on the same device, your input is discarded.
* **Editing a document:** Possible even while text recognition (OCR) is still running. Recognized values only fill fields that nobody has changed. If you have already entered the converted amount for a receipt in a foreign currency, the currency next to it is kept as well. "Save" saves only changed fields, so two people can edit different fields at the same time (if both edit the same field, the last entry wins).
* **Server unreachable:** If the server cannot be reached, SlipSnap says so and offers "Try again". Once it is back, SlipSnap carries on by itself.
* **Notices for administrators:** A notice appears on the start page and above the receipt list when the certificate is about to expire, no backup has succeeded for too long, receipts are damaged, the virus scan found malware or its schedule has failed for too long, less than 2 GB is free in the data folder, emails cannot be fetched from a mailbox, or invoice emails were not imported. Other users do not see these notices.

## Security

* **Database:** SQLCipher (AES-256), key derived from the master key.
* **Documents:** Every file, its details (merchant, date, amount etc.) and the recognized text are encrypted with a separate key per document (AES-256-GCM). Technical data such as owner, visibility, timestamps and file size is protected by the database encryption.
* **"Only me":** The document key is wrapped with the owner's personal key. That key is obtained from the passkey at sign-in (WebAuthn PRF) and is held only in memory. Neither other users, nor administrators, nor anyone with access to the disk can read these documents.
* **"Everyone":** Document key wrapped with the family key (derived from the master key).
* **Recovery key:** Every user receives one at registration. Without it, private documents can no longer be read if all passkeys are lost.
* **Devices without PRF support:** In this case, you choose a passphrase during setup (Argon2id).
* Images are stripped of metadata (e.g. GPS) when they are saved, then rotated, straightened and cropped to the receipt automatically. For a receipt that is already saved, the “Crop” button (“Zuschneiden”) does this again without reading the text again. It can be undone as long as the receipt stays open.
* **No root:** The server drops root privileges at startup and runs as `99:100` (nobody:users, as is usual on Unraid). For this, ownership of `/data` and `/keys` is assigned to that user at startup. Use `SLIPSNAP_UID`/`SLIPSNAP_GID` for other IDs.
* **Uploads:** Images over 50 megapixels are rejected (HEIC even before decoding) to protect against "decompression bombs". PDF pages are limited to a maximum of 3600 pixels for text recognition.
* **Checks on every build:** `pip-audit` (Python packages) and Trivy (operating system packages in the image). If `pip-audit` finds a known vulnerability or Trivy finds a fixable one rated HIGH/CRITICAL, the build fails and no image is published. Exceptions are listed in `.github/workflows/docker.yml`.

## Installation on Unraid

1. **DNS:** Create an entry such as `receipts.example.com` that points to the **internal** IP of the Unraid server.
2. **Certificate:** Copy `fullchain.pem` and `privkey.pem` of the wildcard certificate to `/mnt/user/appdata/slipsnap/certs/`. The container must be able to read the files. If the certificate expires in less than 21 days, administrators see a notice on the start page and above the receipt list, and a warning is written to the log at startup. Restart the container after replacing the files; only then is the new certificate used. (With `SLIPSNAP_TLS=off`, the reverse proxy is responsible for this, so there is no notice.)
3. **Template:** Copy `unraid/slipsnap.xml` to `/boot/config/plugins/dockerMan/templates-user/my-SlipSnap.xml`, then select "SlipSnap" in Unraid under *Docker → Add Container*.
4. Enter the **domain and address** in the template, e.g. `receipts.example.com` and `https://receipts.example.com:8443`.
5. Start the container, open the address on your phone and create the administrator account with a passkey.
6. **Important:** Back up `/mnt/user/appdata/slipsnap/keys/master.key` separately (e.g. printed out or in a password manager). Without this file, the database and all documents, including private ones, can no longer be read. SlipSnap backups contain a copy of it.

### Protection against malware

* **PDF sanitizing** (always active): JavaScript, automatic actions, program launches, embedded files and multimedia are removed when documents are captured or imported. PDFs without such content stay byte-identical, so their digital signatures stay valid. Damaged or password-protected PDFs are rejected.
* **Virus scan (optional):** Install the container `clamav/clamav:stable` in Unraid (port 3310, needs around 1 GB of RAM), then enter the IP of the Unraid server in SlipSnap under *Settings → Virus scan*. Each source has its own switch: "Capture in the app", "Sharing from iPhone" and "Email import". If scanning is on for the email import and ClamAV is unreachable, nothing is fetched; the emails stay unread. "Scan all documents" scans the documents that are already stored, each time with the key of the signed-in user (other users' private documents stay unreadable). "Schedule" does the same automatically (daily, weekly or monthly at a chosen hour, off by default): "everyone" documents are always scanned, private ones only while their owner is signed in, because the server does not store user keys; otherwise they are scanned after the owner's next sign-in. If ClamAV is unreachable, the scan is retried every hour (from the fourth attempt on, once a day). Administrators see a notice above the receipt list if malware is found or no scan has succeeded for two days (weekly schedule: 9, monthly: 34). Nothing is deleted automatically.
* **Spam/junk** in the email import: PDFs only, and only if scanning is on for the email import; they get the tag "Spam".
* **Enclosures** in the email import: terms and conditions, cancellation policies, privacy notices and the like are left out (recognized by the file name, or by the heading on page 1 unless that page has invoice markers such as "Rechnungsnummer" (invoice number)). What was left out is listed in the document's note; if an email contains only enclosures and its text is not an invoice, it is listed with the reason under "Not added". Can be turned off per mailbox.
* **Invoice in the email text:** Emails without an attachment are imported as a PDF (From/Date/Subject header lines plus the email text) if the text looks like an invoice. Emails received directly need an amount and a clear marker: an invoice number, a receipt or confirmation in the subject, a total together with wording that indicates a purchase, a payment (e.g. PayPal, booking confirmation) or a request for payment. For forwarded emails, an amount plus a matching word is enough. During the conversion (WeasyPrint), nothing is loaded from the internet; only images contained in the email itself are used. If the virus scan is on for the email import, the whole email is scanned first and the generated PDF afterwards. Can be turned off per mailbox; other emails are listed with the reason under "Not added".
* **Photos from the iPhone Mail app** (embedded in the text) are imported: JPEG with a shorter side of at least 480 pixels, or HEIC, only from simple emails without any other attachment, not from newsletters, shop emails, emails with a company signature or spam folders.
* **Attachments that are already stored** (same file hash) are left out individually and named in the note; if all of them are already stored, the email is rejected.
* **Missing attachment:** If the PDF was lost when the email was forwarded, this is given as the reason under "Not added"; in that case, open the original email, wait until the PDF is displayed, and forward it again.
* **"Not added" list:** "Delete" removes an entry from the list and its notice. The email itself stays in the mailbox and is not tried again.
* **Folder names with umlauts** are supported. Emails that were deleted or moved are not retried and are listed once with the reason.
* **Hardened container:** The template starts the container with a read-only file system (`--read-only`, `/tmp` in RAM, max. 2 GB, takes up only what is needed at the moment, e.g. for ZIP export and text recognition), without additional privileges (`no-new-privileges`) and only with the Linux capabilities needed to switch to 99:100. For existing containers, enter this under *Advanced View → Extra Parameters*:
  `--read-only --tmpfs /tmp:rw,nosuid,nodev,size=2g --security-opt no-new-privileges:true --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID --cap-add DAC_OVERRIDE --cap-add FOWNER`

On your phone, "Add to Home Screen" (iPhone: Share menu, Android: Chrome menu) installs SlipSnap like an app.

### Private image (ghcr.io)

The image is currently public and needs no login. If it is made private, log in once in the Unraid terminal:

```sh
docker login ghcr.io -u rensda
# Password: GitHub token (classic) with the "read:packages" scope
```

## Search, favorites and trends

* **Search:** One field for merchant, text, period and amount, entirely without AI. Examples: `Spar December over €50`, `invoices 2026`, `last month`, `last 14 days`, `1 December to 24 December`, `since October`, `this year from 1,000`, `between 40 and 70 €`, `about €50`. German works in both languages of the app: `Spar Dezember über 50 €`, `1.12. bis 24.12.`, `heuer ab 1.000`. If the app is set to English, it also understands words that would be ambiguous in German (`may`, `20 to 50`) and the English names of the built-in categories and types; `5/12` is 5 December. Below the search field, SlipSnap shows what it understood.
* **Without a year**, the most recently started period applies: in January, "20 December" means last December. Only a single month name ("December") searches all years.
* **Words:** A search word of four or more letters also matches in the middle of a word: "versicherung" (insurance) finds Haushaltsversicherung (household insurance). Shorter ones match only at the beginning or end. Short store names such as Spar, OBI or dm only match as a whole word: "Spar" also finds EUROSPAR and INTERSPAR, but not "gespart" (saved). You can leave out umlauts (type ue for ü), ß (type ss), accents and apostrophes. If you enter several words, all of them must occur.
* **Credit notes:** You find them by the printed amount; the minus sign does not matter.
* **Favorites:** "Save filter" saves the search and all filters, including merchant and "Totals". Only you can see your favorites.
* **Trends:** For the current year, the percentages compare with the same period of the previous year. Different spellings of a merchant count together. Credit notes pull the bars below the zero line. If there is nothing or only a credit note in the comparison period, no percentage is shown.

## Learning categories

New receipts automatically get the category that the family last assigned by hand to the same merchant. Assigning it once is enough, also via "Select" → "Category" for several receipts. If the family has not assigned one itself, the category most often given automatically to this merchant's recent receipts applies, then a built-in list of well-known chains. Legal form and country in the name do not matter ("T-Mobile Austria GmbH" = "T-Mobile"). SlipSnap learns only from "Everyone" receipts, never from "Only me" receipts. Older receipts without a category are not assigned one retroactively.

## Leaving receipts out of the totals

For receipts that you only keep on file (e.g. money you advanced and will get back): detail view → turn off the switch "Count in totals and statistics", or in the list "Select" → "Totals" for several at once. The receipt stays stored and searchable, but its amount is left out of all totals, the overview, the trends and the most frequent products. The overview shows these receipts together under "Not counted"; in the filter, the option is called "Totals". This setting is stored encrypted with the receipt's other details.

## Export and printing

* **PDF per document:** Detail view → "PDF" or "Print". Photos go into the PDF unchanged, with the already recognized text as an invisible layer on top (searchable, but the lines do not sit exactly on the printed words). If a document consists of exactly one PDF, the file is exported byte for byte: digital signatures (e.g. "Amtssignatur", the official signature of Austrian authorities) and form fields are preserved. Multiple files are merged into one PDF, and signatures are lost in the process.
* **Bulk export:** "ZIP" in the list exports all currently filtered documents as PDFs plus `Overview.csv` (for Excel, semicolon-separated). Headings, file names and the names of the built-in categories and types follow the language of the app.

## Backup

*Settings → Backup*, administrators only.

* **Encryption:** Every backup is encrypted with a dedicated backup passphrase (Argon2id + AES-256-GCM, authenticated in blocks). Without the passphrase, a backup cannot be read.
* **Contents:** Database, all encrypted files with their checksums, and the master key. "Only me" documents stay additionally encrypted with the personal key in the backup too; after a restore, they can only be read with the owner's passkey, passphrase or recovery key.
* **iCloud Drive:** Apple offers no interface for servers. Tap "Download backup" on the iPhone and save the file to iCloud Drive in the Files app. To restore, select the file again.
* **OneDrive / Google Drive:** Set it up once (see "Setting up OneDrive" and "Setting up Google Drive" below), then use "Back up to all destinations now" or a schedule.
* **On the home network (SMB, SFTP, NFS):** see "Backup to the home network" below.
* **Schedule and retention per destination:** daily, weekly (day of the week) or monthly (day 1–28) at a set time, plus how many SlipSnap backups stay at the destination. Older ones are deleted after each run, other files never. "Copy in the data folder", stored in `/data/backups/auto`, has its own schedule. A daily schedule set earlier stays in effect until you change it for each destination.
* **Missed backups:** If the server was off at the set time or was restarted during the backup, SlipSnap runs the missed backup afterwards. If a destination cannot be reached, SlipSnap tries four times, one hour apart, and then once a day, at most ten times in total. After that, it continues at the next scheduled time.
* **Disk space:** A backup needs as much free space in the data folder as the database and receipts take up together, plus 1 GB. If space gets tight, SlipSnap deletes older copies in the data folder; the newest one always stays. If even that would not free enough space, no backup is created, and the backup page shows how much is missing. Copies at other destinations are not affected.
* **Receipt check:** With every backup, SlipSnap checks whether the database is intact and whether receipt files are missing or damaged. Affected receipts are listed on the backup page; for private receipts, only their number and the owner. As long as a receipt is damaged, up to three older backups that still contain it intact are kept in addition to the number you set. This also applies after a restore: the result of the check is stored in the backup, and known damage is reported again with the next backup. Thumbnails are not checked.
* **What should you do about a damaged receipt?** Capture the receipt again and permanently delete the old one, or restore an older backup. A backup always replaces all data; you cannot get individual receipts back from it.
* **Restore:** Replaces all data. An uploaded backup file may be up to 20 GB in size; twice the file size must be free in the data folder for this. Older backups can still be restored, but new backups cannot be restored with SlipSnap versions from before December 2026. The previous data is first moved to `/data/backups/pre-restore-<time>`, the old key to `/keys/master.key.pre-restore-<time>`. On a fresh installation, the setup screen offers "Restore a backup instead".

The redirect URI is shown in the app, e.g. `https://receipts.example.com:8443/api/backup/oauth/callback`. The callback goes through the browser, so the server does not have to be reachable from the internet.

### Setting up OneDrive

1. [portal.azure.com](https://portal.azure.com) → "App registrations" → "New registration".
2. Supported account types: "Any Entra ID Tenant + Personal Microsoft accounts". SlipSnap signs in through Microsoft's `/common` endpoint, which is not meant for "Personal accounts only".
3. Redirect URI: platform **Web**, address from the app.
4. "Certificates & secrets" → "New client secret" (copy the *Value*, not the ID).
5. "API permissions": Microsoft Graph, delegated: `Files.ReadWrite.AppFolder`, `User.Read`, `offline_access`.
6. Enter the Application (client) ID and the client secret in SlipSnap → "Connect to OneDrive". Backups are stored in the folder *Apps/<app name>*. The client secret expires (after 24 months at most) and must then be renewed.

### Setting up Google Drive

1. [console.cloud.google.com](https://console.cloud.google.com) → create a project → enable the "Google Drive API".
2. OAuth consent screen: user type "External", scope `…/auth/drive.file` (non-sensitive; SlipSnap only sees files it created itself).
3. **Set the publishing status to "In production".** With the status "Testing", access expires after 7 days.
4. "Credentials" → OAuth client ID, type **Web application**, with the redirect URI from the app under "Authorized redirect URIs".
5. Enter the client ID and client secret in SlipSnap → "Connect to Google Drive". Backups are stored in the folder *SlipSnap Backups*.


### Backup to the home network

* **SMB (Windows/NAS):** Server, share, user and password, optionally a subfolder. SMB 2/3 with NTLM.
* **SFTP:** Server, port, folder, user and password *or* private key (Ed25519, ECDSA, RSA, without a passphrase). The host key is remembered on the first connection (TOFU) and shown in the app; if it changes, SlipSnap aborts.
* **"Folder / NFS":** SlipSnap does not connect to NFS itself (the container would need root privileges for that). Instead, mount the NFS share in Unraid (plugin *Unassigned Devices* → "Add Remote SMB/NFS Share", which gives you e.g. `/mnt/remotes/NAS_backup`), use "Add another Path" in the container template to add the container path `/backup` with this host path, and enter `/backup` in SlipSnap. The folder must be writable for user 99:100.

After you save the settings, SlipSnap writes a test file, checks that it shows up at the destination and deletes it. Credentials are stored encrypted in the database. Transfers always go to a `.part` file first, which is then renamed.

## Text recognition

* After the upload, RapidOCR (PaddleOCR models via ONNX Runtime, included in the image, runs offline) recognizes the text in the background. If the merchant, date or amount is still missing after that, Tesseract (German + English) fills the gaps with several readings (with/without shadow correction). The best reading counts, the others fill in what it lacks, and the date is decided by majority. When you save, a photo is stored encrypted right away; rotating, straightening and cropping run in the background afterwards, before text recognition. The photo is cut to the edge of the paper, so that only the straightened receipt remains and nothing of the table. Where the paper is bent or torn, leftover table is painted over in the color of the paper. If the edge can't be recognized with certainty, the photo is only straightened. Cropping never cuts off recognized text (not even text in shadow). "Re-read" also straightens and crops photos stored earlier. If the server is restarted in between, processing continues as soon as someone opens the list, or, for "Only me" receipts, as soon as the owner does. PDFs with embedded text are read directly; scanned PDFs are recognized page by page. The recipient of the invoice is never taken as the merchant: lines below "Rechnungsadresse/Lieferadresse" (billing address/delivery address) and names of SlipSnap users are skipped; if the company name appears only in the logo image, the company line with the legal form (GmbH, KG, & Co. …) is used, including from the footer.
* Merchant, date, amount, currency, document type and line items are suggested from the text. Empty fields are filled in automatically, and your own entries stay unchanged; suggestions that differ can be applied in the detail view.
* **Date:** Photos (camera, gallery, share menu, iPhone shortcut) get the day they are saved, unless you enter a date yourself. The date read from the receipt, including the one from the QR code, is only a suggestion in the detail view: one tap applies it, e.g. for older receipts. PDFs and emails get the date in the document.
* **Amount:** The amount that counts is what you actually have to pay (after deposit, gift card and tip). With an early-payment discount, the full amount is kept, unless the reduced amount was already paid by card.
* **Foreign currencies** (CHF, CZK, HUF, USD, GBP and others) are recognized from the total line and are not converted. They are therefore missing from the euro totals. You can change the amount and currency in the detail view, e.g. to the euro amount that was charged.
* **Credit notes and returns** count as negative when it is certain: the receipt itself is titled "Gutschrift" (credit note), "Stornorechnung" (cancellation invoice) etc., or the minus sign is directly next to the total and the items, the payout or a "Storno" (cancellation) confirm it. When in doubt, the amount stays positive, e.g. for "Ihr Guthaben" (your credit balance) on an annual statement, and usually also for a screenshot of a transaction from a banking app. The ± button next to the amount flips the sign.
* **Deposit return slips** (type "Pfandbon"): The slip from the bottle return machine is money back, so its amount always counts as negative, whether it was recognized, typed in or set by choosing the type yourself. SlipSnap recognizes the slip by its heading ("Pfandbon", "Leergutbon" etc.) or when it lists nothing but returned empties that add up to the total. A purchase on which a deposit is charged or a slip is redeemed stays a normal receipt, because it shows payment, tax or other items. When in doubt, it stays a normal receipt, and you choose the type yourself. If you correct the type, the sign follows. Redeemed at the till, the deposit is already deducted from the total of that purchase. If you keep both receipts, turn off "Count in totals and statistics" for the slip, otherwise the deposit counts twice.
* **Invoices from the email text:** The merchant is the sender of the email. If someone in the family forwarded it, the content counts instead.
* **Re-evaluation:** When an update improves the recognition, SlipSnap re-evaluates stored receipts once, using the text already recognized. Fields you changed or cleared yourself and values from the AI stay as they are (only a deposit return slip gets its type and the minus sign); only "Re-read" fills in cleared values again (except the date of photos, which stays a suggestion).
* Like everything else, the recognized text is encrypted with the document key. The search also covers this text.
* Private documents can only be recognized while the owner is signed in (only then is the key in memory).

### AI recognition (optional)

In addition to the local text recognition, SlipSnap can send the receipt image to an AI model (vision LLM) from a free provider based in the EU. Turn it on under *Settings → Administration → AI recognition*; only administrators can do this, and it is off by default. No additional container and no local model is run for this.

* **Providers** (OpenAI-compatible chat completions interface, configurable order, several models per provider as fallback):
  * *OVHcloud AI Endpoints*: no account needed and free of charge, French provider; according to OVH, the data is not used for training. One OVH page describes the free mode as "worldwide (not EU)", so the place of processing is not clearly documented. Limit of 2 requests per minute per model; when the limit is reached (HTTP 429), the model is paused briefly and the next model or the next provider takes over. Preconfigured: `Qwen2.5-VL-72B-Instruct`, `qwen3-vl-30b-a3b`. The model IDs can be changed because the catalog changes.
  * *Mistral AI* (France): API key required (free "Experiment" plan or paid). You choose the model from the list that Mistral returns for your key (models with image understanding first). If Mistral answers with 402 (no credit, or the plan does not allow it), that model is skipped and the error is shown in the settings. Mistral does not reveal the remaining credit via the API (only in the Mistral Admin Panel under Billing → Credits). Instead, SlipSnap shows its own requests and tokens per month and model under "Usage". SlipSnap calls OCR models such as `mistral-ocr-latest` through Mistral's own OCR endpoint (`/v1/ocr`): the text comes as Markdown, the fields via a JSON schema (multiple pages are sent as a PDF).
  * *Custom provider*: any address with `/chat/completions`, key optional.
* **Process:** The OCR job first runs the local text and field recognition, as usual. Then the image (reduced to 1600 px, JPEG) is sent; the model returns merchant, date, amount, currency, document type, line items and the full text as JSON. The values are checked (date from 1990 to tomorrow, document type from the list; a negative sign only if the text of the receipt confirms it). Discounts are kept as negative line items. Valid AI values take precedence over the local recognition; the RKSV (Austrian cash register regulation) QR code, which is scanned last, takes precedence over both for the recognized date and amount. The AI text is appended to the recognized text after the line `[KI-Erkennung]`, so that the search benefits from it. The detail view then shows "AI: provider · model".
* **What is sent:** every format: photos directly, PDFs (scanned or with a text layer) as rendered pages, up to 4 pages. This applies when you capture a receipt and on every "Re-read". "Only me" receipts are only sent if "Also send “Only me” receipts" is turned on (off by default).
* **Privacy:** The receipt image leaves the server and goes to the chosen provider, whose privacy terms apply. API keys are stored encrypted in the database and are never returned to the browser. Images, responses and API keys are not logged. Besides the recognized values and text, which are encrypted with the receipt, SlipSnap stores the provider, the model, the fields taken from the AI and the time, plus the number of requests and tokens per month and model.
* **Errors:** If no provider answers (limit, timeout after 60 s, error), the result of the local recognition stands. "Test connection" sends a small test image ("TESTBON 12,34 EUR") to every model of the providers that are turned on and shows the result and response time.

## Updates

* Every merge to `main` is tested and published as a new version: `2.0`, `2.1`, `2.2` and so on. The image `ghcr.io/rensda/slipsnap` gets the number as a tag, plus `latest` and `sha-…`. The app shows the number and the build date at the bottom of the settings.
* The number counts up by itself (`.github/version.sh`). For a bigger step, change the file `VERSION`, e.g. to `3.0`; counting continues from there.
* The current version is rebuilt every day with security updates. The number stays the same, the build date changes. Older versions are no longer rebuilt.
* On Unraid, under *Docker*: "Check for Updates" → "Update". An open app loads the new version by itself after the next sign-in, once no receipt is left unsaved.
* Database changes run automatically at startup. Before that, a copy is created under `/data/backups/pre-migration-…`.
* If you want to pin a specific version, enter e.g. `2.0` instead of `latest` in the template. An older version does not undo database changes made by a newer one. If there were any in between, the matching copy from `/data/backups/pre-migration-…` is needed as well; receipts added since then are missing in it.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q
```

The user interface is also tested in real browsers. GitHub Actions does this in Safari on macOS, Firefox, Edge and Chrome on every change. To run it locally, name the browsers you have:

```sh
SLIPSNAP_BROWSERS=firefox,chrome python -m pytest -q tests/test_browsers.py
```

Start locally (self-signed certificate, passkeys work with `localhost`):

```sh
SLIPSNAP_DATA_DIR=./data SLIPSNAP_MASTER_KEY_FILE=./keys/master.key \
SLIPSNAP_TLS_CERT=./certs/fullchain.pem SLIPSNAP_TLS_KEY=./certs/privkey.pem \
SLIPSNAP_RP_ID=localhost SLIPSNAP_ORIGIN=https://localhost:8443 python -m app.server
```

New database changes are added as `app/migrations/000N_name.sql`.

### Configuration

| Variable | Default | Meaning |
|---|---|---|
| `SLIPSNAP_RP_ID` | `localhost` | Hostname for passkeys |
| `SLIPSNAP_ORIGIN` | `https://localhost:8443` | Address exactly as in the browser |
| `SLIPSNAP_DATA_DIR` | `/data` | Database and files |
| `SLIPSNAP_MASTER_KEY_FILE` | `/keys/master.key` | Master key (generated on first start) |
| `SLIPSNAP_TLS` | `on` | `off` if a reverse proxy handles HTTPS |
| `SLIPSNAP_TLS_CERT` / `SLIPSNAP_TLS_KEY` | `/certs/fullchain.pem` / `/certs/privkey.pem` | Certificate |
| `SLIPSNAP_PORT` | `8443` | Port in the container |
| `SLIPSNAP_MAX_UPLOAD_MB` | `25` | Maximum file size |
| `SLIPSNAP_SESSION_DAYS` | `30` | How long a sign-in lasts |

Note: Sessions are kept in memory only. After a container update, you sign in again once with your passkey.
