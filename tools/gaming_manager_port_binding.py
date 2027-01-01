"""GM-R08-B: proposed authenticated descriptor reference; never activates a port.

An independently authenticated catalogue pointer to the exact binding envelope
digest is mandatory. The current V1 catalogue does not yet provide this pointer.
"""
from lib import native_port_manifest as native
from lib import gaming_squashfs_binding as contract
from lib.firmware_signature import verify_signature

SCHEMA=contract.SCHEMA
DOMAIN=contract.DOMAIN
body=contract.body
message=contract.message


def proposal(port, descriptor, context):
    value=body(port,descriptor,context)
    return {"body":value,"message_sha256":native.sha(message(value)),
            "catalog_parent":context["catalog_parent"],
            "required_authenticated_pointer":{"generation":value["generation"],"game_id":value["game_id"],
              "profile_revision":value["profile_revision"],"binding_envelope_sha256":None},
            "pointer_schema":contract.POINTER_SCHEMA,
            "pointer_path":contract.pointer_path(value["generation"],value["game_id"]),
            "binding_path_template":"gaming/squashfs/bindings/v1/<binding-envelope-sha256>.json",
            "contract_status":"DETACHED_POINTER_CANDIDATE",
            "status":"HOLD_CLOUD_CONTRACT","signed":False,"published":False,"validated":False}


def verify_proposed(raw, expected_hash, port, descriptor, context, public):
    """Lab verifier only. Caller must obtain expected_hash from trusted catalogue.
    No consumer currently uses this proposed domain or schema.
    """
    return contract.verify_binding(raw,expected_hash,port,descriptor,context,public,
                                   verifier=verify_signature)
