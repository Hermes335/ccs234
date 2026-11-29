"""Action items: each finding carries the concrete actions that address it.

Findings are rule-based project heuristics. Actions are descriptors the UI turns
into buttons; exported files list them as suggested steps. `admin` marks actions
that need the signed-in app administrator.
"""
from __future__ import annotations

from .core import statistics

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2, "good": 3}
MAX_DEVICE_ITEMS = 6


def act(kind, label, ip="", admin=False, **extra):
    return {"kind": kind, "label": label, "ip": ip, "admin": admin, **extra}


def item(severity, title, detail, actions=(), key=""):
    return {"severity": severity, "title": title, "detail": detail, "actions": list(actions), "key": key or title}


def device_actions(ip, monitored=False):
    return [
        act("monitor", "Live monitor", ip) if not monitored else act("view-monitor", "View graph", ip),
        act("trust", "Trust", ip, admin=True),
        act("block", "Block…", ip, admin=True),
        act("disconnect", "Disconnect…", ip, admin=True),
    ]


def build(*, interfaces, discovery, latest, monitors, access_entries, gateway, firewall_admin):
    items = []
    monitored = {m["ip"] for m in monitors if m["running"]}
    listed = {e["ip"]: e for e in access_entries}
    # The router and this computer are known by definition; never flag them as unknown.
    listed.update({ip: None for ip in {i.get("ip") for i in interfaces} | {gateway} if ip})

    if not interfaces:
        items.append(item("info", "No local adapter loaded",
                          "Connect Wi-Fi or Ethernet, then refresh adapters.", [act("refresh", "Refresh adapters")]))
    if discovery is None:
        items.append(item("info", "Map your network",
                          "No discovery has run yet, so the network map only shows this computer and the router.",
                          [act("goto", "Open Discovery", view="discovery")]))
    else:
        unknown = [d for d in discovery["devices"] if d["ip"] not in listed]
        if unknown and not any(e["list"] == "allow" for e in access_entries if e):
            items.append(item("info", "Mark the devices you recognise",
                              "Nothing is on the allowlist yet, so every device counts as unknown. "
                              "Trust the ones you recognise so new devices stand out.",
                              [act("goto", "Open Access control", view="access")], key="no-allowlist"))
        for device in unknown[:MAX_DEVICE_ITEMS]:
            ident = device.get("identity") or {}
            what = ident.get("kind_label", "")
            mac = f", MAC {device['mac']}" if device.get("mac") else ""
            private = " It uses a private (randomized) MAC address, so its brand cannot be read." if ident.get("private_mac") else ""
            items.append(item("warning", f"Unknown device: {ident.get('display') or device['ip']} ({device['ip']})",
                              f"Responded to discovery ({what or 'type unknown'}{mac}) but is not on your allowlist.{private} "
                              "Trust it if you recognise it; otherwise block or disconnect it.",
                              device_actions(device["ip"], device["ip"] in monitored), key=f"unknown-{device['ip']}"))
        if len(unknown) > MAX_DEVICE_ITEMS:
            items.append(item("warning", f"{len(unknown) - MAX_DEVICE_ITEMS} more unknown devices",
                              "Review the rest on the network map.", [act("goto", "Open network map", view="dashboard")]))

    if latest is not None:
        s = statistics(latest.probes)
        ip = latest.ip
        fixes = [act("monitor", "Live monitor", ip) if ip not in monitored else act("view-monitor", "View graph", ip),
                 act("retest", "Retest with 20 packets", ip, count=20)]
        if gateway and ip != gateway:
            fixes.append(act("retest", "Test the router", gateway, count=20))
        if s["attempted"] and not s["received"]:
            items.append(item("critical", f"{latest.target} did not reply",
                              "No echo replies. The device may be off, asleep, out of range, or filtering ICMP. "
                              "Watch it live to see whether it comes back.", fixes, key=f"down-{ip}"))
        else:
            if s["loss_percent"] is not None and s["loss_percent"] >= 20:
                items.append(item("warning", f"Packet loss {s['loss_percent']:.0f}% to {latest.target}",
                                  "Loss of 20% or more (project heuristic). Check signal strength or cabling, "
                                  "move closer to the router, then retest.", fixes, key=f"loss-{ip}"))
            if s["average_ms"] is not None and s["average_ms"] >= 100:
                items.append(item("warning", f"High latency {s['average_ms']:.0f} ms to {latest.target}",
                                  "Average of 100 ms or more (project heuristic) on a local network usually means "
                                  "congestion or weak Wi-Fi. Pause large downloads and retest.", fixes, key=f"lat-{ip}"))

    for m in monitors:
        if m["samples"] < 5:
            continue
        view = [act("view-monitor", "View graph", m["ip"]),
                act("stop-monitor", "Stop monitor", m["ip"]) if m["running"] else act("monitor", "Restart monitor", m["ip"])]
        if m["health"] == "down":
            items.append(item("critical", f"{m['target']} is not responding (live)",
                              "Every probe in the live session timed out.", view, key=f"mon-down-{m['ip']}"))
        elif m["health"] == "poor":
            bits = []
            if (m["loss_percent"] or 0) >= 5:
                bits.append(f"loss {m['loss_percent']:.1f}%")
            if (m["average_ms"] or 0) >= 100:
                bits.append(f"average {m['average_ms']:.0f} ms")
            if (m["jitter_ms"] or 0) >= 30:
                bits.append(f"jitter {m['jitter_ms']:.0f} ms")
            items.append(item("warning", f"Unstable connection to {m['target']}",
                              f"Live monitor shows {', '.join(bits)} (project heuristics: loss ≥5%, average ≥100 ms, "
                              "jitter ≥30 ms). Unstable Wi-Fi is the usual cause.", view, key=f"mon-poor-{m['ip']}"))

    for entry in access_entries:
        if entry["list"] == "block" and entry["firewall"] and not entry["rule_present"]:
            items.append(item("warning", f"Firewall rule missing for {entry['ip']}",
                              "This address should be blocked in Windows Firewall but its rule is gone.",
                              [act("apply-rule", "Re-apply rule", entry["ip"], admin=True)] if firewall_admin else
                              [act("goto", "Open Access control", view="access")], key=f"rule-{entry['ip']}"))

    if not any(i["severity"] in {"critical", "warning"} for i in items):
        items.append(item("good", "No problems found in the latest data",
                          "This reflects the measurements taken so far, not a full security audit.",
                          [act("goto", "Start a live monitor", view="monitor")], key="ok"))
    items.sort(key=lambda i: SEVERITY_ORDER[i["severity"]])
    return items


def as_text(items):
    lines = []
    for i in items:
        lines.append(f"[{i['severity'].upper()}] {i['title']}: {i['detail']}")
        if i["actions"]:
            lines.append("  Suggested actions: " + "; ".join(
                a["label"].rstrip("…") + (" (admin)" if a["admin"] else "") for a in i["actions"]))
    return lines
