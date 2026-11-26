"""Add the menu music helper (tools/java/) to an APK. Needs a JDK and d8."""
import subprocess
import tempfile
from pathlib import Path

from axml import replace_string

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "tools" / "java" / "com" / "openneon" / "music" / "MenuMusic.java"
CLASS = "com.openneon.music.MenuMusic"
REPLACED = "com.facebook.internal.FacebookInitProvider"


def hook_manifest(data: bytes) -> bytes:
    """Declare the helper where Facebook's start-up provider was; it starts that one."""
    return replace_string(data, REPLACED, CLASS)


def build_dex(build_tools: Path, server: str) -> bytes:
    android = sorted((build_tools.parent.parent / "platforms").glob("android-*/android.jar"))
    if not android:
        raise SystemExit("no Android platform (platforms/android-*/android.jar) beside the build tools")
    with tempfile.TemporaryDirectory() as temp:
        source = Path(temp) / SOURCE.name
        source.write_text(SOURCE.read_text().replace("@SERVER@", server.rstrip("/")))
        classes = Path(temp) / "classes"
        subprocess.run(["javac", "-nowarn", "-Xlint:-options", "-source", "8", "-target", "8",
                        "-classpath", android[-1], "-d", classes, source], check=True)
        subprocess.run([build_tools / "d8", "--min-api", "21", "--lib", android[-1], "--output", temp,
                        *sorted(classes.rglob("*.class"))], check=True)
        return (Path(temp) / "classes.dex").read_bytes()


def dex_name(names) -> str:
    """The next free classesN.dex among an APK's entry names."""
    number = 2
    while f"classes{number}.dex" in names:
        number += 1
    return f"classes{number}.dex"
