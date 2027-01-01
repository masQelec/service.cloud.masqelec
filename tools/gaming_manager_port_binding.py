"""GM-R08-B: proposed authenticated descriptor reference; never activates a port.

An independently authenticated catalogue pointer to the exact binding envelope
digest is mandatory. The current V1 catalogue does not yet provide this pointer.
"""
import base64

from lib import native_port_manifest as native
from lib.firmware_signature import verify_signature
from lib import gaming_runtime_evidence_export as ex
import gaming_manager_port_release as release

SCHEMA="gaming-native-squashfs-binding-proposal/1"
DOMAIN=b"masqelec-gaming-native-squashfs-binding-proposal-v1\0"


def body(port, descriptor, context):
    identities=release.identities(port,descriptor,context)
    image=descriptor["image"]
    digest=context["descriptor_sha256"]
    return {"schema":SCHEMA,"generation":context["generation"],"game_id":context["game_id"],
            "native_manifest_sha256":context["manifest_digest"],"port_digest":descriptor["port_digest"],
            "port_id":port["port_id"],"variant":port["variant"],"resource_revision":port["revision"],
            "engine":port["engine"],"descriptor_sha256":digest,
            "descriptor_path":"gaming/squashfs/v2/"+digest+".json",
            "image_sha256":image["sha256"],"image_bytes":image["bytes"],
            "verity_root_hash":descriptor["verity"]["root_hash"],
            "verity_tree_sha256":descriptor["verity"]["tree_sha256"],
            "profile_revision":descriptor["profile_revision"],"targets":sorted(identities)}


def message(value):
    return DOMAIN+native.sha(native.canonical(value)).encode("ascii")


def proposal(port, descriptor, context):
    value=body(port,descriptor,context)
    return {"body":value,"message_sha256":native.sha(message(value)),
            "catalog_parent":context["catalog_parent"],
            "required_authenticated_pointer":{"generation":value["generation"],"game_id":value["game_id"],
              "profile_revision":value["profile_revision"],"binding_envelope_sha256":None},
            "status":"HOLD_CLOUD_CONTRACT","signed":False,"published":False,"validated":False}


def verify_proposed(raw, expected_hash, port, descriptor, context, public):
    """Lab verifier only. Caller must obtain expected_hash from trusted catalogue.
    No consumer currently uses this proposed domain or schema.
    """
    native.public_check(public)
    ex.require(native.valid_hash(expected_hash) and native.sha(raw)==expected_hash,
               "BINDING_POINTER_MISMATCH")
    env=ex.decode(raw,native.LIMIT)
    expected=body(port,descriptor,context)
    ex.require(type(env) is dict and set(env)=={"body","signature"} and native.canonical(env["body"])==native.canonical(expected)
               and type(env["signature"]) is str,
               "BINDING_BODY_MISMATCH")
    signature=base64.b64decode(env["signature"],validate=True)
    ex.require(len(signature)==64 and base64.b64encode(signature).decode()==env["signature"],
               "BINDING_SIGNATURE")
    verify_signature(message(expected),signature,public)
    return expected
