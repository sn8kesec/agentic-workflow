"""Windows-only test subprocess and profile isolation helpers."""
import io
import os
from pathlib import Path
import shutil
import sys
import zipfile


REGISTRY_FIXTURE = '''
import json
import os
from pathlib import Path
import winreg

open_key = winreg.OpenKey
query_value = winreg.QueryValueEx
set_value = winreg.SetValueEx

class TestEnvironmentKey:
    def __init__(self):
        self.path = Path(os.environ["HOME"]) / "test-user-path.json"

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

def open_test_key(root, name, *args, **kwargs):
    if root == winreg.HKEY_CURRENT_USER and name.casefold() == "environment":
        return TestEnvironmentKey()
    return open_key(root, name, *args, **kwargs)

def query_test_value(key, name):
    if isinstance(key, TestEnvironmentKey) and name.casefold() == "path":
        return tuple(json.loads(key.path.read_text(encoding="utf-8")))
    return query_value(key, name)

def set_test_value(key, name, reserved, kind, value):
    if isinstance(key, TestEnvironmentKey) and name.casefold() == "path":
        key.path.parent.mkdir(parents=True, exist_ok=True)
        key.path.write_text(json.dumps([value, kind]), encoding="utf-8")
    else:
        set_value(key, name, reserved, kind, value)

winreg.OpenKey = open_test_key
winreg.QueryValueEx = query_test_value
winreg.SetValueEx = set_test_value
'''


def disposable_interpreter(directory):
    base = Path(sys.executable).resolve().parent
    isolated = next(base.glob("python*._pth"), None)
    if isolated:
        shutil.copytree(base, directory, dirs_exist_ok=True)
        config = directory / isolated.name
        parts = [line for line in config.read_text(encoding="utf-8").splitlines()
                 if line.strip() != "import site"]
        parts.extend(["Lib/site-packages", "import site"])
        config.write_text("\n".join(parts) + "\n", encoding="utf-8")
        executable = directory / "python.exe"
    else:
        import venv
        venv.EnvBuilder(with_pip=False).create(directory)
        executable = directory / "Scripts/python.exe"
    packages = directory / "Lib/site-packages"
    packages.mkdir(parents=True, exist_ok=True)
    (packages / "sitecustomize.py").write_text(REGISTRY_FIXTURE, encoding="utf-8")
    return executable


def write_executable(path, source):
    if sys.platform != "win32":
        path.write_text(source, encoding="utf-8")
        path.chmod(0o755)
        return path
    from pip._vendor.distlib.scripts import ScriptMaker

    # Use pip's native console stub so fixture arguments are passed directly.
    maker = ScriptMaker(None, str(path.parent))
    maker.executable = f'"{sys.executable}"' if " " in sys.executable else sys.executable
    shebang = maker._get_shebang("utf-8", post_interp=b" -X utf8")
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("__main__.py", source)
    exe = path.with_suffix(".exe")
    exe.write_bytes(maker._get_launcher("t") + shebang + payload.getvalue())
    return exe


def create_junction(path, target):
    import runpy

    platform = runpy.run_path(str(Path(__file__).resolve().parents[1] / "bin/skills_platform.py"))
    with platform["open_directory"](path.parent, write=True) as directory:
        platform["_create_junction"](directory, path.name, target)


def set_profile(monkeypatch, home):
    from conftest import profile_env
    for name, value in profile_env(Path(home)).items():
        monkeypatch.setenv(name, value)


def isolated_path(bindir):
    if sys.platform != "win32":
        return f"{bindir}:/usr/bin:/bin"
    git = shutil.which("git.exe")
    if git:
        real = Path(git)
        write_executable(bindir / "git", f"import subprocess, sys\nsys.exit(subprocess.call([{str(real)!r}, *sys.argv[1:]]))")
    windows = Path(os.environ["SystemRoot"])
    return os.pathsep.join(map(str, (bindir, windows / "System32", windows)))
