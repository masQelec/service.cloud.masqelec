"""Review a completed local port without touching its immutable build receipt."""
import copy
from pathlib import Path
import re
from lib import native_port_manifest as n, gaming_native_navigation as nn
from lib import gaming_native_registry as registry, gaming_navigation as nav
from lib import gaming_runtime_evidence_export as ex
from gaming_import_transfer import private_dir
import gaming_manager_simple_profiles as sp

REVIEW = "prepared-review.json"
LIMIT = 16*1024**2


def receipt(state,jid):
    from gaming_manager_preferences import result_report
    n.require(re.fullmatch(r"job-[0-9a-f]{32}",jid) is not None,"PORT_REVIEW_JOB")
    report=result_report(state,jid)
    n.require(report.get("schema")=="gaming-manager-port-import/1" and report.get("status")=="PREPARED_LOCAL"
              and all(report.get(k) is False for k in ("signed","published","validated","eligible_for_signing")),
              "E8_RESULT_INVALID")
    registry.draft(nav.LIBRARY,report["game_id"],report["port"],report["editorial"],report["descriptor_draft"])
    return report


def current(state,jid,report):
    path=Path(state)/jid/REVIEW
    base=report["descriptor_draft"]
    row=report["editorial"]
    if not path.exists() and not path.is_symlink():return copy.deepcopy(base),copy.deepcopy(row)
    data=ex.decode(ex.private_read(path,LIMIT),LIMIT)
    n.require(set(data)=={"receipt_sha256","draft"} and data["receipt_sha256"]==n.sha(n.canonical(report)),
              "PORT_REVIEW_RECEIPT")
    draft=data["draft"];body=draft["descriptor"];row=draft["editorial_row"]
    n.require(draft==registry.draft(nav.LIBRARY,report["game_id"],report["port"],row,body)
              and nn.technical_row(row)==nn.technical_row(report["editorial"])
              and all(body[k]==base[k] for k in base if k not in ("profiles","profile_revision"))
              and body["profile_revision"]>=base["profile_revision"],"PORT_REVIEW_IDENTITY")
    return body,row


def update(state,jid,*,target=None,values=None,editorial=None,images=None):
    """Only explicit target edits; optional editorial edits for not-yet-listed ports."""
    from gaming_manager_operations import image_data
    report=receipt(state,jid)
    folder=private_dir(Path(state)/jid)
    with sp.locked(folder):
        body,row=current(state,jid,report)
        body=copy.deepcopy(body);row=copy.deepcopy(row)
        if target is not None:
            n.require(target in body["profiles"],"PORT_REVIEW_TARGET")
            profile=sp.lab_profile(sp.profile_settings(values),body["image"]["bytes"])
            if profile!=body["profiles"][target]:
                body["profiles"][target]=profile
                body["profile_revision"]+=1
        if editorial is not None or images:
            n.require(report["classification"]=="NEW","PORT_REVIEW_USE_LIBRARY_EDITOR")
            n.require(type(editorial) is dict and set(editorial)<={"title","description"},"PORT_REVIEW_EDITORIAL")
            row.update(editorial)
            n.require(set(images or {})<=nav.MEDIA,"PORT_REVIEW_EDITORIAL")
            for role,path in (images or {}).items():
                descriptor,raw=image_data(path)
                media=private_dir(folder/"review-media")
                dest=media/descriptor["sha256"]
                if dest.exists() or dest.is_symlink():
                    n.require(n.sha(ex.private_read(dest,8*1024**2))==descriptor["sha256"],"PORT_REVIEW_MEDIA")
                else:sp.atomic(dest,raw)
                row["images"][role]=descriptor
        draft=registry.draft(nav.LIBRARY,report["game_id"],report["port"],row,body)
        raw=n.canonical({"receipt_sha256":n.sha(n.canonical(report)),"draft":draft})
        n.require(len(raw)<=LIMIT,"PORT_REVIEW_SIZE")
        sp.atomic(folder/REVIEW,raw)
        return draft
