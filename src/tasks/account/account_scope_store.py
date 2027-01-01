import copy
import json
import os
import threading
import uuid
from collections.abc import Callable
from typing import Any

from ok.util.file import ensure_dir_for_file

from src.core.paths import config_path
from src.tasks.account.account_identity import account_name_from_line

_LOCK = threading.Lock()
_CACHE_MTIME = object()
_CACHE_INVALIDATED = object()
_CACHE_PATH: str | None = None
_EMPTY_STORE: dict[str, Any] = {
    "account_list_text": "",
    "account_registry": {},
    "accounts": {},
    "map_contents": {},
}
_CACHE_DATA: dict[str, Any] = copy.deepcopy(_EMPTY_STORE)


def get_store_path() -> str:
    """账号覆盖存储文件路径；目录名取 config_folder，避免写死 configs。"""
    return config_path("account_scoped_overrides.json")


def _new_store() -> dict[str, Any]:
    return copy.deepcopy(_EMPTY_STORE)


def _backup_corrupt_store() -> str:
    """把疑似损坏的存储文件移到 .corrupt；失败时如实报告，不假装已备份。"""
    backup_path = f"{get_store_path()}.corrupt"
    try:
        os.replace(get_store_path(), backup_path)
        return backup_path
    except OSError:
        return f"{get_store_path()}（备份失败：{backup_path} 无法写入）"


def _load_store_json() -> tuple[dict[str, Any], Any]:
    """读取存储文件。

    - JSON 解析错误 / 编码错误 / 顶层类型异常：视为文件损坏，备份后抛错，绝不静默回退到空存储
    - 文件读取 OSError（权限等）：与损坏无关，直接抛出原异常，不动源文件
    """
    current_mtime: Any = os.path.getmtime(get_store_path())
    try:
        with open(get_store_path(), encoding="utf-8") as fp:
            raw = fp.read()
    except OSError:
        raise
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        backup_path = _backup_corrupt_store()
        raise RuntimeError(f"账号覆盖配置文件损坏，已备份到 {backup_path}，请修复后重启: {exc}") from exc
    if not isinstance(data, dict):
        backup_path = _backup_corrupt_store()
        raise RuntimeError(f"账号覆盖配置文件格式异常（顶层不是对象），已备份到 {backup_path}")
    return data, current_mtime


def _atomic_write_json(data: dict[str, Any]) -> Any:
    """先写临时文件再原子替换，避免写入中途崩溃留下截断的 JSON。"""
    store_path = get_store_path()
    ensure_dir_for_file(store_path)
    tmp_path = f"{store_path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=2)
        fp.flush()
        os.fsync(fp.fileno())
    os.replace(tmp_path, store_path)
    try:
        return os.path.getmtime(store_path)
    except OSError:
        # 原子替换已提交，仅元数据读取失败：交由调用方保留已提交结果并使缓存失效。
        return _CACHE_INVALIDATED


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _clean_username(value: Any) -> str:
    return _clean_text(value).strip()


def _parse_account_list_text_internal(account_list_text: Any) -> tuple[list[dict[str, str]], list[str]]:
    entries: list[dict[str, str]] = []
    invalid_lines: list[str] = []

    text = _clean_text(account_list_text)
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue

        username = account_name_from_line(line)
        if not username:
            invalid_lines.append(line)
            continue

        entries.append({"username": username})

    return entries, invalid_lines


def parse_account_list_text(account_list_text: Any) -> list[dict[str, str]]:
    """Parse account list text into account dictionaries containing only usernames."""
    entries, _ = _parse_account_list_text_internal(account_list_text)
    return entries


def _normalize_registry(raw_registry: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw_registry, dict):
        return {}

    normalized: dict[str, dict[str, Any]] = {}
    for raw_account_id, raw_meta in raw_registry.items():
        if not isinstance(raw_account_id, str):
            continue
        account_id = raw_account_id.strip()
        if not account_id:
            continue

        username = ""
        aliases: list[str] = []

        if isinstance(raw_meta, dict):
            username = _clean_username(raw_meta.get("username", ""))
            raw_aliases = raw_meta.get("aliases", [])
            if isinstance(raw_aliases, list):
                for raw_alias in raw_aliases:
                    alias = _clean_username(raw_alias)
                    if alias and alias not in aliases:
                        aliases.append(alias)
        elif isinstance(raw_meta, str):
            username = _clean_username(raw_meta)

        if username and username not in aliases:
            aliases.insert(0, username)
        if not username and aliases:
            username = aliases[0]
        if not username:
            continue

        normalized[account_id] = {
            "username": username,
            "aliases": aliases,
        }

    return normalized


def _normalize_accounts_map(raw_accounts: Any) -> dict[str, dict[str, dict[str, Any]]]:
    if not isinstance(raw_accounts, dict):
        return {}

    normalized_accounts: dict[str, dict[str, dict[str, Any]]] = {}
    for raw_account_key, raw_task_map in raw_accounts.items():
        if not isinstance(raw_account_key, str):
            continue
        account_key = raw_account_key.strip()
        if not account_key or not isinstance(raw_task_map, dict):
            continue

        normalized_task_map: dict[str, dict[str, Any]] = {}
        for raw_task_name, raw_override_map in raw_task_map.items():
            if not isinstance(raw_task_name, str):
                continue
            task_name = raw_task_name.strip()
            if not task_name or not isinstance(raw_override_map, dict):
                continue
            normalized_task_map[task_name] = dict(raw_override_map)

        if normalized_task_map:
            normalized_accounts[account_key] = normalized_task_map

    return normalized_accounts


def _normalize_map_contents(raw_map_contents: Any) -> dict[str, str]:
    if not isinstance(raw_map_contents, dict):
        return {}

    normalized: dict[str, str] = {}
    for raw_account_key, raw_content in raw_map_contents.items():
        if not isinstance(raw_account_key, str):
            continue
        account_key = raw_account_key.strip()
        content = _clean_text(raw_content).strip()
        if account_key and content:
            normalized[account_key] = content
    return normalized


def _find_account_id_by_username(
    registry: dict[str, dict[str, Any]],
    username: str,
    include_aliases: bool = False,
) -> str:
    if not username:
        return ""

    exact_matches: list[str] = []
    alias_matches: list[str] = []
    for account_id, meta in registry.items():
        current_username = _clean_username(meta.get("username", ""))
        if current_username == username:
            exact_matches.append(account_id)
            continue

        if include_aliases:
            aliases = meta.get("aliases", [])
            if isinstance(aliases, list) and username in aliases:
                alias_matches.append(account_id)

    if exact_matches:
        return sorted(exact_matches)[0]
    if include_aliases and alias_matches:
        return sorted(alias_matches)[0]
    return ""


def _generate_account_id(registry: dict[str, dict[str, Any]]) -> str:
    while True:
        account_id = f"acc_{uuid.uuid4().hex[:12]}"
        if account_id not in registry:
            return account_id


def _ensure_registry_entry(
    registry: dict[str, dict[str, Any]],
    username: str,
    account_id: str | None = None,
) -> str:
    username = _clean_username(username)
    if not username:
        return ""

    if account_id:
        account_id = account_id.strip()
    if not account_id:
        account_id = _generate_account_id(registry)

    meta = registry.setdefault(account_id, {"username": username, "aliases": [username]})
    aliases = meta.get("aliases", [])
    if not isinstance(aliases, list):
        aliases = []
    if username not in aliases:
        aliases.append(username)

    meta["aliases"] = aliases
    meta["username"] = username
    return account_id


def _merge_task_maps(target: dict[str, dict[str, Any]], source: dict[str, dict[str, Any]]) -> None:
    for task_name, override_map in source.items():
        if task_name not in target:
            target[task_name] = dict(override_map)
            continue
        target[task_name].update(dict(override_map))


def _normalize(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return _new_store()

    account_list_text = _clean_text(data.get("account_list_text", ""))
    registry = _normalize_registry(data.get("account_registry"))
    raw_accounts = _normalize_accounts_map(data.get("accounts"))
    raw_map_contents = _normalize_map_contents(data.get("map_contents"))

    normalized_accounts: dict[str, dict[str, dict[str, Any]]] = {}
    for raw_account_key, task_map in raw_accounts.items():
        account_id = ""
        if raw_account_key in registry:
            account_id = raw_account_key
        else:
            username = _clean_username(raw_account_key)
            if username:
                account_id = _find_account_id_by_username(registry, username, include_aliases=True)
                if not account_id:
                    account_id = _ensure_registry_entry(registry, username)

        if not account_id:
            continue

        merged_task_map = normalized_accounts.setdefault(account_id, {})
        _merge_task_maps(merged_task_map, task_map)

    normalized_map_contents: dict[str, str] = {}
    for raw_account_key, content in raw_map_contents.items():
        account_id = ""
        if raw_account_key in registry:
            account_id = raw_account_key
        else:
            username = _clean_username(raw_account_key)
            if username:
                account_id = _find_account_id_by_username(registry, username, include_aliases=True)
                if not account_id:
                    account_id = _ensure_registry_entry(registry, username)

        if account_id:
            normalized_map_contents[account_id] = content

    return {
        "account_list_text": account_list_text,
        "account_registry": registry,
        "accounts": normalized_accounts,
        "map_contents": normalized_map_contents,
    }


def _sync_account_list_text_on_data(data: dict[str, Any], text: str) -> tuple[dict[str, Any], dict[str, Any]]:
    normalized = _normalize(data)
    new_entries, invalid_lines = _parse_account_list_text_internal(text)

    registry = normalized.setdefault("account_registry", {})
    accounts = normalized.setdefault("accounts", {})

    reused_count = 0
    created_count = 0
    assigned_ids: list[str] = []

    for entry in new_entries:
        username = entry.get("username", "")
        account_id = _find_account_id_by_username(registry, username)

        if account_id:
            reused_count += 1
        else:
            # 业务约束：账号名就是手机号，手机号变化直接视为新账号。
            account_id = _generate_account_id(registry)
            created_count += 1

        _ensure_registry_entry(registry, username, account_id=account_id)
        assigned_ids.append(account_id)

    map_contents = normalized.setdefault("map_contents", {})
    keep_ids = set(assigned_ids) | set(accounts.keys()) | set(map_contents.keys())
    for account_id in list(registry.keys()):
        if account_id not in keep_ids and not accounts.get(account_id):
            registry.pop(account_id, None)

    # 持久化时统一为每行一个账号名；若输入包含逗号，逗号后的内容不会保存。
    cleaned_lines = [entry.get("username", "") for entry in new_entries if entry.get("username", "")]
    normalized["account_list_text"] = "\n".join(cleaned_lines)

    summary = {
        "total_valid": len(new_entries),
        "invalid_count": len(invalid_lines),
        "reused_count": reused_count,
        "created_count": created_count,
        "identity_by_username_only": True,
        "username_change_creates_new_id": True,
    }
    return normalized, summary


def load_overrides(force: bool = False) -> dict[str, Any]:
    """Load account-scoped configuration overrides from storage, using cache unless force is True."""
    global _CACHE_MTIME
    global _CACHE_PATH
    global _CACHE_DATA

    with _LOCK:
        store_path = get_store_path()
        if os.path.exists(store_path):
            current_mtime: Any = os.path.getmtime(store_path)
        else:
            current_mtime = None

        if not force and store_path == _CACHE_PATH and current_mtime == _CACHE_MTIME:
            return copy.deepcopy(_CACHE_DATA)

        if current_mtime is None:
            data = _new_store()
        else:
            data, current_mtime = _load_store_json()

        normalized = _normalize(data)
        _CACHE_DATA = normalized
        _CACHE_MTIME = current_mtime
        _CACHE_PATH = store_path
        return copy.deepcopy(normalized)


def _update_cache_after_write(store_path: str, data: dict[str, Any], mtime: Any) -> None:
    global _CACHE_MTIME
    global _CACHE_PATH
    global _CACHE_DATA

    if mtime is _CACHE_INVALIDATED:
        _CACHE_DATA = _new_store()
        _CACHE_MTIME = object()
        _CACHE_PATH = None
        return
    _CACHE_DATA = data
    _CACHE_MTIME = mtime
    _CACHE_PATH = store_path


def save_overrides(data: dict[str, Any]) -> dict[str, Any]:
    """Save account-scoped configuration overrides to storage and update cache."""
    normalized = _normalize(data)

    with _LOCK:
        store_path = get_store_path()
        mtime = _atomic_write_json(normalized)
        _update_cache_after_write(store_path, normalized, mtime)

    return copy.deepcopy(normalized)


def update_overrides(updater: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Update account-scoped overrides by applying an updater function to the current data."""
    with _LOCK:
        store_path = get_store_path()
        if os.path.exists(store_path):
            current, current_mtime = _load_store_json()
            current = _normalize(current)
        else:
            current_mtime = None
            current = _new_store()

        updated = _normalize(updater(copy.deepcopy(current)))
        if updated != current:
            current_mtime = _atomic_write_json(updated)

        _update_cache_after_write(store_path, updated, current_mtime)
        return copy.deepcopy(updated)


def resolve_store_account_id(
    data: dict[str, Any],
    account: str,
    account_name: str = "",
    *,
    create_if_missing: bool = False,
) -> str:
    """在给定存储副本中按注册 ID 或当前用户名精确解析账号 ID（不按历史别名归并）。"""
    raw_key = _clean_username(account)
    raw_name = _clean_username(account_name)
    registry = data.setdefault("account_registry", {}) if create_if_missing else (data.get("account_registry") or {})
    if raw_key and raw_key in registry:
        return raw_key
    for candidate in (raw_key, raw_name):
        if not candidate:
            continue
        matched = _find_account_id_by_username(registry, candidate, include_aliases=False)
        if matched:
            return matched
    target_username = raw_key or raw_name
    if create_if_missing and target_username:
        return _ensure_registry_entry(registry, target_username)
    return target_username


def sync_account_list_text(text: str) -> dict[str, Any]:
    """Synchronize the account list text with the account registry, creating or reusing account IDs."""
    summary: dict[str, Any] = {}

    def apply(data):
        updated, sync_summary = _sync_account_list_text_on_data(
            data,
            text if isinstance(text, str) else str(text),
        )
        summary.update(sync_summary)
        return updated

    update_overrides(apply)
    return summary


def resolve_account_id(username: str, create_if_missing: bool = False) -> str:
    """Resolve the internal account ID for a username, optionally creating a new ID if not found."""
    account_name = _clean_username(username)
    if not account_name:
        return ""

    if not create_if_missing:
        data = load_overrides()
        return _find_account_id_by_username(data.setdefault("account_registry", {}), account_name)

    result = {"account_id": ""}

    def apply(data):
        registry = data.setdefault("account_registry", {})
        result["account_id"] = _find_account_id_by_username(registry, account_name) or _ensure_registry_entry(
            registry, account_name
        )
        return data

    update_overrides(apply)
    return result["account_id"]


def get_account_task_overrides(account: str, task_name: str, account_name: str = "") -> dict[str, Any]:
    """Get configuration overrides for a specific account and task combination."""
    if not task_name:
        return {}

    account_key = _clean_username(account)
    account_name = _clean_username(account_name)
    if not account_key and not account_name:
        return {}

    data = load_overrides()
    accounts = data.get("accounts") or {}
    registry = data.get("account_registry") or {}

    resolved_key = ""
    if account_key in registry or account_key in accounts:
        resolved_key = account_key
    if not resolved_key and account_key:
        resolved_key = _find_account_id_by_username(registry, account_key)
    if not resolved_key and account_name:
        resolved_key = _find_account_id_by_username(registry, account_name)

    if resolved_key and isinstance(accounts.get(resolved_key), dict):
        return dict(accounts.get(resolved_key, {}).get(task_name, {}))

    # 兼容旧结构：账号名作为直接键。
    legacy_key = account_name or account_key
    if legacy_key and isinstance(accounts.get(legacy_key), dict):
        return dict(accounts.get(legacy_key, {}).get(task_name, {}))

    return {}


def _resolve_account_id_for_read(data: dict[str, Any], account: str, account_name: str = "") -> str:
    account_key = _clean_username(account)
    account_name = _clean_username(account_name)
    registry = data.get("account_registry") or {}
    accounts = data.get("accounts") or {}
    map_contents = data.get("map_contents") or {}

    if account_key in registry or account_key in accounts or account_key in map_contents:
        return account_key
    if account_key:
        resolved = _find_account_id_by_username(registry, account_key)
        if resolved:
            return resolved
    if account_name:
        resolved = _find_account_id_by_username(registry, account_name)
        if resolved:
            return resolved
    return ""


def get_account_map_content(account: str, account_name: str = "", *, store: dict[str, Any] | None = None) -> str:
    """从指定的存储快照读取账号的地图绑定。未提供快照时读取当前存储。"""
    account_key = _clean_username(account)
    account_name = _clean_username(account_name)
    if not account_key and not account_name:
        return ""

    data = load_overrides() if store is None else store
    map_contents = data.get("map_contents") or {}
    resolved_key = _resolve_account_id_for_read(data, account_key, account_name)
    if resolved_key and isinstance(map_contents.get(resolved_key), str):
        return str(map_contents.get(resolved_key) or "").strip()

    legacy_key = account_name or account_key
    if legacy_key and isinstance(map_contents.get(legacy_key), str):
        return str(map_contents.get(legacy_key) or "").strip()
    return ""


def set_account_map_content(account: str, content: str) -> None:
    """Set the map sync content for a specific account."""
    if not account:
        return

    content = _clean_text(content).strip()

    def apply(data):
        account_id = _resolve_account_id_for_write(data, account)
        if not account_id:
            return data
        map_contents = data.setdefault("map_contents", {})
        if content:
            map_contents[account_id] = content
        else:
            map_contents.pop(account_id, None)
        return data

    update_overrides(apply)


def _resolve_account_id_for_write(data: dict[str, Any], account: str) -> str:
    account_key = _clean_username(account)
    if not account_key:
        return ""

    registry = data.setdefault("account_registry", {})
    if account_key in registry:
        return account_key

    account_id = _find_account_id_by_username(registry, account_key)
    if account_id:
        return account_id

    return _ensure_registry_entry(registry, account_key)


def set_account_task_overrides(account: str, task_name: str, values: dict[str, Any]) -> None:
    """Set configuration overrides for a specific account and task combination."""
    if not account or not task_name:
        return

    def apply(data):
        account_id = _resolve_account_id_for_write(data, account)
        if not account_id:
            return data
        accounts = data.setdefault("accounts", {})
        task_map = accounts.setdefault(account_id, {})
        if values:
            task_map[task_name] = dict(values)
        else:
            task_map.pop(task_name, None)
        if not task_map:
            accounts.pop(account_id, None)
        return data

    update_overrides(apply)


def remove_account_task_overrides(account: str, task_name: str) -> None:
    """Remove configuration overrides for a specific account and task combination."""
    if not account or not task_name:
        return

    def apply(data):
        account_id = _resolve_account_id_for_write(data, account)
        if not account_id:
            return data
        accounts = data.get("accounts", {})
        task_map = accounts.get(account_id)
        if not isinstance(task_map, dict):
            return data
        task_map.pop(task_name, None)
        if not task_map:
            accounts.pop(account_id, None)
        return data

    update_overrides(apply)


def list_accounts() -> list[str]:
    """List all account IDs that have configuration overrides."""
    data = load_overrides()
    return list((data.get("accounts") or {}).keys())


def get_account_list_text() -> str:
    """Get the stored account list text (one account per line)."""
    data = load_overrides()
    value = data.get("account_list_text", "")
    return value if isinstance(value, str) else str(value)


def set_account_list_text(text: str) -> None:
    """Set the account list text and synchronize with the account registry."""
    sync_account_list_text(text)
