"""Generate a validated GNOME desktop entry; installation is opt-in."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def desktop_entry(launcher):
    launcher = Path(launcher)
    if not launcher.is_absolute() or any(ch in str(launcher) for ch in '\n\r"\\`$%'):
        raise ValueError("DESKTOP_LAUNCHER_PATH_UNSAFE")
    if launcher.is_symlink() or launcher.resolve(strict=True)!=launcher or not launcher.is_file() or not os.access(launcher,os.X_OK):
        raise ValueError("DESKTOP_LAUNCHER_UNAVAILABLE")
    return ("[Desktop Entry]\nType=Application\nName=masQelec Gaming Manager\n"
            "Comment=Gestiona la biblioteca GamingCloud\n"
            f'Exec="{launcher}"\n'
            "Icon=applications-games\nTerminal=false\nCategories=Game;Utility;\nStartupNotify=true\n")


def write_entry(output, launcher, *, install=False):
    output=Path(output)
    if install and output != Path.home()/".local/share/applications/masqelec-gaming-manager.desktop":
        raise ValueError("DESKTOP_INSTALL_PATH_UNEXPECTED")
    if output.parent.resolve(strict=True)!=output.parent:
        raise ValueError("DESKTOP_DIRECTORY_UNSAFE")
    data=desktop_entry(launcher)
    if output.exists() and not output.is_symlink() and output.read_text()==data:
        subprocess.run(["desktop-file-validate",str(output)],check=True)
        return
    with tempfile.NamedTemporaryFile(mode="w",suffix=".desktop",dir=output.parent,delete=False) as f:
        temp=Path(f.name)
        f.write(data)
    try:
        subprocess.run(["desktop-file-validate",str(temp)],check=True)
        temp.chmod(0o644)
        os.link(temp,output,follow_symlinks=False) # no overwrite
    finally:
        temp.unlink(missing_ok=True)
    if install:
        subprocess.run(["update-desktop-database",str(output.parent)],check=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--install",action="store_true")
    args=parser.parse_args()
    if args.install == bool(args.output):
        parser.error("Choose either --output or --install")
    home=Path.home()
    output=(home/".local/share/applications/masqelec-gaming-manager.desktop") if args.install else args.output
    write_entry(output,home/".local/bin/masqelec-gaming-manager",install=args.install)
    print("DESKTOP_ENTRY_VALIDATED="+str(output))


if __name__=="__main__":
    main()
