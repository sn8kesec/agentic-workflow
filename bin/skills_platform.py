"""Platform operations shared by the standalone tools."""
import base64
import errno
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import subprocess
import sys

WINDOWS = sys.platform == "win32"


class UnsafeStateError(PermissionError):
    """Private state has permissions that allow another user access."""


def configure_stdio():
    if WINDOWS:
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")


def _fd(file):
    return file if isinstance(file, int) else file.fileno()


def lock(file, *, blocking=True):
    """Lock a dedicated lock file until its descriptor is closed."""
    if WINDOWS:
        flags = 2 if blocking else 3  # LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY
        if not kernel.LockFileEx(msvcrt.get_osfhandle(_fd(file)), flags, 0, 1, 0, ctypes.byref(Overlapped())):
            error = ctypes.get_last_error()
            if error == 33:  # ERROR_LOCK_VIOLATION
                raise BlockingIOError(errno.EAGAIN, "file is locked")
            raise ctypes.WinError(error)
    else:
        fcntl.flock(file, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))


def unlock(file):
    if WINDOWS:
        _check(kernel.UnlockFileEx(msvcrt.get_osfhandle(_fd(file)), 0, 1, 0, ctypes.byref(Overlapped())))
    else:
        fcntl.flock(file, fcntl.LOCK_UN)


def is_reparse(path):
    if not WINDOWS:
        return path.is_symlink()
    try:
        return bool(path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except FileNotFoundError:
        return False


_LEGACY_POWERSHELL_COMMAND = "powershell.exe -NoProfile -EncodedCommand "
_POWERSHELL_ARGUMENTS = " -NoProfile -EncodedCommand "


def command_words(words, env=None):
    return executable_words(words, env) if WINDOWS else words


def system_powershell():
    if WINDOWS:
        directory = ctypes.create_unicode_buffer(32768)
        size = kernel.GetSystemDirectoryW(directory, len(directory))
        if not 0 < size < len(directory):
            raise OSError("could not locate the Windows system directory")
        system = PureWindowsPath(directory.value)
    else:
        system = PureWindowsPath(r"C:\Windows\System32")
    return str(system / "WindowsPowerShell" / "v1.0" / "powershell.exe")
_PS_SINGLE_QUOTE = re.compile("['\u2018\u2019\u201a\u201b]")
_PS_QUOTE_PAIR = re.compile(rf"({_PS_SINGLE_QUOTE.pattern})\1")


def _ps_literal(value):
    return "'" + _PS_SINGLE_QUOTE.sub(lambda match: match[0] * 2, value) + "'"


def _legacy_ps_literal(value):
    return "'" + value.replace("'", "''") + "'"


def _python_hook_code(script, args, executable, quote):
    arguments = subprocess.list2cmdline(["-X", "utf8", str(script), *args])
    return (
        "$s=[Diagnostics.ProcessStartInfo]::new();"
        f"$s.FileName={quote(executable)};$s.Arguments={quote(arguments)};"
        "$s.UseShellExecute=$false;"
        "$p=[Diagnostics.Process]::Start($s);$p.WaitForExit();exit $p.ExitCode"
    )


def _powershell_hook_prefix():
    # The same command is parsed by Git Bash, cmd.exe, and PowerShell.
    return PureWindowsPath(system_powershell()).as_posix() + _POWERSHELL_ARGUMENTS


def python_command(script, *args, executable=None):
    code = _python_hook_code(script, args, str(executable or sys.executable), _ps_literal)
    return _powershell_hook_prefix() + base64.b64encode(code.encode("utf-16-le")).decode("ascii")


def is_python_command(command, script, *args):
    if not isinstance(command, str):
        return False
    prefix = _powershell_hook_prefix()
    stored_prefix = next((form for form in (prefix, _LEGACY_POWERSHELL_COMMAND) if command.startswith(form)), None)
    if stored_prefix is None:
        return False
    try:
        code = base64.b64decode(command[len(stored_prefix):], validate=True).decode("utf-16-le")
    except (ValueError, UnicodeError):
        return False
    match = re.match(r"\$s=\[Diagnostics\.ProcessStartInfo\]::new\(\);\$s\.FileName='((?:[^']|'')*)';", code)
    if not match:
        return False
    executable = _PS_QUOTE_PAIR.sub(r"\1", match[1])
    if PureWindowsPath(executable).is_absolute() and code == _python_hook_code(script, args, executable, _ps_literal):
        return True
    # Rebuild the old command exactly so reinstall can replace a broken saved hook.
    executable = match[1].replace("''", "'")
    legacy = _python_hook_code(script, args, executable, _legacy_ps_literal)
    return PureWindowsPath(executable).is_absolute() and code == legacy


if not WINDOWS:
    import fcntl
else:
    import ctypes
    import importlib.resources
    import io
    from ctypes import wintypes as w
    from contextlib import ExitStack, contextmanager
    import msvcrt
    import struct
    import sysconfig
    import uuid
    import zipfile

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    nt = ctypes.WinDLL("ntdll")
    Ptr = ctypes.c_void_p
    Size = ctypes.c_size_t
    PULONG = ctypes.POINTER(w.ULONG)
    INVALID_HANDLE = Ptr(-1).value

    class Overlapped(ctypes.Structure):
        _fields_ = [
            ("internal", Size), ("internal_high", Size),
            ("offset", w.DWORD), ("offset_high", w.DWORD), ("event", w.HANDLE),
        ]

    class UnicodeString(ctypes.Structure):
        _fields_ = [("length", w.USHORT), ("maximum_length", w.USHORT), ("buffer", Ptr)]

    class ObjectAttributes(ctypes.Structure):
        _fields_ = [
            ("length", w.ULONG), ("root", w.HANDLE), ("name", ctypes.POINTER(UnicodeString)),
            ("attributes", w.ULONG), ("security", Ptr), ("qos", Ptr),
        ]

    class IoStatus(ctypes.Structure):
        _fields_ = [("status", Ptr), ("information", Size)]

    class FileInformation(ctypes.Structure):
        _fields_ = [
            ("attributes", w.DWORD), ("created", w.FILETIME), ("accessed", w.FILETIME),
            ("written", w.FILETIME), ("volume", w.DWORD), ("size_high", w.DWORD),
            ("size_low", w.DWORD), ("links", w.DWORD), ("index_high", w.DWORD), ("index_low", w.DWORD),
        ]

    class RenameInformation(ctypes.Structure):
        _fields_ = [
            ("replace", w.ULONG), ("root", w.HANDLE), ("name_length", w.ULONG), ("name", w.WCHAR * 1),
        ]

    def _bind(library, name, result, *args):
        function = getattr(library, name)
        function.restype = result
        function.argtypes = args
        return function

    _bind(kernel, "CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, Ptr, w.DWORD, w.DWORD, w.HANDLE)
    _bind(kernel, "CloseHandle", w.BOOL, w.HANDLE)
    _bind(kernel, "LocalFree", Ptr, Ptr)
    _bind(kernel, "GetCurrentProcess", w.HANDLE)
    _bind(kernel, "GetDriveTypeW", w.UINT, w.LPCWSTR)
    _bind(kernel, "GetSystemDirectoryW", w.UINT, w.LPWSTR, w.UINT)
    _bind(kernel, "GetFileType", w.DWORD, w.HANDLE)
    _bind(kernel, "GetFileInformationByHandle", w.BOOL, w.HANDLE, ctypes.POINTER(FileInformation))
    _bind(kernel, "GetVolumeInformationByHandleW", w.BOOL, w.HANDLE, w.LPWSTR, w.DWORD, Ptr, Ptr, PULONG, w.LPWSTR, w.DWORD)
    _bind(kernel, "LockFileEx", w.BOOL, w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.DWORD, ctypes.POINTER(Overlapped))
    _bind(kernel, "UnlockFileEx", w.BOOL, w.HANDLE, w.DWORD, w.DWORD, w.DWORD, ctypes.POINTER(Overlapped))
    _bind(advapi, "OpenProcessToken", w.BOOL, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE))
    _bind(advapi, "GetTokenInformation", w.BOOL, w.HANDLE, w.DWORD, Ptr, w.DWORD, PULONG)
    _bind(advapi, "ConvertSidToStringSidW", w.BOOL, Ptr, ctypes.POINTER(Ptr))
    _bind(advapi, "ConvertStringSecurityDescriptorToSecurityDescriptorW", w.BOOL, w.LPCWSTR, w.DWORD, ctypes.POINTER(Ptr), Ptr)
    _bind(advapi, "GetSecurityInfo", w.DWORD, w.HANDLE, w.DWORD, w.DWORD, ctypes.POINTER(Ptr), Ptr, ctypes.POINTER(Ptr), Ptr, ctypes.POINTER(Ptr))
    _bind(advapi, "GetSecurityDescriptorControl", w.BOOL, Ptr, ctypes.POINTER(w.USHORT), PULONG)
    _bind(advapi, "SetSecurityDescriptorControl", w.BOOL, Ptr, w.USHORT, w.USHORT)
    _bind(advapi, "GetAce", w.BOOL, Ptr, w.DWORD, ctypes.POINTER(Ptr))
    _bind(advapi, "IsValidAcl", w.BOOL, Ptr)
    _bind(nt, "NtCreateFile", w.LONG, ctypes.POINTER(w.HANDLE), w.ULONG, ctypes.POINTER(ObjectAttributes),
          ctypes.POINTER(IoStatus), Ptr, w.ULONG, w.ULONG, w.ULONG, w.ULONG, Ptr, w.ULONG)
    _bind(nt, "NtSetInformationFile", w.LONG, w.HANDLE, ctypes.POINTER(IoStatus), Ptr, w.ULONG, w.ULONG)
    _bind(nt, "NtQueryDirectoryFile", w.LONG, w.HANDLE, w.HANDLE, Ptr, Ptr, ctypes.POINTER(IoStatus),
          Ptr, w.ULONG, w.ULONG, ctypes.c_ubyte, Ptr, ctypes.c_ubyte)
    _bind(nt, "RtlNtStatusToDosError", w.ULONG, w.LONG)

    READ = 0x120089  # FILE_GENERIC_READ
    WRITE = 0x120116  # FILE_GENERIC_WRITE
    DELETE = 0x10000
    READ_CONTROL = 0x20000
    WRITE_DAC = 0x40000
    SE_DACL_PROTECTED = 0x1000
    TRAVERSE = 0x20
    ALL_FILE_ACCESS = 0x1F01FF
    SHARE_READ_WRITE = 3
    SHARE_ALL = 7
    FILE_OPEN = 1
    FILE_CREATE = 2
    FILE_OPEN_IF = 3
    REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
    DIRECTORY = stat.FILE_ATTRIBUTE_DIRECTORY
    _DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\.|$)", re.IGNORECASE)

    def _check(ok):
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        return ok

    def _nt_check(status, path=None):
        if status >= 0:
            return
        error = nt.RtlNtStatusToDosError(status)
        if error in (2, 3):
            raise FileNotFoundError(errno.ENOENT, ctypes.FormatError(error), path)
        if error in (80, 183):
            raise FileExistsError(errno.EEXIST, ctypes.FormatError(error), path)
        raise ctypes.WinError(error)

    def _component(name):
        if (not name or name in (".", "..") or name[-1] in ". "
                or any(c in '<>:"/\\|?*' or ord(c) < 32 for c in name)
                or _DEVICE.match(name)):
            raise ValueError(f"invalid Windows path component: {name!r}")
        return name

    def _sid_string(sid):
        text = Ptr()
        _check(advapi.ConvertSidToStringSidW(sid, ctypes.byref(text)))
        try:
            return ctypes.wstring_at(text)
        finally:
            kernel.LocalFree(text)

    def user_identity():
        token = w.HANDLE()
        _check(advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)))
        try:
            size = w.ULONG()
            advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
            value = ctypes.create_string_buffer(size.value)
            _check(advapi.GetTokenInformation(token, 1, value, size, ctypes.byref(size)))
            return _sid_string(Ptr.from_buffer(value))
        finally:
            kernel.CloseHandle(token)

    @contextmanager
    def _security(directory, *, writable=True):
        descriptor = Ptr()
        rights = "FA" if writable else "FRFX"
        inherit = "OICI" if directory else ""
        sid = user_identity()
        sddl = f"O:{sid}D:P(A;{inherit};{rights};;;{sid})"
        _check(advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(descriptor), None))
        try:
            yield descriptor
        finally:
            kernel.LocalFree(descriptor)

    def _validate_private(handle, directory):
        owner, dacl, descriptor = Ptr(), Ptr(), Ptr()
        status = advapi.GetSecurityInfo(handle, 1, 5, ctypes.byref(owner), None,
                                        ctypes.byref(dacl), None, ctypes.byref(descriptor))
        if status:
            raise ctypes.WinError(status)
        try:
            control, revision = w.USHORT(), w.ULONG()
            _check(advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)))
            sid = user_identity()
            if owner and dacl and control.value & SE_DACL_PROTECTED and _sid_string(owner) == sid and advapi.IsValidAcl(dacl):
                header = ctypes.string_at(dacl, 8)
                if int.from_bytes(header[4:6], "little") == 1:
                    ace = Ptr()
                    _check(advapi.GetAce(dacl, 0, ctypes.byref(ace)))
                    kind, flags, size, rights = struct.unpack("<BBHI", ctypes.string_at(ace, 8))
                    if (kind == 0 and flags == (3 if directory else 0) and size >= 16
                            and rights == ALL_FILE_ACCESS and _sid_string(ace.value + 8) == sid):
                        return
            raise UnsafeStateError("private Windows state must be owned by and accessible only to the current user")
        finally:
            kernel.LocalFree(descriptor)

    def _information(handle):
        info = FileInformation()
        _check(kernel.GetFileInformationByHandle(handle, ctypes.byref(info)))
        return info

    def _validate_object(handle, name, *, directory, private, allow_reparse=False, single_link=True):
        info = _information(handle)
        if ((info.attributes & REPARSE and not allow_reparse)
                or (directory is not None and bool(info.attributes & DIRECTORY) != directory)
                or kernel.GetFileType(handle) != 1
                or (single_link and not info.attributes & DIRECTORY and info.links != 1)):
            raise UnsafeStateError(f"unexpected Windows filesystem object: {name}")
        if private:
            _validate_private(handle, directory)
        return info

    @contextmanager
    def _open_relative(parent, name, access, *, directory=None, disposition=FILE_OPEN,
                       private=False, allow_reparse=False, share=SHARE_READ_WRITE, single_link=True,
                       descriptor=None):
        _component(name)
        buffer = ctypes.create_unicode_buffer(name)
        length = len(name.encode("utf-16-le"))
        if length > 65532:
            raise ValueError("Windows path component is too long")
        native_name = UnicodeString(length, length + 2, ctypes.cast(buffer, Ptr))
        options = 0x00200020  # FILE_OPEN_REPARSE_POINT | FILE_SYNCHRONOUS_IO_NONALERT
        if directory is not None:
            options |= 1 if directory else 0x40
        handle = w.HANDLE()
        with ExitStack() as stack:
            security = stack.enter_context(_security(directory)) if private and disposition != FILE_OPEN else descriptor
            attributes = ObjectAttributes(ctypes.sizeof(ObjectAttributes), parent, ctypes.pointer(native_name),
                                          0x40, security, None)  # OBJ_CASE_INSENSITIVE
            checked_access = access | 0x100080  # SYNCHRONIZE | FILE_READ_ATTRIBUTES
            if private:
                checked_access |= READ_CONTROL
            status = nt.NtCreateFile(ctypes.byref(handle), checked_access, ctypes.byref(attributes),
                                     ctypes.byref(IoStatus()), None, 0x80, share, disposition, options, None, 0)
            _nt_check(status, name)
            stack.callback(kernel.CloseHandle, handle)
            _validate_object(handle, name, directory=directory, private=private,
                             allow_reparse=allow_reparse, single_link=single_link)
            yield handle

    def extended_path(path):
        value = str(path)
        return Path(value if value.startswith(_DOS_PREFIXES[0]) else _DOS_PREFIXES[0] + value)

    def validate_snapshot_path(parts, seen):
        for index, name in enumerate(parts, 1):
            _component(name)
            if re.fullmatch(r"[^.]*~[0-9]+(?:\..*)?", name):
                raise ValueError(f"Git snapshot path resembles a Windows short name: {name}")
            key = tuple(part.casefold() for part in parts[:index])
            value = (tuple(parts[:index]), index == len(parts))
            if key in seen and (seen[key] != value or value[1]):
                raise ValueError(f"Git snapshot paths collide on Windows: {'/'.join(parts)}")
            seen[key] = value

    @contextmanager
    def open_directory(path, *, create=False, private=False, write=False):
        """Open each child from its parent handle and retain the ancestor handles."""
        path = Path(path)
        if not path.is_absolute():
            raise OSError(f"expected an absolute Windows directory: {path}")
        # Resolve profile or project aliases in ancestors while checking the leaf.
        if path.name:
            path = path.parent.resolve() / path.name
        root = path.anchor
        if root.startswith("\\\\?\\") and re.fullmatch(r"[a-zA-Z]:\\", root[4:]):
            path = Path(str(path)[4:])
            root = path.anchor
        if not (
            re.fullmatch(r"[a-zA-Z]:\\", root)
            or re.fullmatch(r"\\\\\?\\Volume\{[a-fA-F0-9-]+\}\\", root)
        ) or kernel.GetDriveTypeW(root) not in (2, 3):
            raise OSError(f"expected a local Windows volume: {path}")
        device_root = root if root.startswith("\\\\?\\") else "\\\\?\\" + root
        with ExitStack() as stack:
            parent = kernel.CreateFileW(device_root, TRAVERSE | 0x100080, SHARE_READ_WRITE, None,
                                        3, 0x02200000, None)
            _check(parent != INVALID_HANDLE)
            stack.callback(kernel.CloseHandle, parent)
            features = w.ULONG()
            _check(kernel.GetVolumeInformationByHandleW(parent, None, 0, None, None, ctypes.byref(features), None, 0))
            if private and not features.value & 8:  # FILE_PERSISTENT_ACLS
                raise OSError(f"Windows filesystem has no persistent ACL support: {path}")
            if private and len(path.parts) == 1:
                raise OSError("the volume root cannot be used as private state")
            for number, name in enumerate(path.parts[1:], 2):
                leaf = number == len(path.parts)
                access = (READ | TRAVERSE) if leaf else TRAVERSE
                if leaf and write:
                    access |= WRITE
                parent = stack.enter_context(_open_relative(
                    parent, name, access, directory=True, private=private and leaf,
                    disposition=FILE_OPEN_IF if create else FILE_OPEN,
                ))
            yield parent

    def directory_identity(handle):
        info = _information(handle)
        return info.volume, (info.index_high << 32) | info.index_low

    def list_directory(handle):
        buffer = ctypes.create_string_buffer(16384)
        restart = True
        names = []
        while True:
            result = IoStatus()
            status = nt.NtQueryDirectoryFile(handle, None, None, None, ctypes.byref(result), buffer,
                                             len(buffer), 12, False, None, restart)  # FileNamesInformation
            if status & 0xFFFFFFFF == 0x80000006:  # STATUS_NO_MORE_FILES
                return names
            _nt_check(status)
            restart = False
            offset = 0
            while offset < result.information:
                next_offset, _, size = struct.unpack_from("<III", buffer, offset)
                name = bytes(buffer[offset + 12:offset + 12 + size]).decode("utf-16-le")
                if name not in (".", ".."):
                    names.append(name)
                if not next_offset:
                    break
                offset += next_offset

    def _duplicate(handle, *, inherit=False):
        duplicate = w.HANDLE()
        process = kernel.GetCurrentProcess()
        _check(kernel.DuplicateHandle(process, handle, process, ctypes.byref(duplicate), 0, inherit, 2))
        return duplicate

    _bind(kernel, "DuplicateHandle", w.BOOL, w.HANDLE, w.HANDLE, w.HANDLE, ctypes.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD)

    def _descriptor(handle, flags):
        duplicate = _duplicate(handle)
        try:
            return msvcrt.open_osfhandle(duplicate.value, flags | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle(duplicate)
            raise

    def open_file(parent, name, flags, *, private=False, single_link=True, share=SHARE_READ_WRITE):
        access = READ if flags & os.O_WRONLY == 0 else READ_CONTROL
        if flags & (os.O_WRONLY | os.O_RDWR):
            access |= WRITE
        if flags & os.O_EXCL:
            disposition = FILE_CREATE
        elif flags & os.O_CREAT:
            disposition = FILE_OPEN_IF
        else:
            disposition = FILE_OPEN
        with _open_relative(parent, name, access, directory=False, disposition=disposition,
                            private=private, single_link=single_link, share=share) as handle:
            fd = _descriptor(handle, flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND))
            if flags & os.O_TRUNC:
                try:
                    os.ftruncate(fd, 0)
                except BaseException:
                    os.close(fd)
                    raise
            return fd

    def _rename(handle, parent, name, *, replace=False):
        encoded = _component(name).encode("utf-16-le")
        start = RenameInformation.name.offset
        buffer = ctypes.create_string_buffer(max(start + len(encoded), ctypes.sizeof(RenameInformation)))
        info = RenameInformation.from_buffer(buffer)
        info.replace = replace
        info.root = parent.value if isinstance(parent, w.HANDLE) else parent
        info.name_length = len(encoded)
        buffer[start:start + len(encoded)] = encoded
        _nt_check(nt.NtSetInformationFile(handle, ctypes.byref(IoStatus()), buffer, len(buffer), 10), name)

    def _delete(handle):
        pending = ctypes.c_ubyte(1)
        _nt_check(nt.NtSetInformationFile(handle, ctypes.byref(IoStatus()), ctypes.byref(pending), 1, 13))

    def remove_file(parent, name):
        with _open_relative(parent, name, READ_CONTROL | DELETE, directory=False, private=True) as handle:
            _delete(handle)

    @contextmanager
    def staging_file(parent, name, *, mode="wb", replace=True):
        temp = f".{uuid.uuid4().hex}.tmp"
        with _open_relative(parent, temp, WRITE | DELETE, directory=False, private=True,
                            disposition=FILE_CREATE) as handle:
            try:
                with os.fdopen(_descriptor(handle, os.O_WRONLY), mode,
                               **({} if "b" in mode else {"encoding": "utf-8"})) as stream:
                    yield stream
                    stream.flush()
                    os.fsync(stream.fileno())
                _rename(handle, parent, name, replace=replace)
            except BaseException:
                _delete(handle)
                raise

    def private_mkdir(path):
        with open_directory(path, create=True, private=True):
            pass

    def private_tempdir(parent, prefix):
        with open_directory(parent, private=True) as directory:
            name = prefix + uuid.uuid4().hex
            with _open_relative(directory, name, READ | TRAVERSE, private=True, directory=True, disposition=FILE_CREATE):
                return Path(parent) / name

    def path_open(path, flags, *, private=False, single_link=True, share=SHARE_READ_WRITE):
        path = Path(path)
        with open_directory(path.parent, private=private) as directory:
            return open_file(directory, path.name, flags, private=private, single_link=single_link, share=share)

    class JobBasicLimits(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong), ("flags", w.DWORD),
            ("working_set_min", Size), ("working_set_max", Size), ("active_process_limit", w.DWORD),
            ("affinity", Size), ("priority_class", w.DWORD), ("scheduling_class", w.DWORD),
        ]

    class JobLimits(ctypes.Structure):
        _fields_ = [
            ("basic", JobBasicLimits), ("io", ctypes.c_ulonglong * 6), ("process_memory", Size),
            ("job_memory", Size), ("peak_process_memory", Size), ("peak_job_memory", Size),
        ]

    class StartupInfo(ctypes.Structure):
        _fields_ = [
            ("size", w.DWORD), ("reserved", Ptr), ("desktop", Ptr), ("title", Ptr),
            ("x", w.DWORD), ("y", w.DWORD), ("x_size", w.DWORD), ("y_size", w.DWORD),
            ("x_chars", w.DWORD), ("y_chars", w.DWORD), ("fill", w.DWORD), ("flags", w.DWORD),
            ("show", w.WORD), ("reserved_size", w.WORD), ("reserved2", Ptr),
            ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
        ]

    class StartupInfoEx(ctypes.Structure):
        _fields_ = [("base", StartupInfo), ("attributes", Ptr)]

    class ProcessInformation(ctypes.Structure):
        _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]

    _bind(kernel, "CreateJobObjectW", w.HANDLE, Ptr, w.LPCWSTR)
    _bind(kernel, "SetInformationJobObject", w.BOOL, w.HANDLE, ctypes.c_int, Ptr, w.DWORD)
    _bind(kernel, "TerminateJobObject", w.BOOL, w.HANDLE, w.UINT)
    _bind(kernel, "InitializeProcThreadAttributeList", w.BOOL, Ptr, w.DWORD, w.DWORD, ctypes.POINTER(Size))
    _bind(kernel, "UpdateProcThreadAttribute", w.BOOL, Ptr, w.DWORD, Size, Ptr, Size, Ptr, Ptr)
    _bind(kernel, "DeleteProcThreadAttributeList", None, Ptr)
    _bind(kernel, "CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, Ptr, Ptr, w.BOOL, w.DWORD, Ptr,
          w.LPCWSTR, ctypes.POINTER(StartupInfoEx), ctypes.POINTER(ProcessInformation))
    _bind(kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    _bind(kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
    _bind(kernel, "GetExitCodeProcess", w.BOOL, w.HANDLE, ctypes.POINTER(w.DWORD))
    _bind(kernel, "OpenThread", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    _bind(kernel, "CancelSynchronousIo", w.BOOL, w.HANDLE)

    def pid_exists(pid):
        handle = kernel.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
        if not handle:
            error = ctypes.get_last_error()
            if error == 87:  # ERROR_INVALID_PARAMETER
                return False
            if error == 5:  # ERROR_ACCESS_DENIED
                return True
            raise ctypes.WinError(error)
        try:
            state = kernel.WaitForSingleObject(handle, 0)
            if state == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
            return state == 258  # WAIT_TIMEOUT
        finally:
            kernel.CloseHandle(handle)

    def cancel_pipe_io(thread):
        if thread.native_id is None or not thread.is_alive():
            return
        handle = kernel.OpenThread(1, False, thread.native_id)  # THREAD_TERMINATE
        if handle:
            try:
                kernel.CancelSynchronousIo(handle)
            finally:
                kernel.CloseHandle(handle)

    @contextmanager
    def _process_attributes(job, standard_handles):
        count = 2 if standard_handles else 1
        size = Size()
        kernel.InitializeProcThreadAttributeList(None, count, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(size.value)
        _check(kernel.InitializeProcThreadAttributeList(buffer, count, 0, ctypes.byref(size)))
        try:
            jobs = (w.HANDLE * 1)(job)
            _check(kernel.UpdateProcThreadAttribute(buffer, 0, 0x2000D, jobs, ctypes.sizeof(jobs), None, None))
            if standard_handles:
                handles = (w.HANDLE * len(standard_handles))(*(handle.value for handle in standard_handles))
                _check(kernel.UpdateProcThreadAttribute(buffer, 0, 0x20002, handles, ctypes.sizeof(handles), None, None))
            yield ctypes.cast(buffer, Ptr)
        finally:
            kernel.DeleteProcThreadAttributeList(buffer)

    def _child_stream(stack, mode, setting, number):
        if setting == subprocess.PIPE:
            source, sink = os.pipe()
            parent, child = (sink, source) if number == 0 else (source, sink)
            stack.callback(os.close, child)
            try:
                stream = os.fdopen(parent, "wb" if number == 0 else "rb", buffering=0)
            except BaseException:
                os.close(parent)
                raise
            try:
                handle = _duplicate(msvcrt.get_osfhandle(child), inherit=True)
            except BaseException:
                stream.close()
                raise
        else:
            stream = None
            if setting == subprocess.DEVNULL:
                descriptor = os.open(os.devnull, mode | os.O_BINARY)
                stack.callback(os.close, descriptor)
            else:
                descriptor = number if setting is None else _fd(setting)
            handle = _duplicate(msvcrt.get_osfhandle(descriptor), inherit=True)
        stack.callback(kernel.CloseHandle, handle)
        return stream, handle

    import json
    import shutil
    import threading
    import time

    _NPM_PACKAGES = {
        "codex": ("@openai", "codex"),
        "claude": ("@anthropic-ai", "claude-code"),
        "agy": ("@google", "antigravity"),
    }

    def executable_words(words, env=None):
        words = [os.fsdecode(word) for word in words]
        search_path = (env or os.environ).get("PATH", os.defpath)
        candidates = [segment.strip('"') for segment in search_path.split(os.pathsep)]
        name = Path(words[0])
        if name.is_absolute():
            executable = name
        else:
            if len(name.parts) != 1:
                raise OSError(f"expected a command name or an absolute executable: {name}")
            executable = next((Path(folder) / (str(name) + suffix)
                               for folder in candidates if Path(folder).is_absolute()
                               for suffix in ((".exe", ".cmd") if not name.suffix else ("",))
                               if (Path(folder) / (str(name) + suffix)).is_file()), None)
        if executable is None or not executable.is_file():
            raise FileNotFoundError(errno.ENOENT, "executable not found", words[0])
        if executable.suffix.lower() == ".exe":
            return [str(executable), *words[1:]]
        command_name = executable.stem.lower()
        package = _NPM_PACKAGES.get(command_name)
        if executable.suffix.lower() != ".cmd" or package is None:
            raise OSError(f"install the native .exe or a supported npm launcher for {executable.stem}; cannot launch {executable}")
        root = (executable.parent / "node_modules").joinpath(*package).resolve(strict=True)
        manifest = json.loads((root / "package.json").read_text(encoding="utf-8"))
        if manifest.get("name") != "/".join(package):
            raise OSError(f"unexpected npm package behind {executable}")
        entries = manifest.get("bin")
        if isinstance(entries, dict):
            entries = entries.get(command_name)
        if not isinstance(entries, str):
            raise OSError(f"the npm package behind {executable} has no matching bin entry")
        entry = (root / entries).resolve(strict=True)
        if not entry.is_relative_to(root) or not entry.is_file():
            raise OSError(f"the npm entry point is outside its package: {entry}")
        node = executable.parent / "node.exe"
        if not node.is_file():
            node = Path(executable_words(["node.exe"], env)[0])
        return [str(node), str(entry), *words[1:]]

    class JobProcess:
        """Popen operations used by commands that require job lifetime control."""

        def __init__(self, args, *, stdin=None, stdout=None, stderr=None, cwd=None, env=None,
                     text=False, encoding=None, errors=None, bufsize=-1):
            self.args = args
            self.returncode = None
            self.pid = None
            self.stdin = self.stdout = self.stderr = None
            self._workers = None
            self._handle = self._job = None
            self._killed = False
            self._encoding = (encoding or "utf-8") if text or encoding or errors else None
            self._errors = errors
            words = executable_words(args, env)
            command = ctypes.create_unicode_buffer(subprocess.list2cmdline(words))
            environment = None
            if env is not None:
                values = [f"{key}={value}" for key, value in sorted(env.items(), key=lambda item: item[0].upper())]
                environment = ctypes.create_unicode_buffer("\0".join(values) + "\0\0")
            self._job = _check(kernel.CreateJobObjectW(None, None))
            try:
                limits = JobLimits()
                limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                _check(kernel.SetInformationJobObject(self._job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
                with ExitStack() as stack:
                    self.stdin, child_in = _child_stream(stack, os.O_RDONLY, stdin, 0)
                    self.stdout, child_out = _child_stream(stack, os.O_WRONLY, stdout, 1)
                    if stderr == subprocess.STDOUT:
                        child_err = child_out
                    else:
                        self.stderr, child_err = _child_stream(stack, os.O_WRONLY, stderr, 2)
                    std_handles = [child_in, child_out]
                    if child_err != child_out:
                        std_handles.append(child_err)
                    with _process_attributes(self._job, std_handles) as attributes:
                        startup = StartupInfoEx()
                        startup.attributes = attributes
                        startup.base.size = ctypes.sizeof(StartupInfoEx)
                        startup.base.flags = 0x100  # STARTF_USESTDHANDLES
                        startup.base.stdin = child_in
                        startup.base.stdout = child_out
                        startup.base.stderr = child_err
                        process = ProcessInformation()
                        _check(kernel.CreateProcessW(words[0], command, None, None, True, 0x80400,
                                                     environment, os.fspath(cwd) if cwd is not None else None,
                                                     ctypes.byref(startup), ctypes.byref(process)))
                        kernel.CloseHandle(process.thread)
                        self._handle, self.pid = process.process, process.pid
            except BaseException:
                self.close()
                raise

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

        def poll(self):
            if self.returncode is None and self._handle is not None:
                state = kernel.WaitForSingleObject(self._handle, 0)
                if state == 0xFFFFFFFF:
                    raise ctypes.WinError(ctypes.get_last_error())
                if state == 0:
                    exit_code = w.DWORD()
                    _check(kernel.GetExitCodeProcess(self._handle, ctypes.byref(exit_code)))
                    self.returncode = exit_code.value
            return self.returncode

        def wait(self, timeout=None):
            code = self.poll()
            if code is not None:
                return code
            milliseconds = 0xFFFFFFFF if timeout is None else min(0xFFFFFFFE, max(0, int(timeout * 1000)))
            state = kernel.WaitForSingleObject(self._handle, milliseconds)
            if state == 258:
                raise subprocess.TimeoutExpired(self.args, timeout)
            if state == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error())
            return self.poll()

        def kill(self):
            if self._job is not None and not self._killed:
                _check(kernel.TerminateJobObject(self._job, 1))
                self._killed = True

        def close(self):
            if self._job is not None:
                kernel.CloseHandle(self._job)
                self._job = None
            if self._workers:
                for worker in self._workers:
                    cancel_pipe_io(worker)
                    worker.join(0.25)
            if self._handle is not None:
                kernel.CloseHandle(self._handle)
                self._handle = None
            for stream in (self.stdin, self.stdout, self.stderr):
                if stream is not None:
                    stream.close()

        def communicate(self, input=None, timeout=None):
            if self._workers is None:
                self._data = {}
                self._workers = []
                for key in ("stdout", "stderr"):
                    stream = getattr(self, key)
                    if stream is not None:
                        worker = threading.Thread(target=self._read, args=(key, stream), daemon=True)
                        self._workers.append(worker)
                        worker.start()
                if self.stdin is not None:
                    payload = input.encode(self._encoding, self._errors or "strict") if isinstance(input, str) else input
                    worker = threading.Thread(target=self._write, args=(payload,), daemon=True)
                    self._workers.append(worker)
                    worker.start()
            deadline = None if timeout is None else time.monotonic() + timeout
            for worker in self._workers:
                worker.join(None if deadline is None else max(0, deadline - time.monotonic()))
                if worker.is_alive():
                    raise subprocess.TimeoutExpired(self.args, timeout)
            self.wait(None if deadline is None else max(0, deadline - time.monotonic()))
            return self._data.get("stdout"), self._data.get("stderr")

        def _read(self, key, stream):
            try:
                data = stream.readall()
            except OSError:
                data = b""
            if self._encoding:
                data = data.decode(self._encoding, self._errors or "strict").replace("\r\n", "\n").replace("\r", "\n")
            self._data[key] = data

        def _write(self, payload):
            try:
                remaining = memoryview(payload or b"")
                while remaining:
                    remaining = remaining[self.stdin.write(remaining):]
            except OSError:
                pass
            finally:
                self.stdin.close()

    def private_tempfile(parent, prefix, suffix=""):
        with open_directory(parent, private=True) as directory:
            for _ in range(16):
                name = f"{prefix}{uuid.uuid4().hex}{suffix}"
                try:
                    fd = open_file(directory, name, os.O_CREAT | os.O_EXCL | os.O_RDWR, private=True)
                except FileExistsError:
                    continue
                return fd, str(Path(parent) / name)
        raise FileExistsError(f"could not allocate a private temporary file in {parent}")

    def append_git_excludes(exclude, entries):
        with open_directory(exclude.parent, create=True, write=True) as directory:
            lock_fd = open_file(directory, "exclude.claude-skills.lock", os.O_RDWR | os.O_CREAT)
            with os.fdopen(lock_fd, "r+b") as lock_file:
                lock(lock_file)
                fd = open_file(directory, exclude.name, os.O_APPEND | os.O_RDWR | os.O_CREAT)
                with os.fdopen(fd, "a+b") as stream:
                    stream.seek(0)
                    contents = stream.read()
                    missing = [line for line in entries if line not in contents.splitlines()]
                    if missing:
                        separator = b"\n" if contents and not contents.endswith(b"\n") else b""
                        stream.write(separator + b"\n".join(missing) + b"\n")

    def private_write(path, text):
        with open_directory(path.parent, private=True, write=True) as directory:
            with staging_file(directory, path.name, mode="w") as stream:
                stream.write(text)

    def private_read(path):
        with os.fdopen(path_open(path, os.O_RDONLY, private=True, share=SHARE_ALL), encoding="utf-8") as stream:
            return stream.read()

    def private_remove(path):
        with open_directory(path.parent, private=True, write=True) as directory:
            remove_file(directory, path.name)

    _bind(kernel, "DeviceIoControl", w.BOOL, w.HANDLE, w.DWORD, Ptr, w.DWORD, Ptr, w.DWORD, PULONG, Ptr)
    _bind(advapi, "SetSecurityInfo", w.DWORD, w.HANDLE, w.DWORD, w.DWORD, Ptr, Ptr, Ptr, Ptr)
    _bind(advapi, "GetSecurityDescriptorDacl", w.BOOL, Ptr, ctypes.POINTER(w.BOOL), ctypes.POINTER(Ptr),
          ctypes.POINTER(w.BOOL))

    def stage_settings_file(path):
        """Create an empty sibling with the existing settings file's DACL."""
        name = f".{path.name}.{uuid.uuid4().hex}.tmp"
        with open_directory(path.parent.resolve()) as parent, ExitStack() as stack:
            source = stack.enter_context(_open_relative(
                parent, path.name, READ_CONTROL, directory=False, share=SHARE_ALL, single_link=False,
            ))
            descriptor = Ptr()
            # Request the DACL alone. The replacement gets its owner from the caller.
            result = advapi.GetSecurityInfo(source, 1, 4, None, None, None, None, ctypes.byref(descriptor))
            if result:
                raise ctypes.WinError(result)
            stack.callback(kernel.LocalFree, descriptor)
            # Windows would otherwise merge the parent's inheritable ACEs at creation.
            _check(advapi.SetSecurityDescriptorControl(descriptor, SE_DACL_PROTECTED, SE_DACL_PROTECTED))
            with _open_relative(parent, name, WRITE | DELETE, directory=False, disposition=FILE_CREATE,
                                descriptor=descriptor) as replacement:
                try:
                    fd = _descriptor(replacement, os.O_WRONLY)
                except BaseException:
                    _delete(replacement)
                    raise
                return fd, str(path.with_name(name))

    def set_snapshot_writable(path, writable):
        with open_directory(path.parent) as parent:
            with _open_relative(parent, path.name, READ_CONTROL | WRITE_DAC, directory=path.is_dir()) as handle:
                with _security(path.is_dir(), writable=writable) as descriptor:
                    present, defaulted, dacl = w.BOOL(), w.BOOL(), Ptr()
                    _check(advapi.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present),
                                                            ctypes.byref(dacl), ctypes.byref(defaulted)))
                    result = advapi.SetSecurityInfo(handle, 1, 0x80000004, None, None, dacl, None)
                    if result:
                        raise ctypes.WinError(result)

    MOUNT_POINT_TAG = 0xA0000003
    SYMLINK_TAG = 0xA000000C
    _DOS_PREFIXES = ("\\\\?\\", "\\??\\")

    def _link_target(handle):
        buffer = ctypes.create_string_buffer(16384)
        size = w.ULONG()
        if not kernel.DeviceIoControl(handle, 0x900A8, None, 0, buffer, len(buffer), ctypes.byref(size), None):
            if ctypes.get_last_error() == 4390:  # ERROR_NOT_A_REPARSE_POINT
                return None
            raise ctypes.WinError(ctypes.get_last_error())
        tag, _, _, offset, length = struct.unpack_from("<IHHHH", buffer)
        if tag not in (MOUNT_POINT_TAG, SYMLINK_TAG):
            return None
        start = (20 if tag == SYMLINK_TAG else 16) + offset
        if start + length > size.value:
            raise OSError("invalid Windows reparse data")
        name = buffer.raw[start:start + length].decode("utf-16-le")
        return Path(next((name[len(prefix):] for prefix in _DOS_PREFIXES if name.startswith(prefix)), name))

    def link_target(path):
        try:
            with open_directory(path.parent) as parent, _open_relative(parent, path.name, READ, allow_reparse=True) as link:
                return _link_target(link)
        except FileNotFoundError:
            return None

    def _create_junction(parent, name, target):
        target = str(target)
        substitute = ("\\??\\" + target).encode("utf-16-le")
        display = target.encode("utf-16-le")
        payload = struct.pack("<HHHH", 0, len(substitute), len(substitute) + 2, len(display))
        payload += substitute + b"\0\0" + display + b"\0\0"
        data = ctypes.create_string_buffer(struct.pack("<IHH", MOUNT_POINT_TAG, len(payload), 0) + payload)
        with _open_relative(parent, name, READ | WRITE | DELETE, directory=True, disposition=FILE_CREATE) as handle:
            try:
                _check(kernel.DeviceIoControl(handle, 0x900A4, data, len(data) - 1, None, 0,
                                               ctypes.byref(w.ULONG()), None))
            except BaseException:
                _delete(handle)
                raise

    def create_directory_link(directory, name, target):
        target = Path(target)
        if not re.fullmatch(r"[a-zA-Z]:\\", target.anchor):
            raise OSError(f"expected a local absolute junction target: {target}")
        with open_directory(directory, create=True, write=True) as parent:
            try:
                (directory / name).symlink_to(target, target_is_directory=True)
            except OSError as error:
                if getattr(error, "winerror", None) != 1314:  # ERROR_PRIVILEGE_NOT_HELD
                    raise
                _create_junction(parent, name, target)

    def _remove_link(parent, name, expected):
        with _open_relative(parent, name, READ | DELETE, allow_reparse=True) as handle:
            if _link_target(handle) != Path(expected):
                raise OSError(f"{name} changed while installing; rerun install")
            _delete(handle)

    def remove_link(path, expected):
        with open_directory(path.parent, write=True) as parent:
            _remove_link(parent, path.name, expected)

    def replace_directory_link(path, target, previous=None):
        if previous is None:
            create_directory_link(path.parent, path.name, target)
            return
        stage = f".skills-link-{uuid.uuid4().hex}"
        with open_directory(path.parent, write=True) as parent:
            create_directory_link(path.parent, stage, target)
            try:
                with _open_relative(parent, stage, READ | DELETE, allow_reparse=True) as handle:
                    if _link_target(handle) != Path(target):
                        raise OSError(f"staged skill link changed: {path}")
                    _remove_link(parent, path.name, previous)
                    _rename(handle, parent, path.name)
            finally:
                try:
                    _remove_link(parent, stage, target)
                except FileNotFoundError:
                    pass

    import winreg

    LEGACY_LAUNCHER_MARKER = b"@rem managed by claude-skills"
    LAUNCHER_MARKER = b"claude-skills xreview launcher v1"

    def _console_launcher():
        names = {"win32": "t32.exe", "win-amd64": "t64.exe", "win-arm64": "t64-arm.exe"}
        name = names.get(sysconfig.get_platform())
        if name is None:
            raise OSError("the installed Python architecture has no supported xreview launcher")
        try:
            bundles = importlib.resources.files("ensurepip").joinpath("_bundled")
            wheel = next(item for item in bundles.iterdir() if item.name.startswith("pip-") and item.name.endswith(".whl"))
            with wheel.open("rb") as stream, zipfile.ZipFile(stream) as archive:
                return archive.read(f"pip/_vendor/distlib/{name}")
        except (ImportError, OSError, StopIteration, KeyError, zipfile.BadZipFile):
            pass
        try:
            return importlib.resources.files("pip._vendor.distlib").joinpath(name).read_bytes()
        except (ImportError, OSError) as error:
            raise OSError("the CPython installation has no bundled Windows console launcher; use the standard CPython installer") from error

    def xreview_launcher(script):
        # The console stub passes the original Windows argument string to Python.
        executable = _console_launcher()
        command = f'#!"{sys.executable}" -I -X utf8\n'.encode("utf-8")
        bootstrap = (
            "import runpy, sys\n"
            f"sys.argv[0] = {str(script)!r}\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n"
        )
        payload = io.BytesIO()
        with zipfile.ZipFile(payload, "w") as archive:
            archive.comment = LAUNCHER_MARKER
            archive.writestr(zipfile.ZipInfo("__main__.py"), bootstrap)
        return executable + command + payload.getvalue()

    def is_xreview_launcher(data):
        if not data.startswith(b"MZ"):
            return False
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                return archive.comment == LAUNCHER_MARKER and archive.namelist() == ["__main__.py"]
        except (zipfile.BadZipFile, ValueError):
            return False

    def _launcher_contents(directory, name):
        try:
            with _open_relative(directory, name, READ, directory=False) as handle:
                with os.fdopen(_descriptor(handle, os.O_RDONLY), "rb") as stream:
                    return stream.read(1024 * 1024 + 1)
        except FileNotFoundError:
            return None

    def launcher_contents(path):
        try:
            with open_directory(path.parent) as directory:
                return _launcher_contents(directory, path.name)
        except FileNotFoundError:
            return None

    def write_xreview_launcher(path, previous, wanted, legacy, legacy_contents):
        with open_directory(path.parent, create=True, write=True) as directory, ExitStack() as stack:
            if _launcher_contents(directory, path.name) != previous:
                raise OSError(f"{path} changed while installing; rerun install")
            old_shim = None
            if legacy_contents is not None:
                old_shim = stack.enter_context(_open_relative(
                    directory, legacy.name, READ | DELETE, directory=False, share=1,
                ))
                with os.fdopen(_descriptor(old_shim, os.O_RDONLY), "rb") as stream:
                    if stream.read(len(legacy_contents) + 1) != legacy_contents:
                        raise OSError(f"{legacy} changed while installing; rerun install")
                if _information(old_shim).attributes & stat.FILE_ATTRIBUTE_READONLY:
                    raise OSError(f"{legacy} is read-only; left alone")
            elif _launcher_contents(directory, legacy.name) is not None:
                raise OSError(f"{legacy} changed while installing; rerun install")
            if previous != wanted:
                with staging_file(directory, path.name, replace=previous is not None) as stream:
                    stream.write(wanted)
            if old_shim is not None:
                _delete(old_shim)

    def _read_user_path(key):
        try:
            return winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return "", winreg.REG_EXPAND_SZ

    def user_path_with(key, directory):
        value, kind = _read_user_path(key)
        if not isinstance(value, str) or kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ):
            raise ValueError("HKCU Environment Path must be a string")
        expected = os.path.normcase(os.path.normpath(directory))
        for item in value.split(os.pathsep):
            if kind == winreg.REG_EXPAND_SZ:
                item = winreg.ExpandEnvironmentStrings(item)
            if item and os.path.normcase(os.path.normpath(item.strip('"'))) == expected:
                return value, value, kind
        return value, os.pathsep.join(part for part in (value, str(directory)) if part), kind

    def path_needs_update(directory):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            old, new, _ = user_path_with(key, directory)
            return old != new

    def update_user_path(directory):
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", access=winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            old, new, kind = user_path_with(key, directory)
            if old == new:
                return
            winreg.SetValueEx(key, "Path", 0, kind, new)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        broadcast = _bind(user32, "SendMessageTimeoutW", Ptr, w.HWND, w.UINT, Size, w.LPCWSTR,
                          w.UINT, w.UINT, ctypes.POINTER(Size))
        broadcast(0xFFFF, 0x1A, 0, "Environment", 2, 1000, ctypes.byref(Size()))

    import queue
    from types import SimpleNamespace

    class ReviewPipes:
        """Bridge process pipes into the review loop's readiness polling."""

        def __init__(self, process, payload):
            self.process = process
            self.payload = payload
            self.chunks = queue.Queue(maxsize=16)
            self.stop = threading.Event()
            self.ready = None
            self.eof = False

        def __enter__(self):
            reader = threading.Thread(target=self._receive, daemon=True)
            self.workers = [reader]
            if self.payload is not None:
                self.workers.append(threading.Thread(target=self.process._write, args=(self.payload,), daemon=True))
            for worker in self.workers:
                worker.start()
            return self

        def _receive(self):
            try:
                while not self.stop.is_set():
                    data = self.process.stdout.read(65536)
                    if not data:
                        break
                    self._queue(data)
            except OSError:
                pass
            finally:
                self._queue(b"")

        def _queue(self, data):
            while not self.stop.is_set():
                try:
                    self.chunks.put(data, timeout=0.05)
                    return
                except queue.Full:
                    continue

        def read(self, limit):
            if self.ready is None:
                try:
                    self.ready = self.chunks.get_nowait()
                except queue.Empty as error:
                    raise BlockingIOError from error
            data, leftover = self.ready[:limit], self.ready[limit:]
            self.ready = leftover or None
            return data

        def unregister(self, _file):
            self.eof = True

        def select(self, timeout):
            if self.eof:
                self.stop.wait(timeout)
                return []
            if self.ready is None:
                try:
                    self.ready = self.chunks.get(timeout=timeout)
                except queue.Empty:
                    return []
            return [(SimpleNamespace(fileobj=self.process.stdout), 1)]

        def __exit__(self, *exc):
            self.stop.set()
            self.process.kill()
            for worker in self.workers:
                cancel_pipe_io(worker)
                worker.join(0.25)
