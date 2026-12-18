# sql-pasuyo

`sql-pasuyo` turns Teamwork task links into SQL request text for COMREC. The macOS app lets you
preview and copy each request, then optionally publish it as a GitHub issue.

It reads the Teamwork task, determines whether the request is a reload, replace-blob, rename, or delete operation, fills the matching local template, adds the appropriate tags to the Teamwork task, and creates one issue in the configured GitHub repository.

The script does not execute SQL, run shell commands, or create a pull request. For rename requests,
it performs one read-only Oracle `SELECT` to determine the existing file type before rendering the
GitHub issue.

## Install the macOS Menu Bar App and Widget

SQL Pasuyo runs on macOS 14 or later. Open the workspace from the app, the menu bar icon, or the
optional desktop or Notification Center widget.

### Requirements

- Keep this repository in a stable location on the Mac. The installed app runs `auto.py` and
  `.venv/bin/python` from this checkout, so do not move or delete the folder after installation.
- Install full Xcode and open it once to complete setup. Xcode itself must be installed manually.
- If Python 3 is missing, the installer can install it using Homebrew.

### Build and install

In Finder, double-click **Install SQL Pasuyo.command** in the repository folder. A Terminal
window will prepare `.venv`, install `requirements.txt`, build the
app, place it in `~/Applications/SQLPasuyo.app`, and open it. Leave the Terminal window open
until it reports that installation finished.

You can also run the installer from Terminal:

```bash
./install-macos-app.sh
```

To update after changing app code, choose **Quit SQL Pasuyo** from the menu bar, then double-click
the same `.command` file again. For distribution
to other Macs, the app and extension need Developer ID signing and notarization.

### Generate and publish requests

1. Open **Credentials**, select **API key** or **OAuth token**, and enter your Teamwork credential.
   Enter a GitHub token if you intend to publish issues. Choose **Save credentials** to store them
   in macOS Keychain.
2. The workspace opens with the cursor in the link form. Paste one or more Objectbright Teamwork
   task URLs separated by spaces or new lines, then choose **Generate previews** or press
   **Command–Return**. **Automatic** chooses a template from each task's description and fields.
   Choosing another **Operation** applies it to the whole batch. Repeated task links are processed
   once. After successful generation, use **Edit links** to reopen the form.
3. A single task uses the full editor width. For a batch, use the **Tasks** sidebar to switch
   between drafts and check each task's status. Edit **Request text** or **GitHub issue body**.
   **Copy request** copies your current request text. Request edits update the GitHub body until
   you edit that body directly. **Custom body** marks those edits, and **Rebuild from request**
   replaces them with a body generated from the current request.
4. Open **Review comments** to see candidate file IDs grouped under their source comments. You can
   copy one ID or the whole group, then paste the IDs you choose into the request.
5. Choose **Create GitHub issue** in the footer to publish the exact text in the GitHub body
   editor and apply the Teamwork tags. A blank body disables publishing. Use **Copy issue link**
   or **Open created issue** after publishing. The footer also shows any tagging error.
   If issue creation cannot be confirmed, check GitHub for an existing issue before retrying.

Closing the workspace clears links and drafts. Minimizing it or switching apps keeps them.
Publishing already underway can finish after closing the window. Generate a preview for the same
task to see its publish result during the current app session. A deep link carrying a task URL
opens a fresh, prefilled form.

Use **Template documentation** to see the supported templates and their placeholders. The app reads
Oracle and Qwen settings from the checkout's `.env`. AIMSPRD lookups that use Thick mode still
require [Oracle Instant Client](#oracle-instant-client-requirement).

### Add the widget

After installing and opening the app, right-click the desktop and choose **Edit Widgets**, or open
**Edit Widgets** in Notification Center. Search for **SQL Pasuyo** and add a small or medium widget.
Click it to open the workspace. The workspace header and **Open SQL Pasuyo** menu item show
**⌥⌘P** (Option–Command–P). Use it from any app while SQL Pasuyo is running in the menu bar,
even if the workspace window is closed. The **Generate previews** button shows **⌘↩**.

## How To Use It

### 1. Install dependencies

From the project directory:

```bash
cd /Users/{your_folder}/Codes/sql-pasuyo
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

If `.venv` already exists, only the install command is needed.

### 2. Configure credentials

Create `.env` in the project directory:

```dotenv
# GitHub issue destination
GITHUB_TOKEN=your_github_token # REQUIRED
GITHUB_OWNER=objectbrightph
GITHUB_REPO=sql-requests
GITHUB_LABEL=sql-request

# Teamwork authentication: use either API key or OAuth access token
TW_API_KEY=your_teamwork_api_key # REQUIRED
# TW_ACCESS_TOKEN=your_teamwork_access_token

# Optional AI task classification
# QWEN_API_KEY=your_qwen_api_key
# QWEN_API_BASE=
# QWEN_MODEL=

# Read-only Oracle lookups for delete mode, rename filenames, and AI-adapter reloads
DB_CONNECTION=oracle
DB_DATABASE=database
DB_HOST=dbhost
DB_PASSWORD=dbpassword
DB_PORT=dbport
DB_USERNAME=dbuser
# Required for the older AIMSPRD server; use the directory containing libclntsh.dylib.
DB_ORACLE_CLIENT_LIB=/path/to/instantclient
```

Required values:

| Variable | Required | Purpose |
| --- | --- | --- |
| `GITHUB_TOKEN` | Yes | Allows the script to create GitHub issues. |
| `TW_API_KEY` or `TW_ACCESS_TOKEN` | Yes | Allows the script to read and tag the Teamwork task. |
| `GITHUB_OWNER` | No | GitHub owner. Defaults to `objectbrightph`. |
| `GITHUB_REPO` | No | GitHub repository. Defaults to `sql-requests`. |
| `GITHUB_LABEL` | No | Issue label. Defaults to `sql-request`. |
| `QWEN_API_KEY` | No | Enables Qwen classification. Without it, local rules are used. |
| `DB_CONNECTION` | Rename, delete, or reload | Must be `oracle` when a rename, delete, or reload is processed. |
| `DB_DATABASE` | Rename, delete, or reload | Oracle service name, such as `database`. |
| `DB_HOST` | Rename, delete, or reload | Oracle database host. |
| `DB_PASSWORD` | Rename, delete, or reload | Oracle read-only lookup password. |
| `DB_PORT` | Rename, delete, or reload | Oracle listener port, normally `1521`. |
| `DB_USERNAME` | Rename, delete, or reload | Oracle lookup username. |
| `DB_ORACLE_CLIENT_LIB` | Rename, delete, or reload | Directory containing the Oracle Instant Client libraries, such as `libclntsh.dylib`. Required for the older AIMSPRD server. |

Keep `.env` private. Never commit API keys or tokens.

### 3. Prepare the Teamwork task

For reload, rename, and ordinary delete requests, the Teamwork task title or
description should include:

- Feed ID, for example `Feed ID: 396` or `Feed 396`
- Adapter ID, for example `Adapter ID: 396`
- File ID, for example `File ID: 2756788`, `File (2756788)`, `File 2756788`, `blob for 2756788`, or a line such as `2780005 - 09/23/2026`
- Replace-blob requests can use plural wording and dated file-ID lines, for example:

  ```text
  Please replace blobs - Check Status
  2813962 - 11/13/2026
  &
  2813964 - 10/30/2026
  ```

For a rename request, include both filenames:

```text
From: OLD_FILENAME
To: NEW_FILENAME
```

For multiple file-specific renames, the file IDs can be listed first and each
rename can be written on its own line:

```text
Please update file names for 2786408, 2786409

from CGI_UL800400_08262026 to UTA_UL800400_08262026
from CGI_UL800400_09262026 to UTA_UL800400_09262026
```

The pairs are matched in order with the file IDs. The generated issue contains
one SQL template block with one rename update for each file ID. A single
`from ... to ...` pair can still be used for one or more file IDs, as in the
legacy format.

For multiple pairs, the CLI summary prints all destination filenames under
`Rename destinations`.

Markdown-escaped filename punctuation, such as `CGI\_UL800400...`, is also
accepted when the task description comes from Teamwork.

The description can also use natural-language filename changes:

```text
Update filename from OLD_FILENAME to NEW_FILENAME
```

For example, this Teamwork description is supported:

```text
Please update file name for 2798217 from CO66__10182026_10242026 to CO66_10182026_10242026.
```

Numeric parts of filenames are not treated as additional file IDs:

```text
Please update file name for 2796898 from 634263_10232026 to 1034043_10232026. Was entered incorrectly.
```

The phrases `update file name`, `update filename`, `from OLD_FILENAME to NEW_FILENAME`,
and their equivalent title forms trigger rename classification. The script looks up the existing
filename in `carrier_file_workflow` using each extracted file ID, reads its `filename` column,
and appends/replaces that extension on the requested destination, for example `NEW_FILENAME.xlsx`.
The database lookup uses only `SELECT filename ... WHERE fileid = :fileid`; it does not update,
delete, commit, or otherwise modify the production database.

For CCS duplicate-removal requests, include `CCS`, a delete/remove instruction,
and the target file ID. Feed ID and Adapter ID are not required. If the request
names a duplicate reference, the ID after `duplicate of` is not included in the
generated SQL:

```text
Protective CCS - Remove Duplicate - req by Jenna 10302026

Please remove ID 2784761 as this is a duplicate of 2785166
```

This renders the CCS cleanup statements from `template/ccs_delete.txt` for
`2784761` only.

### Oracle Instant Client requirement

The AIMSPRD Oracle server is an older version that cannot be accessed by
`python-oracledb` Thin mode. Install the Oracle Instant Client for macOS, then set
the directory containing `libclntsh.dylib` in `.env`:

```dotenv
DB_ORACLE_CLIENT_LIB=/path/to/instantclient
```

The script initializes `python-oracledb` Thick mode before the read-only lookup.
It stops with a configuration error if the client libraries cannot be loaded.

The script also reads `feedId`, `adapterId`, and `fileIds` when those values are present in the Teamwork API response.
Before creating the issue, it prints the detail table derived from the adapter ID directly below the extracted File IDs.
Adapters below 600 use `ecs_detail_type<adapterId>`; adapters 600 and above use
`eps_detail_type<adapterId>`.

For reload requests, the script also performs a read-only lookup in
`carrier_feed_control` using the extracted feed ID. It examines Python
commandlines such as `python :5foldername/AI_script.py`; when the script
basename contains `AI_`, the file IDs are treated as AI adapters and the
request uses `template/ai_reload.txt`. Other reloads continue to use
`template/reload.txt`. If no matching AI commandline is found, the standard
reload template is used.

### 4. Submit the Teamwork link

Use the executable `paste-tw` to submit the Teamwork task link. From Finder, drag the
Teamwork task link onto `paste-tw` inside
the `sql-pasuyo` folder. macOS may pass the dropped link as a `.webloc` file;
the launcher reads its URL automatically.

You can also double-click `paste-tw`, then paste the Teamwork link when prompted. After
each process finishes, the launcher prompts for another link in the same
Terminal session:

```text
Paste Teamwork task link (Ctrl-D to quit): https://objectbright.teamwork.com/app/tasks/27255838
Issue created: https://github.com/objectbrightph/sql-requests/issues/123

Paste Teamwork task link (Ctrl-D to quit):
```

Press `Ctrl-D` at the prompt to close the session. Command-line launches with
an explicit URL still run once and exit.

From a terminal, run `paste-tw` with the Teamwork task URL:

```bash
./paste-tw \
  "https://objectbright.teamwork.com/app/tasks/27255838"
```

### Force an operation

When the requested operation is already known, use one of these mutually exclusive
flags instead of letting the script classify the Teamwork task:

- `--reload`
- `--delete`
- `--reload-delete`
- `--rename`
- `--replace-blob`

The generic form, `--operation OPERATION`, accepts the same operation names. For
example, `--operation reload` is equivalent to `--reload`.

Examples:

```bash
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --reload
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --delete
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --reload-delete
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --rename
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --replace-blob
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --reload --fileid 2756788
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --replace-blob --fileid 2756788
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --reload --2756788
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" --replace-blob --2756788

# Override IDs when the Teamwork task does not contain them
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" \
  --feed 396 --adapter 396 --fileid 2756788 --replace-blob
./paste-tw "https://objectbright.teamwork.com/app/tasks/27261684" \
  --feed396 --adapter396 --2756788 --replace-blob
```

### Force operation descriptions

- **`--reload`** — Forces a reload/reprocess request and uses the normal reload
  template. Use `--fileid FILE_ID` or the `--FILE_ID` shorthand when the file ID
  should be supplied explicitly; an explicit file ID replaces IDs extracted from
  the Teamwork task.
- **`--replace-blob`** — Forces a blob replacement while using the reload
  template. It marks the request as `For Reload / BLOB Update` and adds the
  `BLOB Update` Teamwork tag. File ID overrides work the same way as for
  `--reload`.
- **`--delete`** — Forces a delete request. The command automatically selects
  delete template mode `1` or `2` from the read-only Oracle table lookup. For
  wording such as
  `Please delete 2786163, duplicate of 2598103` or
  `Please remove File ID 2626527, as this is a duplicate of 2613285`, only the
  requested ID is included in the delete SQL; the ID after `duplicate of` is
  treated as a reference.
  Multiple targets are also supported when the description separates them from
  their references, for example `Please remove files 2730444 & 2676532. Those
  files are duplicates of 2669779 & 2724562`; only `2730444` and `2676532` are
  included in the delete SQL.
- **`--rename`** — Forces a filename-change request. The Teamwork task must still
  provide the source and destination filenames, and rename processing still uses
  the read-only Oracle filename lookup.
- **`--reload-delete`** — Forces a combined request with separate reload and
  delete file ID lists. Use `Reload File IDs: ...` and `Delete File IDs: ...` in
  the task. This mode creates one GitHub issue with separate SQL sections and
  does not support `--fileid`.

`--feed FEED_ID` and `--adapter ADAPTER_ID` override the corresponding values
extracted from the Teamwork task; `--feedid` and `--adapterid` are aliases.
Compact forms such as `--feed396`, `--adapter396`, and `--2756788` are also
supported. Feed and adapter overrides can be used with any operation, but a file
override still requires `--reload` or `--replace-blob`.

If no operation flag is provided, the script fetches and analyzes the Teamwork
task using Qwen when configured, or local rules otherwise:

```bash
./paste-tw \
  "https://objectbright.teamwork.com/app/tasks/27261684"
```

The same flags can be passed through `paste-tw` when launching from a terminal. A
dropped `.webloc` contains only the link, so it follows the analysis path unless an
operation flag is added to the launcher command.

For reload, replace-blob, delete, and rename requests, the script adds the
`SQL Request` tag to the Teamwork task. Replace-blob requests (selected with
`--replace-blob` or identified from `replace blob`/`replace blobs` wording) also receive the
`BLOB Update` tag. Existing Teamwork tags are preserved. Tagging happens before
the GitHub issue is created.

When using the interactive prompt, enter the link and optional flag as separate
space-delimited arguments:

```text
Paste Teamwork task link (Ctrl-D to quit): https://objectbright.teamwork.com/app/tasks/27261684 --reload
```

Both commands run the same Teamwork-to-GitHub process.

The URL must contain a numeric task ID in the `/tasks/<id>` path.

For a normal delete request, the command automatically queries
`ecs_header.Detail_table`, then checks whether `<Detail_table>_DELETED` exists.
It uses the INSERT template when that table exists and the CREATE template
otherwise. If the file is absent from `ecs_header`, it checks
`carrier_file_workflow.processstatus`. A status containing `CHECK` uses the
CHECK workflow template, which deletes only the `carrier_file_workflow` row.
It first backs up that row in `carrier_file_workflow_deleted`. The template
does not reference `ecs_header` or a detail table. The lookup is read-only, so
no delete or backup SQL is executed by `auto.py`.

### Combined reload and delete requests

A single task can request both operations for different files:

```text
Feed ID: 652
Adapter ID: 652
Please reload File ID 2686743.
Please remove File IDs 2038976, 2038977, 2038975.
```

Run `paste-tw` normally; combined requests are detected locally, even when Qwen
is configured. The script creates **one GitHub issue**, with a reload section
for `2686743` and a delete section for `2038976,2038977,2038975`. Delete mode
is selected automatically from the delete file IDs, while the reload section
still uses the read-only AI-adapter lookup and the appropriate reload template.

Each operation has its own heading and fenced `sql` code block, so reload and
delete instructions are displayed separately rather than inside one shared
block. Single-operation requests retain one `sql` code block.

To explicitly select combined handling, use:

```bash
./paste-tw "https://objectbright.teamwork.com/app/tasks/27311849" --reload-delete
```

`--operation reload-delete` is equivalent. List file IDs after each action,
using `Reload File IDs: ...` and `Delete File IDs: ...` headers or sentences
like the example above. Each section supports the same file ID formats as a
single-operation task. The script stops if a section has no file IDs, any ID
cannot be assigned to an action, or the same ID appears in both groups.
`--fileid` is not supported for combined requests. The usual `SQL Request`
tag is added once; a combined replace-blob/delete request also gets `BLOB Update`.

### 5. Open the created GitHub issue

When successful, the command prints the created issue URL:

```text
Issue created: https://github.com/objectbrightph/sql-requests/issues/123
```

## Teamwork Link To GitHub Issue Flow

```text
Paste Teamwork task link into paste-tw
                 |
                 v
Extract numeric Teamwork task ID
                 |
                 v
Authenticate with Teamwork API
                 |
                 v
Fetch task title and description
                 |
                 v
Extract feed ID, adapter ID, file IDs, and rename filenames
                 |
                 v
Use explicit operation flag, or analyze task: reload, replace-blob, rename, or delete
                 |
                  +--> delete: inspect detail table and select CREATE or INSERT
                 |
                 v
For reload: inspect carrier_feed_control commandline for an AI_ Python script
                 |
                 v
Load and fill operation template from template/
                 |
                 v
Add Teamwork tags: SQL Request, and BLOB Update for replace-blob
                 |
                 v
Insert rendered request into sql_request.txt
                 |
                 v
Create GitHub issue with Teamwork title, link, SQL, and label
                 |
                 v
Print GitHub issue URL
```

### 1. Parse the Teamwork link

`auto.py` extracts the numeric task ID from the link. It rejects links that do not contain a task ID.

### 2. Fetch the task

`tw_auth.py` authenticates with Teamwork and fetches:

```text
GET https://objectbright.teamwork.com/projects/api/v3/tasks/<task_id>.json
```

The script supports Teamwork API-key authentication with `TW_API_KEY` and OAuth bearer authentication with `TW_ACCESS_TOKEN`.

### 3. Extract task data

The title and description are normalized, then the script extracts values from
the task API fields, matching custom fields, and task text. If either ID is
not present in the main task response, `auto.py` also reads the task's
Teamwork custom-field endpoint so custom-field values with names such as
`Feed ID` and `Adapter ID` can be matched.

| Value | Supported examples |
| --- | --- |
| Feed ID | API `feedId`, a custom field named `Feed ID`, `Feed ID: 396`, or `Feed 396` |
| Adapter ID | API `adapterId`, a custom field named `Adapter ID`, or `Adapter ID: 396` |
| File ID | `File ID: 2756788`, `FileID 2756788`, `File #2756788`, `File (2756788)`, `File 2756788`, `blob for 2756788`, `for 2756788`, `2780005 - 09/23/2026`, `Please check files: 123213 1232131 81293 123123`, `Please check files: 123213, 1232131`, or a reload list after `following file id due to Error status.` |
| Rename source | `From: OLD_FILENAME`, or `from OLD_FILENAME to NEW_FILENAME` |
| Rename destination | `To: NEW_FILENAME`, or `from OLD_FILENAME to NEW_FILENAME` |

The script stops before creating the issue if feed ID, adapter ID, file ID, or
title is missing for operations that require them. CCS delete requests require
only a file ID and title. Rename operations also require a destination filename
and the Oracle read-only filename lookup settings.

Reload requests may also contain a bare list of file IDs, with one numeric ID
per line, after the error-status sentence. For example, the IDs in
`Please reload the following file id due to Error status.\n2781420\n2781675`
are extracted as two file IDs.
Requests beginning with `check files` may list multiple IDs separated by
spaces or commas; both separators are supported.

### 4. Classify the operation

An explicit operation flag takes priority over task analysis. Supported flags
are `--reload`, `--delete`, `--rename`, and `--replace-blob`; the last one uses
the reload template for replacing a blob. If no flag is supplied, the script
analyzes the fetched Teamwork title and description.

Combined reload/delete requests are handled locally first so Qwen cannot collapse
them into one operation or combine their file IDs. For other requests, if
`QWEN_API_KEY` is configured, Qwen classifies the task. Qwen must return one of:

- `reload` for replacing or reprocessing a blob
- `rename` for changing a filename
- `delete` for removing data
- `ccs-delete` for CCS duplicate removal; this is selected locally and is not sent to Qwen

Without Qwen, local deterministic rules classify the title and description. Unmatched requests default to `reload`.

Qwen does not generate SQL. It only selects the operation and, for a rename, returns the destination filename.

### 5. Render the request template

Operation templates are stored in `template/`:

| Operation | Template |
| --- | --- |
| Reload | `template/reload.txt` |
| AI adapter reload | `template/ai_reload.txt` when `carrier_feed_control.commandline` contains a Python script with `AI_` in its basename |
| Rename | `template/rename.txt` |
| Delete mode 1 | `template/delete1.txt` |
| Delete mode 2 | `template/delete2.txt` |
| Delete CHECK workflow file | `template/delete_check.txt` when the file is absent from `ecs_header` and its workflow status contains `CHECK` |
| CCS delete | `template/ccs_delete.txt` |

The selected template is filled with:

| Placeholder | Value |
| --- | --- |
| `{feed_id}` | Extracted Teamwork feed ID |
| `{adapter_id}` | Extracted Teamwork adapter ID |
| `{fileids}` | File IDs joined with commas |
| `{filename}` | Rename destination filename with the file type from Oracle |

Plain reload requests use `Request Details: For Reload`. `--replace-blob`
requests use `Request Details: For Reload / BLOB Update`.

Reload classification requires the read-only Oracle lookup described above so
that AI adapter reloads can be distinguished. The lookup
uses the feed ID, selects Python commandlines from `carrier_feed_control`, and
does not update, delete, commit, or otherwise modify the production database.

The templates contain the SQL and any required shell commands or verification queries. Those instructions are included as text in the GitHub issue; they are not executed by `auto.py`.

### 6. Build the GitHub issue body

`sql_request.txt` is the outer GitHub issue template. It remains in the project root and contains the project, Teamwork, database, schema, and SQL sections.

The script replaces:

- `{teamwork_link}` with the original Teamwork URL
- `{the sql generated from python script}` with the selected, filled operation template

The GitHub issue title is the exact Teamwork task title.

### 7. Create the issue

The script sends one request to:

```text
POST https://api.github.com/repos/<GITHUB_OWNER>/<GITHUB_REPO>/issues
```

The request includes:

```json
{
  "title": "Teamwork task title",
  "body": "Rendered sql_request.txt content",
  "labels": ["sql-request"]
}
```

The label comes from `GITHUB_LABEL`.

Before creating the issue, the script adds Teamwork tags through:

```text
PUT https://objectbright.teamwork.com/tasks/<task_id>/tags.json
```

Each tag is added without replacing existing tags. All supported operations add
`SQL Request`; replace-blob requests additionally add `BLOB Update`.

## OAuth Setup

API-key authentication is simplest. If OAuth is required:

1. Configure the Teamwork app client ID, client secret, and registered redirect URI.
2. Complete the Teamwork authorization flow and obtain the one-time authorization code.
3. Set `TW_CLIENT_ID`, `TW_CLIENT_SECRET`, `TW_AUTH_CODE`, and `TW_REDIRECT_URI` in `.env`.
4. Run `tw_auth.py` once to exchange the code for an access token.
5. Store the returned token as `TW_ACCESS_TOKEN` and remove `TW_AUTH_CODE`.

## Troubleshooting

### Teamwork authentication error

Confirm that `.env` contains either:

```dotenv
TW_API_KEY=your_teamwork_api_key
```

or:

```dotenv
TW_ACCESS_TOKEN=your_teamwork_access_token
```

### Missing task data

Add feed, adapter, and file IDs to the Teamwork title or description. Rename requests also need a `To:` filename.

### Delete mode lookup error

Delete mode is selected automatically from `ecs_header.Detail_table` and the
corresponding `<Detail_table>_DELETED` table. If the file is not in
`ecs_header`, SQL Pasuyo checks `carrier_file_workflow.processstatus` and uses
the CHECK workflow template when the status contains `CHECK`. Check the
read-only Oracle settings in `.env`, including `DB_ORACLE_CLIENT_LIB` when
Thick mode is required.

### GitHub API error

Check that:

- `GITHUB_TOKEN` is valid and can create issues.
- `GITHUB_OWNER` and `GITHUB_REPO` identify the correct repository.
- The configured `GITHUB_LABEL` is available in that repository.

### Python dependency error

Use the project virtual environment directly:

```bash
.venv/bin/python -m pip install -r requirements.txt
./paste-tw "<teamwork-task-link>"
```
