"""Detached authenticated catalogue selection; no signing or runtime activation."""
import base64
import re
from . import native_port_manifest as native, gaming_squashfs_manifest as sq
from . import gaming_native_navigation as nn, gaming_runtime_evidence_export as ex
from .firmware_signature import verify_signature

SCHEMA="gaming-native-squashfs-binding-proposal/1"
DOMAIN=b"masqelec-gaming-native-squashfs-binding-proposal-v1\0"
POINTER_SCHEMA="gaming-native-squashfs-pointer/1"
POINTER_DOMAIN=b"masqelec-gaming-native-squashfs-pointer-v1\0"


def body(port, descriptor, context):
    sq.validate(descriptor,port)
    ex.require(descriptor["schema"]==sq.VERITY_SCHEMA,"BINDING_V2")
    ex.require(set(context)=={"generation","game_id","manifest_digest","descriptor_sha256","catalog_parent"}
               and all(native.valid_hash(context[k]) for k in ("generation","manifest_digest","descriptor_sha256"))
               and isinstance(context["game_id"],str) and re.fullmatch(r"gc-[0-9a-f]{32}",context["game_id"])
               and isinstance(context["catalog_parent"],str) and re.fullmatch(r"[a-f0-9]{40}",context["catalog_parent"]),
               "BINDING_CONTEXT")
    digest=context["descriptor_sha256"]
    return {"schema":SCHEMA,"generation":context["generation"],"game_id":context["game_id"],
            "native_manifest_sha256":context["manifest_digest"],"port_digest":descriptor["port_digest"],
            "port_id":port["port_id"],"variant":port["variant"],"resource_revision":port["revision"],
            "engine":port["engine"],"descriptor_sha256":digest,
            "descriptor_path":"gaming/squashfs/v2/"+digest+".json",
            "image_sha256":descriptor["image"]["sha256"],"image_bytes":descriptor["image"]["bytes"],
            "verity_root_hash":descriptor["verity"]["root_hash"],
            "verity_tree_sha256":descriptor["verity"]["tree_sha256"],
            "profile_revision":descriptor["profile_revision"],"targets":sorted(descriptor["profiles"])}


def message(value):
    return DOMAIN+native.sha(native.canonical(value)).encode("ascii")


def pointer_body(binding, digest):
    ex.require(native.valid_hash(digest),"BINDING_POINTER_HASH")
    return {"schema":POINTER_SCHEMA,"generation":binding["generation"],"game_id":binding["game_id"],
            "profile_revision":binding["profile_revision"],"binding_envelope_sha256":digest}


def binding_path(digest):
    ex.require(native.valid_hash(digest),"BINDING_POINTER_HASH")
    return "gaming/squashfs/bindings/v1/"+digest+".json"


def pointer_path(generation,game_id):
    ex.require(native.valid_hash(generation) and isinstance(game_id,str) and
               re.fullmatch(r"gc-[0-9a-f]{32}",game_id),"POINTER_PATH")
    return "gaming/squashfs/pointers/v1/"+generation+"/"+game_id+".json"


def pointer_message(value):
    return POINTER_DOMAIN+native.sha(native.canonical(value)).encode("ascii")


def check_envelope(raw, expected, message_fn, public, verifier):
    native.public_check(public)
    env=ex.decode(raw,native.LIMIT)
    ex.require(type(env) is dict and set(env)=={"body","signature"} and
               native.canonical(env["body"])==native.canonical(expected) and type(env["signature"]) is str,
               "BINDING_BODY_MISMATCH")
    signature=base64.b64decode(env["signature"],validate=True)
    ex.require(len(signature)==64 and base64.b64encode(signature).decode()==env["signature"],
               "BINDING_SIGNATURE")
    verifier(message_fn(expected),signature,public)
    return expected


def verify_binding(raw, expected_hash, port, descriptor, context, public, *, verifier=verify_signature):
    ex.require(native.valid_hash(expected_hash) and native.sha(raw)==expected_hash,
               "BINDING_POINTER_MISMATCH")
    return check_envelope(raw,body(port,descriptor,context),message,public,verifier)


def verify_chain(manifest,index,resolver,nav_binding,native_raw,descriptor_raw,binding_raw,pointer_raw,
                 *, catalog_parent, expected_pointer_sha256, minimum_profile_revision, public):
    """Verify all bytes; caller pins the pointer independently and tracks revision floor.
    Catalogue generation is computed before native/descriptor/binding/pointer, never includes them.
    No unsigned catalogue pointer, no automatic trust-on-first-use, no writes.
    """
    ex.require(native.valid_hash(expected_pointer_sha256) and native.sha(pointer_raw)==expected_pointer_sha256,
               "POINTER_PIN")
    port=nn.verify_parts(manifest,index,resolver,nav_binding,native_raw,public=public)
    descriptor=sq.authenticate(descriptor_raw,port,public)
    context={"generation":manifest["generation"],"game_id":nn.game_id(manifest["library"],port["port_id"],port["variant"]),
             "manifest_digest":native.sha(native_raw),"descriptor_sha256":native.sha(descriptor_raw),
             "catalog_parent":catalog_parent}
    expected=body(port,descriptor,context)
    ex.require(type(minimum_profile_revision) is int and 1<=minimum_profile_revision<=descriptor["profile_revision"],
               "POINTER_ROLLBACK")
    binding_hash=native.sha(binding_raw)
    pointer=check_envelope(pointer_raw,pointer_body(expected,binding_hash),pointer_message,public,verify_signature)
    binding=verify_binding(binding_raw,pointer["binding_envelope_sha256"],port,descriptor,context,public)
    return {"context":context,"port":port,"descriptor":descriptor,"binding":binding,"pointer":pointer}
