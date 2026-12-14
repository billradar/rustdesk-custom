"""Best-effort host resource observations; never collect process arguments or secrets."""
import ctypes
import json
import os
import platform
import subprocess
from pathlib import Path

MIB = 1024 * 1024

def read(path):
    try:
        return Path(path).read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""

def positive(value):
    try:
        n = int(value)
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None

def sysctl(name):
    try:
        return positive(subprocess.check_output(["sysctl", "-n", name], text=True,
                                                timeout=5, stderr=subprocess.DEVNULL).strip())
    except (OSError, subprocess.SubprocessError):
        return None

def linux_limits():
    # Resolve the process's cgroup v2 path, plus ancestors. Unknown/v1 stays unknown.
    base = Path("/sys/fs/cgroup")
    relative = next((s[3:] for s in read("/proc/self/cgroup").splitlines()
                     if s.startswith("0::")), "")
    if not relative.startswith("/"):
        return None, None
    path = (base / relative.lstrip("/")).resolve()
    if not path.is_relative_to(base):
        return None, None
    quotas, memory = [], []
    for current in (path, *path.parents):
        if not current.is_relative_to(base):
            break
        fields = read(current / "cpu.max").split()
        if len(fields) == 2:
            q, p = map(positive, fields)
            if q and p:
                quotas.append(q / p)
        n = positive(read(current / "memory.max"))
        if n:
            memory.append(n)
    return min(quotas, default=None), min(memory, default=None)

def windows_memory():
    class Status(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong) for name in ("total", "available", "page_total",
                "page_available", "virtual_total", "virtual_available", "extended")]
    status = Status()
    status.length = ctypes.sizeof(status)
    return status.total if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else None

def observe():
    system = platform.system()
    logical = os.cpu_count()
    affinity = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None
    physical = total = quota = limit = None
    if system == "Darwin":
        physical, total = sysctl("hw.physicalcpu"), sysctl("hw.memsize")
    elif system == "Linux":
        try:
            total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        except (OSError, ValueError):
            pass
        quota, limit = linux_limits()
    elif system == "Windows":
        total = windows_memory()
    return {"os": system, "logical_cpu": logical, "physical_cpu": physical,
            "affinity_cpu": affinity, "cgroup_cpu_quota": quota,
            "memory_mib": total // MIB if total and total > 0 else None,
            "cgroup_memory_mib": limit // MIB if limit else None,
            "cargo_jobs_override": positive(os.environ.get("CARGO_BUILD_JOBS")),
            "vcpkg_jobs_override": positive(os.environ.get("VCPKG_MAX_CONCURRENCY")),
            "cmake_jobs_override": positive(os.environ.get("CMAKE_BUILD_PARALLEL_LEVEL"))}

def report():
    try:
        result = observe()
        print("BFP host resources (not compiler utilization): " + json.dumps(result), flush=True)
        return result
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        print("BFP host resource observation unavailable", flush=True)
        return {}
