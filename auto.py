"""Turn a Teamwork task into a GitHub SQL-request issue."""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

from requests.exceptions import RequestException

from tw_auth import QWEN_API_KEY, qwen_chat, teamwork_add_tag, teamwork_get

BASE_DIR = Path(__file__).parent
TEMPLATE_DIR = BASE_DIR / "template"
GITHUB_API = "https://api.github.com"
GITHUB_OWNER = os.getenv("GITHUB_OWNER", "objectbrightph")
GITHUB_REPO = os.getenv("GITHUB_REPO", "sql-requests")
SQL_REQUEST_TAG = "SQL Request"
BLOB_UPDATE_TAG = "BLOB Update"


def detail_table_name(adapter_id: str) -> str:
    """Return the detail table name for an adapter ID."""
    adapter_number = int(adapter_id)
    if adapter_number >= 600:
        return f"eps_detail_type{adapter_number}"
    return f"ecs_detail_type{adapter_number}"


def normalize_compact_arguments(arguments: list[str]) -> list[str]:
    """Expand compact ID flags before argparse processes the command line.

    The launcher has historically documented ``--2756788`` as a shorthand for
    ``--fileid 2756788``. The same compact form is useful when forcing the IDs
    needed by a task, for example ``--feed396`` and ``--adapter396``.
    """
    normalized = []
    for argument in arguments:
        match = re.fullmatch(r"--(feed|feedid|adapter|adapterid)(\d+)", argument, re.IGNORECASE)
        if match:
            option = "--feed" if match.group(1).lower().startswith("feed") else "--adapter"
            normalized.extend((option, match.group(2)))
            continue

        match = re.fullmatch(r"--(\d+)", argument)
        if match:
            normalized.extend(("--fileid", match.group(1)))
            continue

        normalized.append(argument)
    return normalized


class TaskTextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def parse_teamwork_link(link: str) -> dict[str, str]:
    path_parts = urllib.parse.urlsplit(link).path.split("/")
    task_id = next(
        (
            path_parts[index + 1]
            for index, part in enumerate(path_parts[:-1])
            if part == "tasks" and path_parts[index + 1].isdigit()
        ),
        "",
    )
    if not task_id:
        raise ValueError("Could not extract a task ID from the Teamwork URL")
    return {"task_id": task_id, "link": link}


def text_value(value) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        value = json.dumps(value)
    parser = TaskTextParser()
    parser.feed(value)
    parser.close()
    return " ".join(html.unescape(" ".join(parser.parts)).split())


def first_value(data: dict, *keys):
    for key in keys:
        value = data.get(key)
        if value not in (None, "", []):
            return value
    return None


def text_tokens(text: str) -> list[str]:
    tokens = []
    word = []
    for char in text:
        if char.isalnum() or char == "_":
            word.append(char)
        else:
            if word:
                tokens.append("".join(word))
                word = []
            if not char.isspace():
                tokens.append(char)
    if word:
        tokens.append("".join(word))
    return tokens


def numeric_after(tokens: list[str], index: int, *, allow_id: bool = False, allow_for: bool = False) -> str:
    index += 1
    if allow_id and index < len(tokens) and tokens[index].lower() == "id":
        index += 1
    if allow_for and index < len(tokens) and tokens[index].lower() == "for":
        index += 1
    while index < len(tokens) and tokens[index] in {":", "#", "-", "("}:
        index += 1
    return tokens[index] if index < len(tokens) and tokens[index].isdigit() else ""


def filename_after(text: str, label: str) -> str:
    parts = text.split()
    for index, part in enumerate(parts):
        prefix, separator, value = part.partition(":")
        if separator and prefix.lower() == label:
            if not value and index + 1 < len(parts):
                value = parts[index + 1]
            value = value.lstrip("\"'")
            filename = []
            for char in value:
                if not (char.isalnum() or char in "_.-"):
                    break
                filename.append(char)
            return "".join(filename).rstrip(".,;:!?)]}")
    return ""


def filename_pairs(text: str) -> list[tuple[str, str]]:
    """Extract ordered filename changes from inline or labelled requests."""
    pairs = []
    # Teamwork descriptions may preserve Markdown escapes such as ``\_``.
    # They are presentation escapes, not part of the production filename.
    text = re.sub(r"\\([_.-])", r"\1", text)
    inline_pattern = re.compile(
        r"\bfrom\s*:?\s*([A-Za-z0-9_.-]+)\s+to\s*:?\s*([A-Za-z0-9_.-]+)",
        re.IGNORECASE,
    )
    for match in inline_pattern.finditer(text):
        pairs.append((match.group(1), match.group(2).rstrip(".,;:!?)]}")))

    if pairs:
        return list(dict.fromkeys(pairs))

    source = filename_after(text, "from")
    destination = filename_after(text, "to")
    return [(source, destination)] if source and destination else []


def is_replace_blob_request(text: str) -> bool:
    """Return whether text asks to replace one or more blobs."""
    return bool(re.search(r"\breplace[\s-]+blobs?\b", text, re.IGNORECASE))


FILE_ID_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_.-])(\d{7})"
    r"(?=$|[\s,;:&!?()\[\]{}\"']|\.(?=\s|$))"
)


def extract_task(task_id: str, payload: dict) -> dict:
    data = payload.get("task", payload)
    if not isinstance(data, dict):
        raise RuntimeError("Teamwork task response did not contain a task")

    title = text_value(first_value(data, "name", "title"))
    description = text_value(first_value(data, "description", "content", "body"))
    source_text = f"{title}\n{description}"

    feed_id = first_value(data, "feedId", "feedID")
    adapter_id = first_value(data, "adapterId", "adapterID")

    raw_file_ids = first_value(data, "fileIds", "fileIDs") or []
    if isinstance(raw_file_ids, (str, int)):
        raw_file_ids = [raw_file_ids]
    file_ids = [str(value) for value in raw_file_ids if value]
    text_explicit_file_ids = set()
    tokens = text_tokens(source_text)
    for index, token in enumerate(tokens):
        label = token.lower()
        if label in {"feed", "feedid"}:
            feed_id = numeric_after(tokens, index, allow_id=label == "feed") or feed_id
        elif label in {"adapter", "adapterid"}:
            adapter_id = numeric_after(tokens, index, allow_id=label == "adapter") or adapter_id
        elif label in {"file", "fileid"}:
            file_id = numeric_after(tokens, index, allow_id=label == "file")
            if file_id:
                file_ids.append(file_id)
                text_explicit_file_ids.add(file_id)
        elif label == "blob":
            file_id = numeric_after(tokens, index, allow_for=True)
            if file_id:
                file_ids.append(file_id)
                text_explicit_file_ids.add(file_id)
        elif label == "for":
            file_id = numeric_after(tokens, index)
            if file_id:
                file_ids.append(file_id)
                text_explicit_file_ids.add(file_id)
        if token.isdigit() and len(tokens) >= index + 7:
            separator, month, slash1, day, slash2, year = tokens[index + 1:index + 7]
            if (
                (separator, slash1, slash2) == ("-", "/", "/")
                and month.isdigit() and day.isdigit() and year.isdigit()
                and 1 <= len(month) <= 2 and 1 <= len(day) <= 2 and len(year) == 4
            ):
                file_ids.append(token)
                text_explicit_file_ids.add(token)

    # Fallback: scan the entire source text for any standalone 7-digit numbers
    # that haven't already been captured, treating them as file IDs.
    for match in FILE_ID_PATTERN.finditer(source_text):
        candidate = match.group(1)
        if candidate not in file_ids:
            file_ids.append(candidate)

    rename_pairs = filename_pairs(source_text)
    filename_component_ids = {
        component
        for filename in (*[pair[0] for pair in rename_pairs], *[pair[1] for pair in rename_pairs])
        for component in re.findall(r"(?<!\d)(\d{7})(?!\d)", filename)
    }
    file_ids = [
        file_id
        for file_id in file_ids
        if file_id not in filename_component_ids or file_id in text_explicit_file_ids
    ]
    return {
        "task_id": task_id,
        "title": title,
        "description": description,
        "feed_id": str(feed_id) if feed_id else "",
        "adapter_id": str(adapter_id) if adapter_id else "",
        "file_ids": list(dict.fromkeys(file_ids)),
        "rename_from": rename_pairs[0][0] if rename_pairs else "",
        "rename_to": rename_pairs[0][1] if rename_pairs else "",
        "rename_pairs": rename_pairs,
    }


def fetch_task(task_id: str) -> dict:
    """Fetch task data directly through the Teamwork API, without browser login."""
    payload = teamwork_get(f"/projects/api/v3/tasks/{task_id}.json")
    task = extract_task(task_id, payload)
    if task["feed_id"] and task["adapter_id"]:
        return task

    # Teamwork's task endpoint may return custom-field values only as IDs. The
    # task custom-fields endpoint can include the field names, allowing us to
    # distinguish the Feed ID and Adapter ID values.
    custom_fields_payload = teamwork_get(
        f"/projects/api/v3/tasks/{task_id}/customfields.json?fields[customfields]=name"
    )
    data = payload.get("task", payload)
    if isinstance(data, dict):
        enriched_payload = dict(payload)
        enriched_data = dict(data)
        custom_fields = custom_fields_payload.get("customfieldTasks", [])
        if custom_fields:
            existing = enriched_data.get("customFields", [])
            if isinstance(existing, dict):
                existing = [existing]
            elif not isinstance(existing, list):
                existing = []
            enriched_data["customFields"] = [*existing, *custom_fields]
        if "task" in payload:
            enriched_payload["task"] = enriched_data
        else:
            enriched_payload = enriched_data
        return extract_task(task_id, enriched_payload)
    return task


def comment_candidates(task_id: str) -> list[dict]:
    groups = []
    page = 1
    while True:
        payload = teamwork_get(f"/projects/api/v3/tasks/{task_id}/comments.json?page={page}")
        comments = payload.get("comments")
        if comments is None and "comments" in payload:
            comments = []
        if not isinstance(comments, list):
            raise RuntimeError("Teamwork returned an unexpected comment response")
        for comment in comments:
            if comment.get("deleted"):
                continue
            body = text_value(first_value(comment, "htmlBody", "body"))
            ids = list(dict.fromkeys(FILE_ID_PATTERN.findall(body)))
            if ids:
                groups.append({"id": comment["id"], "body": body, "file_ids": ids})
        if not payload.get("meta", {}).get("page", {}).get("hasMore"):
            return groups
        page += 1


def analyze_reload_delete(task: dict) -> dict:
    """Keep file IDs scoped to the action that introduces them."""
    action_pattern = re.compile(
        r"\b(reload|reprocess|retry|rerun|re-run|replace[\s-]+blobs?|"
        r"delete|deletion|remove)\b",
        re.IGNORECASE,
    )
    groups = {"reload": [], "delete": []}
    for text in (task["title"], task["description"]):
        actions = list(action_pattern.finditer(text))
        for index, action in enumerate(actions):
            end = actions[index + 1].start() if index + 1 < len(actions) else len(text)
            section = text[action.end():end]
            operation = (
                "delete" if action.group().lower() in {"delete", "deletion", "remove"}
                else "reload"
            )
            ids = extract_task(task["task_id"], {"description": section})["file_ids"]
            groups[operation].extend(ids)

    groups = {operation: list(dict.fromkeys(ids)) for operation, ids in groups.items()}
    if not all(groups.values()):
        raise ValueError(
            "Combined reload/delete requests need file IDs after each operation. "
            "Use 'Reload File IDs: ...' and 'Delete File IDs: ...' in the task."
        )
    if set(groups["reload"]) & set(groups["delete"]):
        raise ValueError("Combined reload/delete requests cannot use the same file ID for both operations")
    if set(task["file_ids"]) != set(groups["reload"]) | set(groups["delete"]):
        raise ValueError(
            "Some file IDs could not be assigned to reload or delete. "
            "List every file ID after its operation in the task."
        )
    return {
        "operation": "reload-delete",
        "file_ids_by_operation": groups,
        "rename_to": "",
        "request_details": (
            "For Reload / BLOB Update"
            if is_replace_blob_request(f"{task['title']}\n{task['description']}")
            else "For Reload"
        ),
        "rationale": "Matched reload and delete instructions with separate file ID lists.",
        "analyzer": "hardcoded",
    }


def analyze_task_hardcoded(task: dict) -> dict:
    """Classify supported operations without an external model."""
    title_words = [token.lower() for token in text_tokens(task["title"])]
    description_words = [token.lower() for token in text_tokens(task["description"])]
    has_rename_pair = bool(task["rename_from"] and task["rename_to"])
    source_text = f"{task['title']}\n{task['description']}"

    def has_phrase(words: list[str], phrase: tuple[str, ...]) -> bool:
        phrase_words = list(phrase)
        return any(words[index:index + len(phrase)] == phrase_words for index in range(len(words)))

    def has_any(words: list[str], choices: set[str]) -> bool:
        return any(word in choices for word in words)

    def has_reload(words: list[str]) -> bool:
        return has_any(words, {"reload", "reprocess", "retry", "rerun"}) or has_phrase(words, ("re", "-", "run"))

    def has_replace_blob(words: list[str]) -> bool:
        return has_phrase(words, ("replace", "blob")) or has_phrase(words, ("replace", "blobs"))

    def has_filename_change(words: list[str]) -> bool:
        return (
            has_any(words, {"rename", "renamed"})
            or has_phrase(words, ("change", "filename"))
            or has_phrase(words, ("change", "file", "name"))
            or has_phrase(words, ("update", "filename"))
            or has_phrase(words, ("update", "file", "name"))
        )

    all_words = title_words + description_words
    if "ccs" in all_words and has_any(all_words, {"delete", "deletion", "remove"}):
        return {
            "operation": "ccs-delete",
            "rename_to": "",
            "request_details": "",
            "rationale": "Matched CCS delete operation rules.",
            "analyzer": "hardcoded",
        }

    if has_any(all_words, {"delete", "deletion", "remove"}) and (
        has_reload(all_words) or has_replace_blob(all_words)
    ):
        return analyze_reload_delete(task)

    if has_rename_pair or has_filename_change(all_words):
        operation = "rename"
    elif has_any(title_words, {"delete", "deletion", "remove"}):
        operation = "delete"
    elif has_any(title_words, {"rename", "renamed"}) or has_phrase(title_words, ("change", "filename")):
        operation = "rename"
    elif has_replace_blob(title_words) and has_rename_pair:
        operation = "rename"
    elif has_reload(title_words):
        operation = "reload"
    elif has_any(description_words, {"rename", "renamed"}) or has_phrase(description_words, ("change", "filename")):
        operation = "rename"
    elif has_replace_blob(description_words) and has_rename_pair:
        operation = "rename"
    elif any(
        description_words[index] in {"delete", "deletion", "remove"}
        and description_words[index + 1] in {"the", "this", "file", "blob", "record"}
        for index in range(len(description_words) - 1)
    ):
        operation = "delete"
    elif has_reload(description_words):
        operation = "reload"
    else:
        operation = "reload"

    replace_blob_request = operation == "reload" and bool(
        is_replace_blob_request(source_text)
    )

    return {
        "operation": operation,
        "rename_to": task["rename_to"] if operation == "rename" else "",
        "request_details": (
            "For Reload / BLOB Update"
            if replace_blob_request
            else "For Reload" if operation == "reload" else ""
        ),
        "rationale": "Matched local COMREC operation rules.",
        "analyzer": "hardcoded",
    }


def analyze_task(task: dict, operation: str | None = None) -> dict:
    """Select an explicit operation or analyze the Teamwork task."""
    if operation == "reload-delete":
        analysis = analyze_reload_delete(task)
        analysis["analyzer"] = "explicit flag"
        return analysis
    if operation:
        return {
            "operation": "reload" if operation == "replace-blob" else operation,
            "rename_to": task["rename_to"] if operation == "rename" else "",
            "request_details": (
                "For Reload / BLOB Update"
                if operation == "replace-blob"
                else "For Reload" if operation == "reload" else ""
            ),
            "rationale": (
                "Explicit operation flag selected "
                f"{operation.replace('-', ' ')}."
            ),
            "analyzer": "explicit flag",
        }

    # Strong local filename triggers must remain deterministic even when Qwen
    # is configured. Qwen is still used for wording not covered by these rules.
    local_analysis = analyze_task_hardcoded(task)
    if local_analysis["operation"] in {"rename", "reload-delete", "ccs-delete"}:
        return local_analysis
    if not QWEN_API_KEY:
        return local_analysis

    prompt = {
        "title": task["title"],
        "description": task["description"],
        "rename_from": task["rename_from"],
        "rename_to": task["rename_to"],
        "feed_id": task["feed_id"],
        "adapter_id": task["adapter_id"],
        "file_ids": task["file_ids"],
    }
    content = qwen_chat(
        [
            {
                "role": "system",
                "content": (
                    "Classify a COMREC Teamwork task. Return JSON only with keys "
                    "operation, rename_to, rationale. operation must be exactly "
                    "reload, rename, or delete. Use rename only for a filename change. "
                    "Treat 'update file name', 'update filename', and 'from OLD to NEW' "
                    "as filename-change wording. "
                    "Use delete only when the task asks to remove/delete data. "
                    "Use reload for replacing/reprocessing a blob without deletion or "
                    "filename change. rename_to must be an empty string unless operation "
                    "is rename. Do not invent IDs or filenames."
                ),
            },
            {"role": "user", "content": json.dumps(prompt, ensure_ascii=True)},
        ]
    )
    try:
        result = json.loads(content)
    except json.JSONDecodeError as exc:
        start = content.find("```")
        end = content.find("```", start + 3) if start != -1 else -1
        fenced = content[start + 3:end].strip() if end != -1 else ""
        if fenced.startswith("json"):
            fenced = fenced[4:].strip()
        if not (fenced.startswith("{") and fenced.endswith("}")):
            raise RuntimeError("Qwen returned invalid task-analysis JSON") from exc
        result = json.loads(fenced)

    operation = result.get("operation")
    if operation not in {"reload", "rename", "delete"}:
        raise RuntimeError("Qwen returned an unsupported operation")
    # Prefer the filename parsed directly from the Teamwork task. This prevents
    # a model response from accidentally using the task title as the filename.
    rename_to = str(task["rename_to"] or result.get("rename_to") or "").strip()
    if operation == "rename" and not rename_to:
        raise RuntimeError("Qwen classified task as rename but returned no destination filename")
    if operation != "rename":
        rename_to = ""
    replace_blob_request = operation == "reload" and bool(
        is_replace_blob_request(f"{task['title']}\n{task['description']}")
    )
    return {
        "operation": operation,
        "rename_to": rename_to,
        "request_details": (
            "For Reload / BLOB Update"
            if replace_blob_request
            else "For Reload" if operation == "reload" else ""
        ),
        "rationale": str(result.get("rationale") or ""),
        "analyzer": "qwen",
    }


def resolve_delete_mode(task: dict) -> dict:
    """Select the appropriate delete template from read-only Oracle lookups."""
    if task["operation"] == "ccs-delete":
        return task
    if task["operation"] == "reload-delete":
        delete_task = {
            **task,
            "operation": "delete",
            "file_ids": task["file_ids_by_operation"]["delete"],
        }
        resolved = resolve_delete_mode(delete_task)
        return {
            **task,
            "delete_mode": resolved["delete_mode"],
            "delete_detail_table": resolved["detail_table"],
        }
    if task["operation"] != "delete":
        return task

    try:
        import oracledb
    except ImportError as exc:
        raise RuntimeError(
            "The oracledb package is required for delete mode lookup; install requirements.txt"
        ) from exc

    if os.getenv("DB_CONNECTION", "oracle").strip().lower() != "oracle":
        raise RuntimeError("DB_CONNECTION must be oracle for delete mode lookup")

    required = {
        "DB_DATABASE": os.getenv("DB_DATABASE", "").strip(),
        "DB_HOST": os.getenv("DB_HOST", "").strip(),
        "DB_PASSWORD": os.getenv("DB_PASSWORD", ""),
        "DB_PORT": os.getenv("DB_PORT", "").strip(),
        "DB_USERNAME": os.getenv("DB_USERNAME", "").strip(),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(
            "Delete mode lookup requires database settings: " + ", ".join(missing)
        )

    try:
        port = int(required["DB_PORT"])
    except ValueError as exc:
        raise RuntimeError("DB_PORT must be an integer") from exc

    client_lib = os.getenv("DB_ORACLE_CLIENT_LIB", "").strip()
    try:
        if oracledb.is_thin_mode():
            if client_lib:
                oracledb.init_oracle_client(lib_dir=client_lib)
            else:
                oracledb.init_oracle_client()
    except oracledb.Error as exc:
        raise RuntimeError(
            "AIMSPRD requires python-oracledb Thick mode, but Oracle Instant Client "
            "could not be loaded. Install Oracle Instant Client and set "
            "DB_ORACLE_CLIENT_LIB to its directory in .env."
        ) from exc

    connection = None
    detail_tables = set()
    check_file_ids = []
    try:
        dsn = oracledb.makedsn(
            required["DB_HOST"],
            port,
            service_name=required["DB_DATABASE"],
        )
        connection = oracledb.connect(
            user=required["DB_USERNAME"],
            password=required["DB_PASSWORD"],
            dsn=dsn,
        )
        with connection.cursor() as cursor:
            for file_id in task["file_ids"]:
                try:
                    numeric_file_id = int(file_id)
                except (TypeError, ValueError) as exc:
                    raise RuntimeError(
                        f"Invalid file ID for delete mode lookup: {file_id}"
                    ) from exc

                cursor.execute(
                    "SELECT detail_table FROM ecs_header WHERE fileid = :file_id",
                    file_id=numeric_file_id,
                )
                row = cursor.fetchone()
                if not row or not row[0]:
                    cursor.execute(
                        "SELECT processstatus FROM carrier_file_workflow WHERE fileid = :file_id",
                        file_id=numeric_file_id,
                    )
                    workflow_row = cursor.fetchone()
                    process_status = str(workflow_row[0] or "") if workflow_row else ""
                    if "CHECK" in process_status.upper():
                        check_file_ids.append(str(file_id))
                        continue
                    raise RuntimeError(
                        f"No detail table found in ecs_header for file ID {file_id} "
                        "and carrier_file_workflow.processstatus is not CHECK"
                    )
                detail_table = str(row[0]).strip().upper()
                if not re.fullmatch(r"(?:ECS|EPS)_DETAIL_TYPE\d+", detail_table):
                    raise RuntimeError(
                        f"Invalid detail table for file ID {file_id}: {row[0]}"
                    )
                detail_tables.add(detail_table)

            if check_file_ids and detail_tables:
                raise ValueError(
                    "Delete file IDs cannot mix CHECK workflow files with ecs_header files"
                )
            if check_file_ids:
                return {
                    **task,
                    "delete_mode": "check",
                    "detail_table": "",
                }

            if len(detail_tables) != 1:
                raise ValueError(
                    "Delete file IDs must use the same detail table; found: "
                    + ", ".join(sorted(detail_tables))
                )

            detail_table = next(iter(detail_tables))
            deleted_table = f"{detail_table}_DELETED"
            cursor.execute(
                "SELECT 1 FROM user_tables WHERE table_name = :table_name",
                table_name=deleted_table,
            )
            deleted_table_exists = cursor.fetchone() is not None
            if not deleted_table_exists:
                delete_mode = "1"
                return {**task, "delete_mode": delete_mode, "detail_table": detail_table}
            try:
                cursor.execute(f"SELECT * FROM {deleted_table} WHERE 1 = 0")
                delete_mode = "2"
            except oracledb.Error as exc:
                raise RuntimeError(f"Could not check whether {deleted_table} exists") from exc
    except oracledb.Error as exc:
        raise RuntimeError(f"Read-only Oracle delete mode lookup failed: {exc}") from exc
    finally:
        if connection is not None:
            connection.close()

    return {**task, "delete_mode": delete_mode, "detail_table": detail_table}


def append_database_file_extension(task: dict) -> dict:
    """Append the production filename extension using a read-only Oracle query."""
    if task["operation"] != "rename":
        return task

    try:
        import oracledb
    except ImportError as exc:
        raise RuntimeError(
            "The oracledb package is required for rename tasks; install requirements.txt"
        ) from exc

    db_connection = os.getenv("DB_CONNECTION", "oracle").strip().lower()
    if db_connection != "oracle":
        raise RuntimeError("DB_CONNECTION must be oracle for rename filename lookup")

    required = {
        "DB_DATABASE": os.getenv("DB_DATABASE", "").strip(),
        "DB_HOST": os.getenv("DB_HOST", "").strip(),
        "DB_PASSWORD": os.getenv("DB_PASSWORD", ""),
        "DB_PORT": os.getenv("DB_PORT", "").strip(),
        "DB_USERNAME": os.getenv("DB_USERNAME", "").strip(),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(
            "Rename filename lookup requires database settings: " + ", ".join(missing)
        )

    try:
        port = int(required["DB_PORT"])
    except ValueError as exc:
        raise RuntimeError("DB_PORT must be an integer") from exc

    # AIMSPRD uses an Oracle server version that is not supported by the
    # python-oracledb Thin mode. Thick mode requires Oracle Instant Client.
    client_lib = os.getenv("DB_ORACLE_CLIENT_LIB", "").strip()
    try:
        if oracledb.is_thin_mode():
            if client_lib:
                oracledb.init_oracle_client(lib_dir=client_lib)
            else:
                oracledb.init_oracle_client()
    except oracledb.Error as exc:
        raise RuntimeError(
            "AIMSPRD requires python-oracledb Thick mode, but Oracle Instant Client "
            "could not be loaded. Install Oracle Instant Client and set "
            "DB_ORACLE_CLIENT_LIB to its directory in .env."
        ) from exc

    connection = None
    extensions = set()
    extensions_by_file = {}
    try:
        dsn = oracledb.makedsn(
            required["DB_HOST"],
            port,
            service_name=required["DB_DATABASE"],
        )
        connection = oracledb.connect(
            user=required["DB_USERNAME"],
            password=required["DB_PASSWORD"],
            dsn=dsn,
        )
        with connection.cursor() as cursor:
            for file_id in task["file_ids"]:
                try:
                    numeric_file_id = int(file_id)
                except (TypeError, ValueError) as exc:
                    raise RuntimeError(
                        f"Invalid file ID for filename lookup: {file_id}"
                    ) from exc

                # Read-only by design: this is the only statement executed here.
                cursor.execute(
                    "SELECT filename FROM carrier_file_workflow WHERE fileid = :fileid",
                    fileid=numeric_file_id,
                )
                row = cursor.fetchone()
                if not row or not row[0]:
                    raise RuntimeError(
                        f"No filename found in carrier_file_workflow for file ID {file_id}"
                    )
                extension = Path(str(row[0]).strip()).suffix.lstrip(".")
                if not extension:
                    raise RuntimeError(
                        f"Filename for file ID {file_id} has no file extension"
                    )
                extension = extension.lower()
                extensions.add(extension)
                extensions_by_file[str(file_id)] = extension
    except oracledb.Error as exc:
        raise RuntimeError(f"Read-only Oracle filename lookup failed: {exc}") from exc
    finally:
        if connection is not None:
            connection.close()

    if len(extensions) != 1:
        raise RuntimeError(
            "Rename file IDs must resolve to exactly one file type; "
            f"found: {', '.join(sorted(extensions)) or 'none'}"
        )

    def append_extension(filename: str, extension: str) -> str:
        filename = filename.strip()
        current_suffix = Path(filename).suffix
        expected_suffix = f".{extension}"
        if current_suffix.lower() != expected_suffix:
            filename = (
                f"{filename}{expected_suffix}"
                if not current_suffix
                else f"{filename[:-len(current_suffix)]}{expected_suffix}"
            )
        return filename

    rename_pairs = task.get("rename_pairs", [])
    if len(rename_pairs) > 1:
        task["rename_pairs"] = [
            (source, append_extension(destination, extensions_by_file[str(file_id)]))
            for file_id, (source, destination) in zip(task["file_ids"], rename_pairs)
        ]
        task["rename_to"] = task["rename_pairs"][0][1]
        return task

    extension = next(iter(extensions))
    task["rename_to"] = append_extension(task["rename_to"], extension)
    if rename_pairs:
        task["rename_pairs"] = [(rename_pairs[0][0], task["rename_to"])]
    return task


def commandline_uses_ai_adapter(commandline) -> bool:
    """Return whether a Python command runs an AI adapter script."""
    commandline = str(commandline or "")
    python_match = re.search(r"\bpython(?:\d+(?:\.\d+)?)?\b", commandline, re.IGNORECASE)
    if not python_match:
        return False

    # The commandline format uses paths such as :5foldername/AI_script.py.
    # Inspect each argument after Python and only match AI_ in the script's
    # basename, rather than in an unrelated folder name or argument.
    arguments = re.findall(r'''(?:[^\s"']+|"[^"]*"|'[^']*')+''', commandline[python_match.end():])
    for argument in arguments:
        argument = argument.strip("\"'")
        if argument.startswith("-"):
            continue
        basename = re.split(r"[/\\]", argument)[-1]
        return "AI_" in basename
    return False


def detect_ai_adapter(task: dict) -> dict:
    """Use the feed control commandline to identify AI-adapter reloads."""
    task = dict(task)
    task["is_ai_adapter"] = False
    if task["operation"] not in {"reload", "reload-delete"}:
        return task

    try:
        import oracledb
    except ImportError as exc:
        raise RuntimeError(
            "The oracledb package is required to identify AI adapter reloads; "
            "install requirements.txt"
        ) from exc

    db_connection = os.getenv("DB_CONNECTION", "oracle").strip().lower()
    if db_connection != "oracle":
        raise RuntimeError("DB_CONNECTION must be oracle for AI adapter lookup")

    required = {
        "DB_DATABASE": os.getenv("DB_DATABASE", "").strip(),
        "DB_HOST": os.getenv("DB_HOST", "").strip(),
        "DB_PASSWORD": os.getenv("DB_PASSWORD", ""),
        "DB_PORT": os.getenv("DB_PORT", "").strip(),
        "DB_USERNAME": os.getenv("DB_USERNAME", "").strip(),
    }
    missing = [name for name, value in required.items() if not value]
    if missing:
        raise RuntimeError(
            "AI adapter lookup requires database settings: " + ", ".join(missing)
        )

    try:
        port = int(required["DB_PORT"])
    except ValueError as exc:
        raise RuntimeError("DB_PORT must be an integer") from exc

    client_lib = os.getenv("DB_ORACLE_CLIENT_LIB", "").strip()
    try:
        if oracledb.is_thin_mode():
            if client_lib:
                oracledb.init_oracle_client(lib_dir=client_lib)
            else:
                oracledb.init_oracle_client()
    except oracledb.Error as exc:
        raise RuntimeError(
            "AIMSPRD requires python-oracledb Thick mode, but Oracle Instant Client "
            "could not be loaded. Install Oracle Instant Client and set "
            "DB_ORACLE_CLIENT_LIB to its directory in .env."
        ) from exc

    connection = None
    try:
        dsn = oracledb.makedsn(
            required["DB_HOST"],
            port,
            service_name=required["DB_DATABASE"],
        )
        connection = oracledb.connect(
            user=required["DB_USERNAME"],
            password=required["DB_PASSWORD"],
            dsn=dsn,
        )
        with connection.cursor() as cursor:
            try:
                feed_id = int(task["feed_id"])
            except (TypeError, ValueError) as exc:
                raise RuntimeError(
                    f"Invalid feed ID for AI adapter lookup: {task['feed_id']}"
                ) from exc

            # Fetch the feed's Python commandlines, then inspect the script
            # basename for the AI_ marker. No database data is modified.
            cursor.execute(
                """
                SELECT commandline
                FROM carrier_feed_control
                WHERE feedid = :feed_id
                  AND LOWER(commandline) LIKE '%python%'
                """,
                feed_id=feed_id,
            )
            task["is_ai_adapter"] = any(
                commandline_uses_ai_adapter(row[0])
                for row in cursor.fetchall()
                if row
            )
    except oracledb.Error as exc:
        raise RuntimeError(f"Read-only Oracle AI adapter lookup failed: {exc}") from exc
    finally:
        if connection is not None:
            connection.close()

    return task


def scope_delete_file_ids(task: dict) -> dict:
    """Exclude comparison IDs from '<target>, duplicate of <reference>' requests."""
    if task["operation"] not in {"delete", "ccs-delete"}:
        return task

    target_sections = []
    duplicate_separator = (
        r",\s*(?:a\s+)?duplicates?\s+of\b"
        r"|\.\s+(?:those\s+)?files?\s+are\s+duplicates?\s+of\b"
        r"|\s+(?:as\s+)?(?:(?:this\s+)?is\s+)?(?:a\s+)?duplicates?\s+of\b"
    )
    texts = [task["title"], task["description"]]
    if task["operation"] == "ccs-delete":
        texts = [f"{task['title']}\n{task['description']}"]
    pattern = re.compile(
        rf"\b(?:delete|remove)\b(?P<targets>.*?)(?=(?:{duplicate_separator}))",
        re.IGNORECASE | (re.DOTALL if task["operation"] == "ccs-delete" else 0),
    )
    for text in texts:
        target_sections.extend(match.group("targets") for match in pattern.finditer(text))

    if not target_sections:
        return task

    target_ids = [
        file_id
        for file_id in task["file_ids"]
        if any(
            re.search(rf"(?<!\d){re.escape(file_id)}(?!\d)", section)
            for section in target_sections
        )
    ]
    if target_ids:
        task["file_ids"] = target_ids
    return task


def validate_task(task: dict, analysis: dict) -> dict:
    task = dict(task)
    task.update(analysis)
    task = scope_delete_file_ids(task)
    required_fields = [("file ID", task["file_ids"]), ("title", task["title"])]
    if task["operation"] != "ccs-delete":
        required_fields = [
            ("feed ID", task["feed_id"]),
            ("adapter ID", task["adapter_id"]),
            *required_fields,
        ]
    missing = [name for name, value in required_fields if not value]
    if missing:
        raise ValueError(f"Task is missing required {', '.join(missing)}")
    if task["operation"] == "rename" and not task["rename_to"]:
        raise ValueError("Rename task is missing the destination filename (To: ...)")
    rename_pairs = task.get("rename_pairs", [])
    if task["operation"] == "rename" and len(rename_pairs) > 1 and len(rename_pairs) != len(task["file_ids"]):
        raise ValueError(
            "Rename requests with multiple from/to filename pairs must have "
            "one file ID for each pair"
        )
    return task


def add_teamwork_tags(task: dict) -> None:
    """Tag the source Teamwork task according to the selected operation."""
    tags = [SQL_REQUEST_TAG]
    if task["request_details"] == "For Reload / BLOB Update":
        tags.append(BLOB_UPDATE_TAG)

    for tag in tags:
        teamwork_add_tag(task["task_id"], tag)


def render_reference_template(task: dict) -> str:
    if task["operation"] == "reload-delete":
        requests = []
        for operation in ("reload", "delete"):
            operation_task = {
                **task,
                "operation": operation,
                "file_ids": task["file_ids_by_operation"][operation],
            }
            if operation == "delete":
                operation_task["detail_table"] = task.get("delete_detail_table", "")
            else:
                operation_task.pop("detail_table", None)
            requests.append(
                f"## {operation.capitalize()}\n\n"
                f"{render_reference_template(operation_task)}"
            )
        return "\n\n".join(requests)
    rename_pairs = task.get("rename_pairs", [])
    rename_updates = (
        "UPDATE carrier_file_workflow SET filename='"
        f"{task['rename_to']}', processdate = '', processstatus = '',is_export='' "
        f"WHERE fileid IN ({', '.join(task['file_ids'])});"
    )
    if task["operation"] == "rename" and len(rename_pairs) > 1:
        rename_updates = "\n".join(
            "UPDATE carrier_file_workflow SET filename='"
            f"{filename}', processdate = '', processstatus = '',is_export='' "
            f"WHERE fileid IN ({file_id});"
            for file_id, (_, filename) in zip(task["file_ids"], rename_pairs)
        )
    delete_mode = task.get("delete_mode", "")
    if task["operation"] == "delete" and delete_mode not in {"1", "2", "check"}:
        raise ValueError("delete mode must be resolved before rendering")
    if task["operation"] == "ccs-delete":
        template_name = "ccs_delete.txt"
    elif task["operation"] == "delete" and delete_mode == "check":
        template_name = "delete_check.txt"
    elif task["operation"] == "delete":
        template_name = f"delete{delete_mode}.txt"
    else:
        template_name = f"{task['operation']}.txt"
    if task["operation"] == "reload" and task.get("is_ai_adapter", False):
        template_name = "ai_reload.txt"
    template = (TEMPLATE_DIR / template_name).read_text(encoding="utf-8")
    detail_table = task.get("detail_table", "")
    if not detail_table and task["adapter_id"]:
        detail_table = detail_table_name(task["adapter_id"])
    replacements = {
        "{feed_id}": task["feed_id"],
        "{adapter_id}": task["adapter_id"],
        "{detail_table}": detail_table,
        "{fileids}": ", ".join(task["file_ids"]),
        "{filename}": task["rename_to"],
        "{rename_updates}": rename_updates,
        "{request_details}": task.get("request_details", "For Reload"),
    }
    for placeholder, value in replacements.items():
        template = template.replace(placeholder, value)
    return f"```sql\n{template.strip()}\n```"


def issue_body_template(task: dict) -> str:
    template = (BASE_DIR / "sql_request.txt").read_text(encoding="utf-8")
    return template.replace("{teamwork_link}", task["link"])


def render_issue_body(task: dict, request_text: str) -> str:
    return issue_body_template(task).replace(
        "{the sql generated from python script}", request_text
    )


def github_request(method: str, path: str, token: str, payload: dict) -> dict:
    request = urllib.request.Request(
        f"{GITHUB_API}{path}",
        data=json.dumps(payload).encode(),
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        raise RuntimeError(f"GitHub API failed ({exc.code}): {detail}") from exc


def create_github_issue(task: dict, request_text: str) -> str:
    return post_github_issue(task["title"], render_issue_body(task, request_text))


def post_github_issue(title: str, issue_body: str) -> str:
    token = os.getenv("GITHUB_TOKEN", "")
    if not token:
        raise RuntimeError("GITHUB_TOKEN is required")
    issue = github_request(
        "POST",
        f"/repos/{GITHUB_OWNER}/{GITHUB_REPO}/issues",
        token,
        {
            "title": title,
            "body": issue_body,
            "labels": [os.getenv("GITHUB_LABEL", "sql-request")],
        },
    )
    return issue["html_url"]


def prepare_request(args: argparse.Namespace) -> tuple[dict, str]:
    task = parse_teamwork_link(args.teamwork_link)
    task.update(fetch_task(task["task_id"]))
    if args.feed_id:
        task["feed_id"] = args.feed_id
    if args.adapter_id:
        task["adapter_id"] = args.adapter_id
    if args.file_id:
        task["file_ids"] = [args.file_id]
    task = validate_task(task, analyze_task(task, args.operation))
    task = append_database_file_extension(task)
    task = detect_ai_adapter(task)
    task = resolve_delete_mode(task)
    return task, render_reference_template(task)


def publish_preview(preview: dict) -> dict:
    fields = ("task_id", "title", "issue_body")
    if not isinstance(preview, dict) or any(
        not isinstance(preview.get(field), str) or not preview[field].strip()
        for field in fields
    ) or not (
        re.fullmatch(r"[0-9]+", preview["task_id"])
        and isinstance(preview.get("request_details"), str)
    ):
        raise ValueError("Invalid prepared request")
    issue_url = post_github_issue(preview["title"], preview["issue_body"])
    tag_error = None
    try:
        add_teamwork_tags(preview)
    except (ValueError, RuntimeError, OSError, RequestException) as exc:
        tag_error = str(exc)
    return {"issue_url": issue_url, "tag_error": tag_error}


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a GitHub issue from a Teamwork COMREC task")
    parser.add_argument("teamwork_link", nargs="?", help="Teamwork task URL")
    app_mode = parser.add_mutually_exclusive_group()
    app_mode.add_argument("--comments-json", action="store_true", help="Read candidate file IDs from task comments")
    app_mode.add_argument("--preview-json", action="store_true", help="Prepare a request as JSON")
    app_mode.add_argument(
        "--publish-json", action="store_true", help="Publish a prepared request read from stdin"
    )
    parser.add_argument(
        "--feed",
        "--feedid",
        dest="feed_id",
        metavar="FEED_ID",
        help="Override the feed ID extracted from the Teamwork task",
    )
    parser.add_argument(
        "--adapter",
        "--adapterid",
        dest="adapter_id",
        metavar="ADAPTER_ID",
        help="Override the adapter ID extracted from the Teamwork task",
    )
    parser.add_argument(
        "--fileid",
        dest="file_id",
        metavar="FILE_ID",
        help="Use this file ID for reload or replace-blob requests",
    )
    operation_group = parser.add_mutually_exclusive_group()
    operation_group.add_argument(
        "--operation",
        choices=("reload", "delete", "rename", "replace-blob", "reload-delete"),
        help="Use this operation instead of analyzing the Teamwork task",
    )
    operation_group.add_argument(
        "--reload",
        dest="operation",
        action="store_const",
        const="reload",
        help="Force reload operation",
    )
    operation_group.add_argument(
        "--delete",
        dest="operation",
        action="store_const",
        const="delete",
        help="Force delete operation",
    )
    operation_group.add_argument(
        "--reload-delete",
        dest="operation",
        action="store_const",
        const="reload-delete",
        help="Render reload and delete instructions with separate file ID lists",
    )
    operation_group.add_argument(
        "--rename",
        dest="operation",
        action="store_const",
        const="rename",
        help="Force rename operation",
    )
    operation_group.add_argument(
        "--replace-blob",
        dest="operation",
        action="store_const",
        const="replace-blob",
        help="Force replace-blob operation using the reload template",
    )
    args = parser.parse_args(normalize_compact_arguments(sys.argv[1:]))

    if args.publish_json:
        if any((args.teamwork_link, args.operation, args.feed_id, args.adapter_id, args.file_id)):
            parser.error("--publish-json accepts only the prepared request on stdin")
        try:
            print(json.dumps(publish_preview(json.load(sys.stdin))))
            return 0
        except (ValueError, RuntimeError, OSError, KeyError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
    if not args.teamwork_link:
        parser.error("a Teamwork task URL is required")

    for option, value in (("feed", args.feed_id), ("adapter", args.adapter_id)):
        if value is not None and (not value.isdigit() or int(value) <= 0):
            parser.error(f"--{option} must be a positive integer")

    if args.file_id:
        if args.operation not in {"reload", "replace-blob"}:
            parser.error("--fileid can only be used with --reload or --replace-blob")
        if not args.file_id.isdigit() or int(args.file_id) <= 0:
            parser.error("--fileid must be a positive integer")

    try:
        if args.comments_json:
            task_id = parse_teamwork_link(args.teamwork_link)["task_id"]
            print(json.dumps(comment_candidates(task_id)))
            return 0
        task, request_text = prepare_request(args)
        if args.preview_json:
            template = issue_body_template(task)
            print(json.dumps({
                "issue_body_template": template,
                "task_id": task["task_id"].lstrip("0") or "0",
                "title": task["title"],
                "operation": (
                    "replace-blob" if task["operation"] == "reload"
                    and task["request_details"] == "For Reload / BLOB Update"
                    else task["operation"]
                ),
                "request_details": task["request_details"],
                "request_text": request_text,
                "issue_body": template.replace("{the sql generated from python script}", request_text),
            }))
            return 0
        add_teamwork_tags(task)
        print(f"Operation: {task['operation']}")
        print(f"Analyzer: {task['analyzer']}")
        print(f"Analysis rationale: {task['rationale']}")
        print(f"Feed ID: {task['feed_id']}")
        print(f"Adapter ID: {task['adapter_id']}")
        print(f"File IDs: {', '.join(task['file_ids'])}")
        if task["operation"] == "reload-delete":
            for operation, file_ids in task["file_ids_by_operation"].items():
                print(f"{operation.capitalize()} File IDs: {', '.join(file_ids)}")
        print(f"AI Adapter: {'yes' if task.get('is_ai_adapter') else 'no'}")
        if task["operation"] != "ccs-delete":
            print(
                "Table: "
                f"{task.get('detail_table') or task.get('delete_detail_table') or detail_table_name(task['adapter_id'])}"
            )
        if task["operation"] == "rename":
            rename_pairs = task.get("rename_pairs", [])
            if len(rename_pairs) > 1:
                destinations = ", ".join(destination for _, destination in rename_pairs)
                print(f"Rename destinations: {destinations}")
            else:
                print(f"Rename destination: {task['rename_to']}")
        print(f"")
        print(f"CHECK ALWAYS THE QUERY IN THE ISSUE BEFORE SUBMITTING IT")
        print(f"Issue created: {create_github_issue(task, request_text)}")
        return 0
    except (ValueError, RuntimeError, OSError, RequestException) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
