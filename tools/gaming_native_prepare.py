"""Gaming Manager local native manifest preparation: no remote reads or publication."""
import argparse
from pathlib import Path
import os
from native_port_manifest import inventory, canonical, sign, public_check, sha, decode, draft

def main():
    p=argparse.ArgumentParser(description=__doc__)
    source=p.add_mutually_exclusive_group(required=True)
    source.add_argument("--inventory",type=Path)
    source.add_argument("--draft-spec",type=Path)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--public-key",type=Path)
    p.add_argument("--signing-key",type=Path)
    p.add_argument("--authorize-sign",action="store_true")
    a=p.parse_args()
    if bool(a.signing_key)!=a.authorize_sign or a.signing_key and not a.public_key:
        p.error("explicit signing approval and public key required")
    if a.draft_spec and a.signing_key:
        p.error("generic draft cannot be signed by the SMG pilot")
    if a.signing_key:
        src=a.signing_key.resolve(strict=True)
        for root in (a.output.absolute(),Path.home()/"GamingCloud",Path.home()/"GitHub"):
            if src.is_relative_to(root.resolve()):
                p.error("private key must remain outside outputs, repository and cloud")
    body=draft(decode(a.draft_spec.read_bytes())) if a.draft_spec else inventory(a.inventory.read_bytes())
    raw=sign(body,a.signing_key,a.public_key.read_bytes()) if a.signing_key else canonical(body)
    os.umask(0o077)
    a.output.mkdir(mode=0o700,parents=False,exist_ok=False)
    name=("native-draft.json" if a.draft_spec else
          "smg.signed.json" if a.signing_key else "smg.unsigned.json")
    (a.output/name).write_bytes(raw)
    (a.output/"report.json").write_bytes(canonical({"port":body["port_id"],"revision":body["revision"],
      "manifest_sha256":sha(raw),"data_bytes":body["data_bytes"],"signed":bool(a.signing_key),"published":False}))
    print("NATIVE_MANIFEST="+str(a.output/name))
    print("SIGNED="+str(bool(a.signing_key)).upper())
    print("PUBLICATION=NO")
if __name__=="__main__": main()
