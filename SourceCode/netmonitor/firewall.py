"""Optional Windows Firewall block rules for blocklisted IPv4 addresses.

Rules are created only on explicit request, only from an elevated
(administrator) process, and always inside one rule group so they can be listed
and removed without touching any other firewall configuration. Each blocked
address gets one inbound and one outbound block rule on this computer only;
other devices on the network are not affected.

No allow rules are created: outbound traffic is already allowed by default and
an inbound allow rule would only widen this computer's exposure.
"""
from __future__ import annotations

import os
import re
import subprocess

from .access import validate_ip

GROUP = "CCS234 Network Monitor"
PREFIX = "CCS234 Block "
NAME_PATTERN = re.compile(r"^CCS234 Block (\d{1,3}(?:\.\d{1,3}){3}) \((?:In|Out)\)$")
TIMEOUT = 30


def is_windows():
    return os.name == "nt"


def is_admin():
    if not is_windows():
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def run_powershell(script):
    """Run a PowerShell script; returns (exit code, stdout, stderr)."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True, timeout=TIMEOUT, creationflags=flags)
    return completed.returncode, completed.stdout, completed.stderr


def rule_names(ip):
    return f"{PREFIX}{ip} (In)", f"{PREFIX}{ip} (Out)"


def _guarded(body):
    return ("$ErrorActionPreference = 'Stop'\n"
            f"$g = '{GROUP}'\n"
            "try {\n" + body + "\n} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }\n")


def _remove_script(ip):
    inbound, outbound = rule_names(ip)
    return (f"Get-NetFirewallRule -Group $g -ErrorAction SilentlyContinue | "
            f"Where-Object {{ $_.DisplayName -in @('{inbound}', '{outbound}') }} | Remove-NetFirewallRule")


class Firewall:
    def __init__(self, runner=None, admin_check=None):
        self.runner = runner or run_powershell
        self.admin_check = admin_check or is_admin

    def status(self):
        available = is_windows() or self.runner is not run_powershell
        return {"available": available, "admin": bool(available and self.admin_check()), "group": GROUP}

    def _run(self, script, action):
        try:
            code, out, err = self.runner(script)
        except FileNotFoundError:
            raise RuntimeError("PowerShell was not found; Windows Firewall rules are unavailable.") from None
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"Windows Firewall did not respond while trying to {action}.") from None
        if code != 0:
            detail = (err or out).strip().splitlines()
            raise RuntimeError(f"Could not {action}: {detail[-1] if detail else f'exit code {code}'}")
        return out

    def _require_admin(self):
        if not self.status()["admin"]:
            raise PermissionError("Windows Firewall changes need administrator rights. "
                                  "Start the app with 'Start Network Monitor (Admin).bat'.")

    def rules(self):
        """Blocked addresses that currently have rules in this app's group."""
        if not self.status()["available"]:
            return []
        # Reading rules does not need elevation. An empty group is not an error.
        script = (f"$g = '{GROUP}'\n"
                  "Get-NetFirewallRule -Group $g -ErrorAction SilentlyContinue | ForEach-Object { $_.DisplayName }\n"
                  "exit 0")
        out = self._run(script, "list firewall rules")
        found = set()
        for line in out.splitlines():
            match = NAME_PATTERN.match(line.strip())
            if match:
                found.add(match.group(1))
        return sorted(found, key=lambda ip: tuple(int(x) for x in ip.split(".")))

    def block(self, ip):
        ip = validate_ip(ip)  # Only a validated dotted address is ever placed in the script.
        self._require_admin()
        inbound, outbound = rule_names(ip)
        body = "\n".join([
            _remove_script(ip),
            f"New-NetFirewallRule -DisplayName '{inbound}' -Group $g -Direction Inbound -Action Block "
            f"-RemoteAddress {ip} -Profile Any -Description 'Created by the CCS 234 Network Monitor blocklist.' | Out-Null",
            f"New-NetFirewallRule -DisplayName '{outbound}' -Group $g -Direction Outbound -Action Block "
            f"-RemoteAddress {ip} -Profile Any -Description 'Created by the CCS 234 Network Monitor blocklist.' | Out-Null",
        ])
        self._run(_guarded(body), f"add firewall rules for {ip}")

    def unblock(self, ip):
        ip = validate_ip(ip)
        self._require_admin()
        self._run(_guarded(_remove_script(ip)), f"remove firewall rules for {ip}")

    def block_many(self, ips):
        """One PowerShell run for several addresses (each validated before use)."""
        ips = [validate_ip(ip) for ip in ips]
        if not ips:
            return
        self._require_admin()
        lines = []
        for ip in ips:
            inbound, outbound = rule_names(ip)
            lines += [_remove_script(ip),
                      f"New-NetFirewallRule -DisplayName '{inbound}' -Group $g -Direction Inbound -Action Block "
                      f"-RemoteAddress {ip} -Profile Any -Description 'Created by the CCS 234 Network Monitor blocklist.' | Out-Null",
                      f"New-NetFirewallRule -DisplayName '{outbound}' -Group $g -Direction Outbound -Action Block "
                      f"-RemoteAddress {ip} -Profile Any -Description 'Created by the CCS 234 Network Monitor blocklist.' | Out-Null"]
        self._run(_guarded("\n".join(lines)), f"add firewall rules for {len(ips)} address(es)")

    def unblock_many(self, ips):
        ips = [validate_ip(ip) for ip in ips]
        if not ips:
            return
        self._require_admin()
        self._run(_guarded("\n".join(_remove_script(ip) for ip in ips)), f"remove firewall rules for {len(ips)} address(es)")

    def remove_all(self):
        self._require_admin()
        self._run(_guarded("Get-NetFirewallRule -Group $g -ErrorAction SilentlyContinue | Remove-NetFirewallRule"),
                  "remove this app's firewall rules")
