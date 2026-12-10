"""Owned process groups for Bandaoke Supervisor (Windows 10/11, stdlib only).

A process is attached to its named Windows Job during CreateProcess, before
its initial thread runs. Only explicit owned-job termination closes children.
Closing the supervisor's handles does not kill a running performance.

The POSIX implementation exists for automated lifecycle tests. Production
integration targets Windows; surviving POSIX groups are never adopted.
"""
from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import subprocess
import threading
import time
import uuid
from typing import Mapping, Sequence


class OwnershipError(RuntimeError):
    """Ownership could not be proved; no unrelated process was touched."""


class OwnershipGone(OwnershipError):
    """Windows positively reports the recorded Job is absent in this session."""


class OwnedProcess:
    """Interface returned by launch_owned and verified adopt_owned."""

    pid: int
    creation_time: int
    job_name: str

    def poll(self):
        raise NotImplementedError

    def wait(self, timeout=None):
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        while True:
            result = self.poll()
            if result is not None:
                return result
            if deadline is not None and time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired(str(self.pid), timeout)
            time.sleep(.05)

    def tree_alive(self):
        return bool(self.active_pids())

    def browser_close(self, timeout=5):
        """Ask owned GUI windows to close; never force termination here."""
        self.request_close_windows()
        deadline = time.monotonic() + max(0, timeout)
        while self.tree_alive():
            if time.monotonic() >= deadline:
                return False
            time.sleep(.05)
        return True

    def close(self):
        """Release supervisor handles only; running children survive."""
        raise NotImplementedError


def _validate_launch(argv, cwd, env):
    if isinstance(argv, (str, bytes)) or not argv:
        raise ValueError('argv must be a non-empty argument list, never a shell command.')
    argv = [os.fspath(item) for item in argv]
    if any('\0' in item for item in argv):
        raise ValueError('NUL in launch argument.')
    executable = Path(argv[0])
    if not executable.is_absolute() or not executable.is_file():
        raise ValueError('An existing absolute executable path is required.')
    cwd = Path(cwd).resolve()
    if not cwd.is_dir():
        raise ValueError('Working directory does not exist.')
    env = dict(os.environ if env is None else env)
    # Some Windows environments expose hidden '=C:' drive-working-directory
    # entries. cwd is explicit, so omit only those recognized legacy entries.
    env = {key: value for key, value in env.items()
           if not (isinstance(key, str) and len(key) == 3 and key[0] == '='
                   and key[1].isascii() and key[1].isalpha() and key[2] == ':')}
    if any(not isinstance(k, str) or not isinstance(v, str) or '\0' in k + v or '=' in k
           for k, v in env.items()):
        raise ValueError('Invalid environment variable.')
    return argv, cwd, env


def locate_browser(preferred=None):
    """Select a real Edge/Chrome executable without using the default browser."""
    if preferred:
        executable = Path(preferred).expanduser().resolve()
        if not executable.is_file():
            raise FileNotFoundError('Configured browser executable does not exist: ' + str(executable))
        if os.name == 'nt' and executable.name.lower() not in ('msedge.exe', 'chrome.exe', 'chromium.exe'):
            raise ValueError('Dedicated browser must be Microsoft Edge, Google Chrome or Chromium.')
        return executable
    if os.name == 'nt':
        candidates = []
        for variable in ('ProgramFiles(x86)', 'ProgramFiles', 'LOCALAPPDATA'):
            base = os.environ.get(variable)
            if base:
                candidates += [Path(base) / 'Microsoft/Edge/Application/msedge.exe',
                               Path(base) / 'Google/Chrome/Application/chrome.exe',
                               Path(base) / 'Chromium/Application/chrome.exe']
    else:
        candidates = [Path(value) for name in ('chromium', 'chromium-browser', 'google-chrome')
                      if (value := shutil.which(name))]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise FileNotFoundError('Microsoft Edge or Google Chrome was not found. Configure browser_executable.')


def launch_owned(argv: Sequence[str], *, cwd, env: Mapping[str, str] | None = None,
                 log_path=None, role='server', job_name=None) -> OwnedProcess:
    argv, cwd, env = _validate_launch(argv, cwd, env)
    name = job_name or ('Local\\BandaokeSupervisor-' + role + '-' + uuid.uuid4().hex)
    if not isinstance(name, str) or not name.startswith('Local\\BandaokeSupervisor-') or '\0' in name:
        raise ValueError('Job name must be an installation-specific BandaokeSupervisor name.')
    if os.name == 'nt':
        return _launch_windows(argv, cwd, env, log_path, name)
    return _PosixOwnedProcess(argv, cwd, env, log_path, name)


def adopt_owned(job_name, pid, creation_time) -> OwnedProcess:
    """Reopen a survivor only with matching process creation time and Job."""
    if os.name != 'nt':
        raise OwnershipError('Surviving process adoption is only implemented on Windows.')
    if (not isinstance(job_name, str) or not job_name.startswith('Local\\BandaokeSupervisor-')
            or '\0' in job_name):
        raise OwnershipError('Not a Bandaoke Supervisor Job name.')
    return _adopt_windows(job_name, int(pid), int(creation_time))


def job_absent(job_name) -> bool:
    """True only when Windows reports this exact named Job does not exist.

    An inaccessible Job, invalid name, or an unexpected API error is never
    interpreted as proof that a server is gone. POSIX has no equivalent
    persistent Job object and conservatively returns False.
    """
    if (not isinstance(job_name, str) or not job_name.startswith('Local\\BandaokeSupervisor-')
            or '\0' in job_name):
        raise OwnershipError('Not a Bandaoke Supervisor Job name.')
    if os.name != 'nt':
        return False
    job = _kernel.OpenJobObjectW(0x0004, False, job_name)  # JOB_OBJECT_QUERY
    if job:
        _kernel.CloseHandle(job)
        return False
    error = ctypes.get_last_error()
    if error == 2:  # ERROR_FILE_NOT_FOUND
        return True
    raise OwnershipError('Cannot determine whether recorded Job exists (Windows error %s).' % error)


class _PosixOwnedProcess(OwnedProcess):
    def __init__(self, argv, cwd, env, log_path, job_name):
        output = open(log_path, 'ab', buffering=0) if log_path else open(os.devnull, 'wb')
        try:
            self._process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                             stdout=output, stderr=subprocess.STDOUT,
                                             start_new_session=True, close_fds=True)
        finally:
            output.close()
        self.pid = self._process.pid
        self.job_name = job_name
        self.creation_time = self._start_time(self.pid)
        self._closed = False

    @staticmethod
    def _start_time(pid):
        try:
            # comm may contain spaces or ')'; fields after its last ')' are stable.
            return int(Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()[19])
        except (OSError, ValueError, IndexError):
            return 0

    def poll(self):
        return self._process.poll()

    def wait(self, timeout=None):
        return self._process.wait(timeout=timeout)

    def active_pids(self):
        self.poll()  # Reap our root before deciding whether children remain.
        if Path('/proc').is_dir():
            result = []
            for entry in Path('/proc').iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    fields = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
                    if int(fields[2]) == self.pid and fields[0] != 'Z':
                        result.append(int(entry.name))
                except (OSError, ValueError, IndexError):
                    continue
            return result
        try:
            os.killpg(self.pid, 0)
        except ProcessLookupError:
            return []
        return [self.pid]

    def request_close_windows(self):
        # Test substitute for a normal GUI close request, constrained to this group.
        if self.tree_alive():
            try:
                os.killpg(self.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass

    def terminate_tree(self, exit_code=1):
        if self.tree_alive():
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        try:
            self._process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass

    def close(self):
        self._closed = True


if os.name == 'nt':
    import ctypes
    from ctypes import wintypes
    import msvcrt

    SIZE_T = ctypes.c_size_t
    ULONG_PTR = ctypes.c_size_t
    DWORD = wintypes.DWORD
    HANDLE = wintypes.HANDLE
    LPVOID = wintypes.LPVOID

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [('cb', DWORD), ('lpReserved', wintypes.LPWSTR),
                    ('lpDesktop', wintypes.LPWSTR), ('lpTitle', wintypes.LPWSTR),
                    ('dwX', DWORD), ('dwY', DWORD), ('dwXSize', DWORD), ('dwYSize', DWORD),
                    ('dwXCountChars', DWORD), ('dwYCountChars', DWORD), ('dwFillAttribute', DWORD),
                    ('dwFlags', DWORD), ('wShowWindow', wintypes.WORD), ('cbReserved2', wintypes.WORD),
                    ('lpReserved2', ctypes.POINTER(wintypes.BYTE)),
                    ('hStdInput', HANDLE), ('hStdOutput', HANDLE), ('hStdError', HANDLE)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [('StartupInfo', STARTUPINFOW), ('lpAttributeList', LPVOID)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [('hProcess', HANDLE), ('hThread', HANDLE), ('dwProcessId', DWORD), ('dwThreadId', DWORD)]

    _kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    _user = ctypes.WinDLL('user32', use_last_error=True)
    _kernel.CreateJobObjectW.argtypes = [LPVOID, wintypes.LPCWSTR]
    _kernel.CreateJobObjectW.restype = HANDLE
    _kernel.OpenJobObjectW.argtypes = [DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel.OpenJobObjectW.restype = HANDLE
    _kernel.CloseHandle.argtypes = [HANDLE]
    _kernel.CloseHandle.restype = wintypes.BOOL
    _kernel.GetCurrentProcess.argtypes = []
    _kernel.GetCurrentProcess.restype = HANDLE
    _kernel.DuplicateHandle.argtypes = [HANDLE, HANDLE, HANDLE, ctypes.POINTER(HANDLE), DWORD, wintypes.BOOL, DWORD]
    _kernel.DuplicateHandle.restype = wintypes.BOOL
    _kernel.InitializeProcThreadAttributeList.argtypes = [LPVOID, DWORD, DWORD, ctypes.POINTER(SIZE_T)]
    _kernel.InitializeProcThreadAttributeList.restype = wintypes.BOOL
    _kernel.UpdateProcThreadAttribute.argtypes = [LPVOID, DWORD, ULONG_PTR, LPVOID, SIZE_T, LPVOID, LPVOID]
    _kernel.UpdateProcThreadAttribute.restype = wintypes.BOOL
    _kernel.DeleteProcThreadAttributeList.argtypes = [LPVOID]
    _kernel.DeleteProcThreadAttributeList.restype = None
    _kernel.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, LPVOID, LPVOID,
                                     wintypes.BOOL, DWORD, LPVOID, wintypes.LPCWSTR,
                                     ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
    _kernel.CreateProcessW.restype = wintypes.BOOL
    _kernel.ResumeThread.argtypes = [HANDLE]
    _kernel.ResumeThread.restype = DWORD
    _kernel.TerminateProcess.argtypes = [HANDLE, wintypes.UINT]
    _kernel.TerminateProcess.restype = wintypes.BOOL
    _kernel.TerminateJobObject.argtypes = [HANDLE, wintypes.UINT]
    _kernel.TerminateJobObject.restype = wintypes.BOOL
    _kernel.OpenProcess.argtypes = [DWORD, wintypes.BOOL, DWORD]
    _kernel.OpenProcess.restype = HANDLE
    _kernel.GetProcessTimes.argtypes = [HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _kernel.GetProcessTimes.restype = wintypes.BOOL
    _kernel.IsProcessInJob.argtypes = [HANDLE, HANDLE, ctypes.POINTER(wintypes.BOOL)]
    _kernel.IsProcessInJob.restype = wintypes.BOOL
    _kernel.WaitForSingleObject.argtypes = [HANDLE, DWORD]
    _kernel.WaitForSingleObject.restype = DWORD
    _kernel.GetExitCodeProcess.argtypes = [HANDLE, ctypes.POINTER(DWORD)]
    _kernel.GetExitCodeProcess.restype = wintypes.BOOL
    _kernel.QueryInformationJobObject.argtypes = [HANDLE, ctypes.c_int, LPVOID, DWORD, ctypes.POINTER(DWORD)]
    _kernel.QueryInformationJobObject.restype = wintypes.BOOL
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    _user.EnumWindows.restype = wintypes.BOOL
    _user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(DWORD)]
    _user.GetWindowThreadProcessId.restype = DWORD
    _user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    _user.PostMessageW.restype = wintypes.BOOL

    def _checked(value, operation):
        if not value:
            raise ctypes.WinError(ctypes.get_last_error(), operation)
        return value

    def _process_creation(handle):
        values = [wintypes.FILETIME() for _ in range(4)]
        _checked(_kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)), 'GetProcessTimes')
        return (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime

    def _duplicate_inheritable(handle):
        result = HANDLE()
        current = _kernel.GetCurrentProcess()
        _checked(_kernel.DuplicateHandle(current, HANDLE(handle), current, ctypes.byref(result), 0, True, 2),
                 'DuplicateHandle')
        return result.value

    class _WindowsOwnedProcess(OwnedProcess):
        def __init__(self, process_handle, job_handle, pid, job_name):
            self.pid = int(pid)
            self.job_name = job_name
            self.creation_time = _process_creation(process_handle)
            self._process = process_handle
            self._job = job_handle
            self._returncode = None
            self._mutex = threading.RLock()

        def poll(self):
            with self._mutex:
                if self._returncode is not None:
                    return self._returncode
                if not self._process:
                    raise OwnershipError('Process handle is closed.')
                result = _kernel.WaitForSingleObject(self._process, 0)
                if result == 258:  # WAIT_TIMEOUT
                    return None
                if result != 0:
                    raise ctypes.WinError(ctypes.get_last_error(), 'WaitForSingleObject')
                code = DWORD()
                _checked(_kernel.GetExitCodeProcess(self._process, ctypes.byref(code)), 'GetExitCodeProcess')
                self._returncode = int(code.value)
                return self._returncode

        def active_pids(self):
            with self._mutex:
                if not self._job:
                    raise OwnershipError('Job handle is closed.')
                capacity = 32
                for _ in range(12):
                    buffer = ctypes.create_string_buffer(8 + capacity * ctypes.sizeof(ULONG_PTR))
                    ok = _kernel.QueryInformationJobObject(self._job, 3, buffer, len(buffer), None)
                    if ok:
                        count = DWORD.from_buffer(buffer, 4).value
                        if count > capacity:
                            raise OwnershipError('Invalid Job member count.')
                        return list((ULONG_PTR * count).from_buffer(buffer, 8))
                    error = ctypes.get_last_error()
                    if error != 234:  # ERROR_MORE_DATA
                        raise ctypes.WinError(error, 'QueryInformationJobObject')
                    capacity = max(capacity * 2, DWORD.from_buffer(buffer, 0).value + 16)
                raise OwnershipError('Job process list kept growing; ownership query incomplete.')

        def terminate_tree(self, exit_code=1):
            with self._mutex:
                if not self._job:
                    raise OwnershipError('Job handle is closed.')
                _checked(_kernel.TerminateJobObject(self._job, int(exit_code)), 'TerminateJobObject')

        def request_close_windows(self):
            with self._mutex:
                if not self._job:
                    raise OwnershipError('Job handle is closed.')
                job = self._job
                owned = set(self.active_pids())
                errors = []

                @WNDENUMPROC
                def visit(hwnd, _):
                    process_id = DWORD()
                    _user.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
                    if process_id.value not in owned:
                        return True
                    # Holding this process handle prevents PID reuse during the check.
                    handle = _kernel.OpenProcess(0x1000, False, process_id.value)
                    if not handle:
                        return True
                    try:
                        belongs = wintypes.BOOL()
                        if _kernel.IsProcessInJob(handle, job, ctypes.byref(belongs)) and belongs.value:
                            check_pid = DWORD()
                            _user.GetWindowThreadProcessId(hwnd, ctypes.byref(check_pid))
                            if check_pid.value == process_id.value:
                                _user.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                    except Exception as exc:
                        errors.append(exc)
                    finally:
                        _kernel.CloseHandle(handle)
                    return True

                _checked(_user.EnumWindows(visit, 0), 'EnumWindows')
                if errors:
                    raise errors[0]

        def close(self):
            with self._mutex:
                for attribute in ('_process', '_job'):
                    handle = getattr(self, attribute, None)
                    if handle:
                        _kernel.CloseHandle(handle)
                        setattr(self, attribute, None)

    def _launch_windows(argv, cwd, env, log_path, job_name):
        # The Job persists while members run. No kill-on-close or breakaway flags.
        ctypes.set_last_error(0)
        job = _checked(_kernel.CreateJobObjectW(None, job_name), 'CreateJobObjectW')
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            _kernel.CloseHandle(job)
            raise OwnershipError('This Job already exists. Refusing to add an unverified process.')
        process_info = PROCESS_INFORMATION()
        attributes_ready = False
        attribute_buffer = None
        inherited = []
        try:
            with open(os.devnull, 'rb') as input_stream, \
                    (open(log_path, 'ab', buffering=0) if log_path else open(os.devnull, 'wb')) as output:
                inherited.append(_duplicate_inheritable(msvcrt.get_osfhandle(input_stream.fileno())))
                inherited.append(_duplicate_inheritable(msvcrt.get_osfhandle(output.fileno())))
            size = SIZE_T()
            _kernel.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
            if not size.value:
                raise ctypes.WinError(ctypes.get_last_error(), 'InitializeProcThreadAttributeList(size)')
            attribute_buffer = ctypes.create_string_buffer(size.value)
            _checked(_kernel.InitializeProcThreadAttributeList(attribute_buffer, 2, 0, ctypes.byref(size)),
                     'InitializeProcThreadAttributeList')
            attributes_ready = True
            jobs = (HANDLE * 1)(job)
            handles = (HANDLE * len(inherited))(*inherited)
            _checked(_kernel.UpdateProcThreadAttribute(attribute_buffer, 0, 0x0002000D,
                     ctypes.cast(jobs, LPVOID), ctypes.sizeof(jobs), None, None),
                     'UpdateProcThreadAttribute(JOB_LIST; Windows 10 or later is required)')
            _checked(_kernel.UpdateProcThreadAttribute(attribute_buffer, 0, 0x00020002,
                     ctypes.cast(handles, LPVOID), ctypes.sizeof(handles), None, None),
                     'UpdateProcThreadAttribute(HANDLE_LIST)')
            startup = STARTUPINFOEXW()
            startup.StartupInfo.cb = ctypes.sizeof(startup)
            startup.StartupInfo.dwFlags = 0x100  # STARTF_USESTDHANDLES
            startup.StartupInfo.hStdInput = inherited[0]
            startup.StartupInfo.hStdOutput = inherited[1]
            startup.StartupInfo.hStdError = inherited[1]
            startup.lpAttributeList = ctypes.cast(attribute_buffer, LPVOID)
            command = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
            environment = ctypes.create_unicode_buffer('\0'.join(
                key + '=' + value for key, value in sorted(env.items(), key=lambda pair: pair[0].upper())) + '\0\0')
            flags = 0x00080000 | 0x00000400 | 0x08000000 | 0x00000004
            # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT |
            # CREATE_NO_WINDOW | CREATE_SUSPENDED. JOB_LIST assigns at creation.
            _checked(_kernel.CreateProcessW(argv[0], command, None, None, True, flags,
                     ctypes.cast(environment, LPVOID), str(cwd), ctypes.byref(startup.StartupInfo),
                     ctypes.byref(process_info)), 'CreateProcessW')
            owned = _WindowsOwnedProcess(process_info.hProcess, job, process_info.dwProcessId, job_name)
            if _kernel.ResumeThread(process_info.hThread) == 0xFFFFFFFF:
                raise ctypes.WinError(ctypes.get_last_error(), 'ResumeThread')
            _kernel.CloseHandle(process_info.hThread)
            process_info.hThread = None
            return owned
        except BaseException:
            if process_info.hProcess:
                # Still our newly-created process; no PID lookup or image matching.
                _kernel.TerminateProcess(process_info.hProcess, 1)
                _kernel.TerminateJobObject(job, 1)
                _kernel.WaitForSingleObject(process_info.hProcess, 5000)
                _kernel.CloseHandle(process_info.hProcess)
            if process_info.hThread:
                _kernel.CloseHandle(process_info.hThread)
            _kernel.CloseHandle(job)
            raise
        finally:
            if attributes_ready:
                _kernel.DeleteProcThreadAttributeList(attribute_buffer)
            for handle in inherited:
                _kernel.CloseHandle(handle)

    def _adopt_windows(job_name, pid, creation_time):
        if not 0 < pid <= 0xFFFFFFFF or creation_time <= 0:
            raise OwnershipError('Missing process identity; survivor was left untouched.')
        job = _kernel.OpenJobObjectW(0x0004 | 0x0008, False, job_name)  # QUERY | TERMINATE
        if not job:
            error = ctypes.get_last_error()
            if error == 2:  # ERROR_FILE_NOT_FOUND is positive absence, not denied access.
                raise OwnershipGone('Recorded Job no longer exists in this Windows session.')
            raise OwnershipError('Recorded Job cannot be opened (Windows error %s).' % error)
        process = _kernel.OpenProcess(0x1000 | 0x00100000, False, pid)  # QUERY_LIMITED | SYNCHRONIZE
        if not process:
            _kernel.CloseHandle(job)
            raise OwnershipError('Recorded process no longer exists or cannot be opened.')
        try:
            if _process_creation(process) != creation_time:
                raise OwnershipError('PID was reused; survivor was left untouched.')
            member = wintypes.BOOL()
            _checked(_kernel.IsProcessInJob(process, job, ctypes.byref(member)), 'IsProcessInJob')
            if not member.value:
                raise OwnershipError('Process is not in the recorded Job; survivor was left untouched.')
            if _kernel.WaitForSingleObject(process, 0) != 258:
                raise OwnershipError('Recorded root process has exited; remaining Job children require recovery.')
            return _WindowsOwnedProcess(process, job, pid, job_name)
        except BaseException:
            _kernel.CloseHandle(process)
            _kernel.CloseHandle(job)
            raise
