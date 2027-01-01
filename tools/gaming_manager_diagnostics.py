"""Public-safe diagnostics for private Manager job logs, never raw exception text."""
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
# Only reviewed, constant text can be translated. Never interpolate exception
# arguments, filenames, subprocess commands/output, credentials or user values.
KNOWN = {
    "DIRECT_LSJSON_FAILED": "DIRECT_LSJSON_FAILED",
    "DIRECT_ABOUT_FAILED": "DIRECT_ABOUT_FAILED",
    "Unsafe private import state": "PRIVATE_DIRECTORY_UNSAFE",
    "Unsafe import lock": "PRIVATE_LOCK_UNSAFE",
    "Untrusted Gaming configuration": "SIGNING_KEY_OR_CONFIG_UNSAFE",
    "Permisos OAuth inseguros": "PRIVATE_FILE_PERMISSIONS_UNSAFE",
    "Fuente no es archivo regular": "PRIVATE_FILE_NOT_REGULAR",
    "Fuente cambió o tamaño inválido": "PRIVATE_FILE_CHANGED_OR_SIZE",
    "Fuente cambió durante la lectura": "PRIVATE_FILE_CHANGED",
    "Directorio privado inválido": "PRIVATE_DIRECTORY_UNSAFE",
    "Invalid Gaming resolution index": "RESOLUTION_INDEX_INVALID",
    "Invalid Gaming resolution path": "RESOLUTION_PATH_INVALID",
    "Gaming resolution binding mismatch": "RESOLUTION_BINDING_MISMATCH",
    "Untrusted Gaming navigation authority": "NAVIGATION_AUTHORITY_UNTRUSTED",
    "Invalid Gaming resource path": "RESOURCE_PATH_INVALID",
    "Encoded Gaming resource path": "RESOURCE_PATH_ENCODED",
    "Gaming inventory exceeds its file budget": "INVENTORY_FILE_BUDGET",
    "Gaming navigation identity collision": "NAVIGATION_IDENTITY_COLLISION",
    "Case-insensitive destination collision": "IMPORT_CASE_COLLISION",
    "Destination symlink": "IMPORT_DESTINATION_SYMLINK",
    "Explicit platform required": "IMPORT_PLATFORM_REQUIRED",
    "Port requires data and entrypoint": "IMPORT_PORT_ENTRYPOINT_REQUIRED",
    "Unsafe import path": "IMPORT_UNSAFE_PATH",
    "Not a nonempty regular file": "IMPORT_EMPTY_OR_SPECIAL_FILE",
    'Active and retired Gaming entry': 'ACTIVE_AND_RETIRED_GAMING_ENTRY',
    'Concurrent Gaming publisher': 'CONCURRENT_GAMING_PUBLISHER',
    'Conflicting Gaming media descriptors': 'CONFLICTING_GAMING_MEDIA_DESCRIPTORS',
    'Damaged active Gaming manifest': 'DAMAGED_ACTIVE_GAMING_MANIFEST',
    'Duplicate JSON key': 'DUPLICATE_JSON_KEY',
    'Duplicate active Gaming identity': 'DUPLICATE_ACTIVE_GAMING_IDENTITY',
    'Editorial publication lost a referenced image': 'EDITORIAL_PUBLICATION_LOST_A_REFERENCED_IMAGE',
    'Editorial publication not enabled': 'EDITORIAL_PUBLICATION_NOT_ENABLED',
    'Empty navigation update would discard the library': 'EMPTY_NAVIGATION_UPDATE_WOULD_DISCARD_THE_LIBRARY',
    'Empty or oversized Gaming navigation publication': 'EMPTY_OR_OVERSIZED_GAMING_NAVIGATION_PUBLICATION',
    'Expected both multimedia accounts': 'EXPECTED_BOTH_MULTIMEDIA_ACCOUNTS',
    'Explicit migration required to switch Gaming encryption': 'EXPLICIT_MIGRATION_REQUIRED_TO_SWITCH_GAMING_ENCRYPTION',
    'Gaming ZIP exceeds limit': 'GAMING_ZIP_EXCEEDS_LIMIT',
    'Gaming catalog generation changed': 'GAMING_CATALOG_GENERATION_CHANGED',
    'Gaming catalogue schema rejected': 'GAMING_CATALOGUE_SCHEMA_REJECTED',
    'Gaming crypt requires independent secrets': 'GAMING_CRYPT_REQUIRES_INDEPENDENT_SECRETS',
    'Gaming crypt requires one separate wrapper': 'GAMING_CRYPT_REQUIRES_ONE_SEPARATE_WRAPPER',
    'Gaming directory changed during inventory': 'GAMING_DIRECTORY_CHANGED_DURING_INVENTORY',
    'Gaming document changed during read': 'GAMING_DOCUMENT_CHANGED_DURING_READ',
    'Gaming editorial revision already used': 'GAMING_EDITORIAL_REVISION_ALREADY_USED',
    'Gaming editorial snapshot changed': 'GAMING_EDITORIAL_SNAPSHOT_CHANGED',
    'Gaming entry removed without tombstone': 'GAMING_ENTRY_REMOVED_WITHOUT_TOMBSTONE',
    'Gaming inventory baseline mismatch': 'GAMING_INVENTORY_BASELINE_MISMATCH',
    'Gaming inventory exceeds its listing budget': 'GAMING_INVENTORY_EXCEEDS_ITS_LISTING_BUDGET',
    'Gaming inventory path is too deep': 'GAMING_INVENTORY_PATH_IS_TOO_DEEP',
    'Gaming launch changed since interface pin': 'GAMING_LAUNCH_CHANGED_SINCE_INTERFACE_PIN',
    'Gaming manifest size': 'GAMING_MANIFEST_SIZE',
    'Gaming media metadata changed under a fixed hash': 'GAMING_MEDIA_METADATA_CHANGED_UNDER_A_FIXED_HASH',
    'Gaming media metadata inconsistent': 'GAMING_MEDIA_METADATA_INCONSISTENT',
    'Gaming media must be a static image': 'GAMING_MEDIA_MUST_BE_A_STATIC_IMAGE',
    'Gaming mount mode and key configuration disagree': 'GAMING_MOUNT_MODE_AND_KEY_CONFIGURATION_DISAGREE',
    'Gaming navigation image is unavailable': 'GAMING_NAVIGATION_IMAGE_IS_UNAVAILABLE',
    'Gaming navigation manifest disappeared': 'GAMING_NAVIGATION_MANIFEST_DISAPPEARED',
    'Gaming navigation publisher readback differs': 'GAMING_NAVIGATION_PUBLISHER_READBACK_DIFFERS',
    'Gaming navigation rollback or revision conflict': 'GAMING_NAVIGATION_ROLLBACK_OR_REVISION_CONFLICT',
    'Gaming object integrity': 'GAMING_OBJECT_INTEGRITY',
    'Gaming object unavailable': 'GAMING_OBJECT_UNAVAILABLE',
    'Gaming package path': 'GAMING_PACKAGE_PATH',
    'Gaming platform identity/revision': 'GAMING_PLATFORM_IDENTITY_REVISION',
    'Gaming platform is unavailable': 'GAMING_PLATFORM_IS_UNAVAILABLE',
    'Gaming platform missing from completed generation': 'GAMING_PLATFORM_MISSING_FROM_COMPLETED_GENERATION',
    'Gaming platform regression or implicit deletion': 'GAMING_PLATFORM_REGRESSION_OR_IMPLICIT_DELETION',
    'Gaming producer publication not authorized': 'GAMING_PRODUCER_PUBLICATION_NOT_AUTHORIZED',
    'Gaming publication readback': 'GAMING_PUBLICATION_READBACK',
    'Gaming publication timestamp must be UTC': 'GAMING_PUBLICATION_TIMESTAMP_MUST_BE_UTC',
    'Gaming retirement has no confirmed removal': 'GAMING_RETIREMENT_HAS_NO_CONFIRMED_REMOVAL',
    'Gaming revision replay': 'GAMING_REVISION_REPLAY',
    'Gaming selection is unavailable': 'GAMING_SELECTION_IS_UNAVAILABLE',
    'Gaming signature readback': 'GAMING_SIGNATURE_READBACK',
    'Gaming signature size': 'GAMING_SIGNATURE_SIZE',
    'Gaming signing failed': 'GAMING_SIGNING_FAILED',
    'Install the prepared account configuration before starting the unit': 'INSTALL_THE_PREPARED_ACCOUNT_CONFIGURATION_BEFORE_STARTING_THE_UNIT',
    'Invalid Gaming cache key': 'INVALID_GAMING_CACHE_KEY',
    'Invalid Gaming current state': 'INVALID_GAMING_CURRENT_STATE',
    'Invalid Gaming editorial completion': 'INVALID_GAMING_EDITORIAL_COMPLETION',
    'Invalid Gaming editorial data': 'INVALID_GAMING_EDITORIAL_DATA',
    'Invalid Gaming editorial platform': 'INVALID_GAMING_EDITORIAL_PLATFORM',
    'Invalid Gaming editorial snapshot': 'INVALID_GAMING_EDITORIAL_SNAPSHOT',
    'Invalid Gaming handoff file': 'INVALID_GAMING_HANDOFF_FILE',
    'Invalid Gaming handoff file size': 'INVALID_GAMING_HANDOFF_FILE_SIZE',
    'Invalid Gaming handoff path': 'INVALID_GAMING_HANDOFF_PATH',
    'Invalid Gaming inventory baseline': 'INVALID_GAMING_INVENTORY_BASELINE',
    'Invalid Gaming media digest': 'INVALID_GAMING_MEDIA_DIGEST',
    'Invalid Gaming navigation entry': 'INVALID_GAMING_NAVIGATION_ENTRY',
    'Invalid Gaming navigation image': 'INVALID_GAMING_NAVIGATION_IMAGE',
    'Invalid Gaming navigation manifest': 'INVALID_GAMING_NAVIGATION_MANIFEST',
    'Invalid Gaming navigation schema': 'INVALID_GAMING_NAVIGATION_SCHEMA',
    'Invalid Gaming platform retirement': 'INVALID_GAMING_PLATFORM_RETIREMENT',
    'Invalid Gaming resolution entry': 'INVALID_GAMING_RESOLUTION_ENTRY',
    'Invalid Gaming scrape completion': 'INVALID_GAMING_SCRAPE_COMPLETION',
    'Invalid Gaming signature length': 'INVALID_GAMING_SIGNATURE_LENGTH',
    'Invalid local Gaming manifest': 'INVALID_LOCAL_GAMING_MANIFEST',
    'Invalid multimedia identities': 'INVALID_MULTIMEDIA_IDENTITIES',
    'Invalid navigation transport settings': 'INVALID_NAVIGATION_TRANSPORT_SETTINGS',
    'Invalid quota': 'INVALID_QUOTA',
    'Invalid signed Gaming view': 'INVALID_SIGNED_GAMING_VIEW',
    'Invalid stored Gaming navigation view': 'INVALID_STORED_GAMING_NAVIGATION_VIEW',
    'Missing previous validated Gaming catalogue': 'MISSING_PREVIOUS_VALIDATED_GAMING_CATALOGUE',
    'No Gaming catalog is active': 'NO_GAMING_CATALOG_IS_ACTIVE',
    'Nonfinite JSON value': 'NONFINITE_JSON_VALUE',
    'Oversized Gaming resolution index': 'OVERSIZED_GAMING_RESOLUTION_INDEX',
    'Oversized Gaming view': 'OVERSIZED_GAMING_VIEW',
    'Oversized pending Gaming view': 'OVERSIZED_PENDING_GAMING_VIEW',
    'Producer version must be immutable': 'PRODUCER_VERSION_MUST_BE_IMMUTABLE',
    'Published Gaming resolver differs': 'PUBLISHED_GAMING_RESOLVER_DIFFERS',
    'Stale or conflicting Gaming navigation revision': 'STALE_OR_CONFLICTING_GAMING_NAVIGATION_REVISION',
    'Stored Gaming navigation is oversized': 'STORED_GAMING_NAVIGATION_IS_OVERSIZED',
    'Unexpected Gaming source': 'UNEXPECTED_GAMING_SOURCE',
    'Unexpected filesystem inside Gaming slot': 'UNEXPECTED_FILESYSTEM_INSIDE_GAMING_SLOT',
    'Unknown Gaming BIOS': 'UNKNOWN_GAMING_BIOS',
    'Unknown Gaming catalogue job': 'UNKNOWN_GAMING_CATALOGUE_JOB',
    'Unknown Gaming disc': 'UNKNOWN_GAMING_DISC',
    'Unknown Gaming launch resource': 'UNKNOWN_GAMING_LAUNCH_RESOURCE',
    'Unknown Gaming port dependency': 'UNKNOWN_GAMING_PORT_DEPENDENCY',
    'Unknown Gaming port script': 'UNKNOWN_GAMING_PORT_SCRIPT',
    'Unsafe Gaming ZIP': 'UNSAFE_GAMING_ZIP',
    'Unsafe Gaming media directory': 'UNSAFE_GAMING_MEDIA_DIRECTORY',
    'Unsafe Gaming media object': 'UNSAFE_GAMING_MEDIA_OBJECT',
    'Unsafe Gaming resource path': 'UNSAFE_GAMING_RESOURCE_PATH',
    'Unsafe Gaming userdata directory': 'UNSAFE_GAMING_USERDATA_DIRECTORY',
    'Unsupported Gaming catalogue role': 'UNSUPPORTED_GAMING_CATALOGUE_ROLE',
    'Unsupported navigation operation': 'UNSUPPORTED_NAVIGATION_OPERATION',
    'Untrusted Gaming crypt key file': 'UNTRUSTED_GAMING_CRYPT_KEY_FILE',
    'Untrusted Gaming library': 'UNTRUSTED_GAMING_LIBRARY',
    'Untrusted Gaming media object': 'UNTRUSTED_GAMING_MEDIA_OBJECT',
    'Untrusted Gaming signing key': 'UNTRUSTED_GAMING_SIGNING_KEY',
    'Untrusted private Gaming document': 'UNTRUSTED_PRIVATE_GAMING_DOCUMENT',
}
CODE = re.compile(r"[A-Z][A-Z0-9_]{1,95}\Z")
FIELD = re.compile(r"(?:EDITORIAL_VALUE|EDITORIAL_TEXT|EDIT_IMAGE_CHANGED):(?:title|description|developer|publisher|genre|region|language|release_date|players|rating|cover|logo|screenshot)")
ACTIONS = frozenset("plan catalog manifest import import-flow edit seal scrape scrape-one scrape-repair withdraw-plan scraper-preview native-seal native-release batch publish".split())


def diagnostic(action, exc):
    frames, constants = [], set()
    tb = exc.__traceback__
    while tb:
        code = tb.tb_frame.f_code
        path = Path(code.co_filename)
        if path.is_absolute():
            try:
                rel = path.relative_to(ROOT)
            except ValueError:
                rel = None
            if rel and (rel.parts[0] == "tools" or rel.parts[:2] == ("service.cloud.masqelec", "lib")):
                frames.append({"file": str(rel), "line": tb.tb_lineno, "function": code.co_name})
                constants.update(v for v in code.co_consts if type(v) is str and CODE.fullmatch(v))
        tb = tb.tb_next
    value = exc.args[0] if len(exc.args) == 1 and type(exc.args[0]) is str else None
    kind = type(exc).__name__
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", kind):
        kind = "Exception"
    cause = KNOWN.get(value, kind)
    if value in constants or (value and FIELD.fullmatch(value)):
        cause = value
    if isinstance(exc, json.JSONDecodeError):
        cause = "JSON_INVALID"
    result = {"schema": "gaming-manager-diagnostic/1",
              "action": action if action in ACTIONS else "worker",
              "cause": cause, "exception": kind, "frames": frames[-8:]}
    if isinstance(exc, subprocess.CalledProcessError) and type(exc.returncode) is int:
        result["returncode"] = exc.returncode
    if isinstance(exc, OSError) and type(exc.errno) is int:
        result["errno"] = exc.errno
    return result


def lines(action, exc):
    result = diagnostic(action, exc)
    return "BLOCKED=" + result["cause"] + "\nDIAGNOSTIC=" + json.dumps(result, ensure_ascii=True, separators=(",", ":")) + "\n"


def report(action, exc):
    print(lines(action, exc), end="", flush=True)
