#!/usr/bin/env python3
"""Retry Central dependency downloads using two ordered mirror endpoints."""

import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from xml.etree import ElementTree as ET

CENTRAL = (
    "https://repo.maven.apache.org/maven2",
    "https://repo1.maven.org/maven2",
)
MIRRORS = (
    ("google", "https://maven-central.storage-download.googleapis.com/maven2"),
    ("aliyun", "https://maven.aliyun.com/repository/central"),
)
RETRYABLE = re.compile(r"\bstatus(?: code)?:?\s+(?:429|500|502|503|504)\b", re.I)
MIRROR_UNAVAILABLE = re.compile(
    r"\bstatus(?: code)?:?\s+(?:403|404)\b|timed out|connection reset", re.I
)
TRANSFER = re.compile(r"Could not (?:GET|HEAD|transfer artifact)|transfer failed", re.I)


def run(command, endpoints, env=None, *, using_mirror=False):
    retryable = False
    with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace") as process:
        for line in process.stdout:
            print(line, end="", flush=True)
            if any(endpoint + "/" in line or endpoint + ")" in line for endpoint in endpoints):
                if TRANSFER.search(line) and (
                    RETRYABLE.search(line) or (using_mirror and MIRROR_UNAVAILABLE.search(line))
                ):
                    retryable = True
    return process.returncode, retryable


def maven_settings(path, name, url):
    user_settings = Path.home() / ".m2/settings.xml"
    root = (ET.parse(user_settings).getroot() if user_settings.is_file()
            else ET.Element("settings"))
    namespace = root.tag.rpartition("}")[0] + "}" if root.tag.startswith("{") else ""
    if root.tag != namespace + "settings":
        raise ValueError("Invalid Maven user settings root")
    mirrors = root.find(namespace + "mirrors")
    if mirrors is None:
        mirrors = ET.SubElement(root, namespace + "mirrors")
    mirror = ET.Element(namespace + "mirror")
    for key, value in (
        ("id", f"rustdesk-central-{name}"),
        ("mirrorOf", "central"),
        ("url", url),
    ):
        ET.SubElement(mirror, namespace + key).text = value
    mirrors.insert(0, mirror)
    if namespace:
        ET.register_namespace("", namespace[1:-1])
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def retry(mode, command):
    status, retryable = run(command, CENTRAL)
    if not status or not retryable:
        return status

    if mode == "gradle":
        init_dir = Path(os.environ.get("GRADLE_USER_HOME") or Path.home() / ".gradle") / "init.d"
        init_dir.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=init_dir, prefix="rustdesk-central-", suffix=".gradle") as init:
            init.write(Path(__file__).with_name("maven_fallback.gradle").read_bytes())
            init.flush()
            for name, url in MIRRORS:
                print(f"Retrying Maven Central dependency resolution via {name}", flush=True)
                status, retryable = run(
                    command, (url,), {**os.environ, "RUSTDESK_CENTRAL_MIRROR": url},
                    using_mirror=True,
                )
                if not status or not retryable:
                    break
    else:
        with TemporaryDirectory() as directory:
            settings = Path(directory) / "settings.xml"
            for name, url in MIRRORS:
                print(f"Retrying Maven Central dependency resolution via {name}", flush=True)
                maven_settings(settings, name, url)
                status, retryable = run(
                    [command[0], "--settings", str(settings), *command[1:]],
                    (url,), using_mirror=True,
                )
                if not status or not retryable:
                    break
    return status


if __name__ == "__main__":
    mode, *command = sys.argv[1:]
    if mode not in {"gradle", "maven"} or not command:
        sys.exit("usage: maven_fallback.py {gradle|maven} COMMAND [ARGS...]")
    result = retry(mode, command)
    sys.exit(result if result >= 0 else 128 - result)
