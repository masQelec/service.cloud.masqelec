"""Native editorial repair, no ROM, mount or resource inventory operations."""
from contextlib import closing
from pathlib import Path
import re
from lib import gaming_catalog as c, gaming_navigation as nav, gaming_native_navigation as nn
from gaming_manager import safe_output
from gaming_manager_operations import editorial_candidate, edited_row, pinned_public_for, require
from gaming_ubuntu_stage import native_port, validate_baseline, write_file
from gaming_remote_qualification import MOUNT
from gaming_import_transfer import private_dir
from gaming_manager_repair import policy, policy_path
import gaming_manager_launchbox as lb


def repair_native(lib, expected, output, *, platform, provider, limit, gids, query=None):
    require(lib.manifest["generation"]==expected,"CANDIDATE_CHANGED")
    # The current signed native envelope defines which port is admitted.
    # No provider is allowed to supply technical identity or launch resources.
    require(provider=="launchbox","NATIVE_PROVIDER_NO_DIRECT_ADAPTER")
    require(platform in lb.PLATFORMS,"NATIVE_SOURCE_PLATFORM_REQUIRED")
    require(type(limit) is int and 1<=limit<=100 and 0<len(gids)<=limit
            and len(set(gids))==len(gids),"REPAIR_SELECTION_INVALID")
    require(not query or (len(gids)==1 and re.fullmatch(r"gameid=[1-9][0-9]{0,11}",query)),
            "LAUNCHBOX_QUERY_ID_REQUIRED")
    budgets=policy(policy_path())
    require(provider in budgets and len(gids)<=budgets[provider],"PROVIDER_NOT_AUTHORIZED_OR_BUDGET")
    old,previous,_=validate_baseline(lib.baseline,pinned_public_for(lib))
    port=native_port(lib.baseline,old,pinned_public_for(lib))
    require(port is not None,"NATIVE_CATALOG_MISSING")
    gid=nn.game_id(old["library"],port["port_id"],port["variant"])
    require(set(gids)=={gid} and gid in lib.games and nn.is_native(lib.games[gid])
            and gid not in lib.resolver,"NATIVE_SELECTION_CHANGED")
    nn.technical_row(lib.games[gid])
    require(nn.technical_row(lib.games[gid])==nn.technical_row(previous["games"][gid]),
            "NATIVE_SELECTION_CHANGED")
    safe_output(output,(MOUNT,lib.baseline.repo,*([lib.stage] if lib.stage else []),lb.location()))
    private_dir(output)
    rows={}; replacements={}; attempts=[]
    with closing(lb.open_index()) as db:
        platforms=lb.PLATFORMS[platform]
        placeholders=",".join("?" for _ in platforms)
        require(db.execute(f"SELECT 1 FROM games WHERE platform IN ({placeholders}) LIMIT 1",platforms).fetchone(),
                "LAUNCHBOX_PLATFORM_NOT_INDEXED")
        for game in gids:
            row=lib.games[game]
            missing=(nav.MEDIA-row["images"].keys()) | {k for k in nav.EDITORIAL|{"description"} if k not in row or row[k]==""}
            # Lookup by authenticated original title, explicit source platform,
            # and optional ID constrained to matching names. Never fake a ROM.
            lookup={**row,"platform":platform,"title":port["title"]}
            patch,objects,evidence=lb.retrieve(db,lookup,None,missing,query=query,game_id=game)
            require(set(patch)=={"metadata","images"} and patch["metadata"].keys() <= missing & (nav.EDITORIAL|{"description"})
                    and patch["images"].keys() <= missing & nav.MEDIA,"NATIVE_EDITORIAL_FIELDS")
            updated=edited_row(row,patch["metadata"])
            updated["images"]={**row["images"],**patch["images"]}
            require(nn.technical_row(updated)==nn.technical_row(row),"NATIVE_SELECTION_CHANGED")
            for image in patch["images"].values():
                replacements[image["sha256"]]=c.check_media(objects[c.media_path(image)],image)
            if updated!=row: rows[game]=updated
            attempts.append({"game":game,"provider":provider,**evidence})
    result=None
    if rows:
        result=editorial_candidate(lib,expected,rows,replacements,output/"candidate")
    report={"previous_generation":expected,"selected":gids,"changed":len(rows),
            "candidate":result["candidate"] if result else None,"signed":False,
            "published":False,"attempts":attempts,"source_platform":platform}
    write_file(output,"report.json",c.encode(report))
    return report
