"""Local report export with measured values and evidence provenance."""
import json
import os
from pathlib import Path
from xml.sax.saxutils import escape

from .core import recommendations, run_dict, timestamp
from .insights import as_text as action_text


def snapshot(interfaces, discovery, runs, access=None, monitors=None, action_items=None, devices=None):
    return {
        "title": "CCS 234 Network Monitoring Report", "generated_at": timestamp(),
        "interfaces": interfaces,
        "discovery": None if discovery is None else {
            "network": discovery.network, "started_at": discovery.started_at,
            "cancelled": discovery.cancelled, "provenance": discovery.provenance,
            "method": discovery.method, "skipped_blocklisted": list(discovery.skipped),
            "tested_count": len(discovery.runs),
            "devices": [run_dict(r) for r in discovery.devices],
            "all_results": [run_dict(r) for r in discovery.runs],
        },
        "ping_runs": [run_dict(r) for r in runs],
        "access_control": None if access is None else {
            "entries": [{k: e[k] for k in ("ip", "list", "label", "added_at", "rule_present")} for e in access["entries"]],
            "firewall_rule_ips": access["firewall"]["rules"],
        },
        "action_items": action_items or [],
        "devices": [{"ip": n["ip"], "role": n["role"], "name": n["identity"]["display"],
                     "type": n["identity"]["kind_label"], "vendor": n["identity"]["vendor"],
                     "mac": n["mac"], "private_mac": n["identity"]["private_mac"],
                     "identified_by": n["identity"]["sources"], "access": n["access"]["status"]}
                    for n in (devices or [])],
        "live_monitors": [{k: v for k, v in m.items()} for m in (monitors or [])],
        "general_recommendations": recommendations(),
        "limitations": [
            "ICMP discovery can miss active devices. No echo reply does not prove a host is offline.",
            "This report is a bounded sample, not a complete inventory or security audit.",
            "Local errors are excluded from packet-loss denominators because sending is unconfirmed.",
            "Windows integer RTT of 0 ms is below timer resolution, not proof of zero latency.",
            "IP addresses and hostnames may be private. Review before sharing.",
        ],
    }


def value(number, suffix=""):
    return "N/A" if number is None else f"{number:.2f}{suffix}"


def text_report(data):
    lines = [data["title"], f"Generated: {data['generated_at']}", ""]
    if data.get("action_items"):
        lines.append("THINGS TO FIX (open the app's Fix issues page to use the fix buttons)")
        lines.extend(action_text(data["action_items"]))
        lines.append("")
    lines.append("LOCAL INTERFACES")
    for item in data["interfaces"]:
        lines.append(f"{item['adapter']}: {item['hostname']} / {item['ip']} / {item['network']}")
    if not data["interfaces"]:
        lines.append("No interface information collected.")
    discovery = data["discovery"]
    lines.extend(["", "DISCOVERY"])
    if discovery is None:
        lines.append("Not performed.")
    else:
        lines.append(f"{discovery['network']} at {discovery['started_at']} [{discovery['provenance']}]")
        lines.append(f"Tested {discovery['tested_count']}; responding devices {len(discovery['devices'])}; cancelled {discovery['cancelled']}")
        lines.extend(f"{r['ip']} {r['hostname'] or '(hostname unavailable)'}" for r in discovery["devices"])
        if discovery.get("skipped_blocklisted"):
            lines.append(f"Skipped (blocklisted): {', '.join(discovery['skipped_blocklisted'])}")
    access = data.get("access_control")
    lines.extend(["", "DEVICES (best-effort identification)"])
    if not data.get("devices"):
        lines.append("No devices identified.")
    for d in data.get("devices", []):
        mac = d["mac"] + (" (private)" if d["private_mac"] else "") if d["mac"] else "MAC unknown"
        lines.append(f"{d['ip']} {d['name']}: {d['type']}; {d['vendor'] or 'vendor unknown'}; {mac}; "
                     f"{d['access']}; via {', '.join(d['identified_by']) or 'no source'}")
    lines.extend(["", "ACCESS CONTROL"])
    if not access or not access["entries"]:
        lines.append("No allowlist or blocklist entries.")
    else:
        for e in access["entries"]:
            kind = "ALLOW" if e["list"] == "allow" else "BLOCK"
            rule = " [Windows Firewall rule]" if e["rule_present"] else ""
            lines.append(f"{kind} {e['ip']} {e['label'] or '(no label)'}{rule}")
    lines.extend(["", "LIVE MONITORS (continuous ping)"])
    if not data.get("live_monitors"):
        lines.append("No live monitors were run.")
    for m in data.get("live_monitors", []):
        lines.append(f"{m['target']} ({m['ip']}) every {m['interval_ms'] // 1000} s since {m['started_at']}; "
                     f"{'running' if m['running'] else 'stopped'}; health {m['health']} (project heuristic)")
        lines.append(f"  Samples {m['samples']}; replies {m['received']}/{m['attempted']}; "
                     f"avg {value(m['average_ms'], ' ms')}; min {value(m['minimum_ms'], ' ms')}; "
                     f"max {value(m['maximum_ms'], ' ms')}; jitter {value(m['jitter_ms'], ' ms')}; "
                     f"loss {value(m['loss_percent'], '%')}")
    lines.extend(["", "PING RESULTS AND PERFORMANCE SUMMARY"])
    all_runs = (discovery["all_results"] if discovery else []) + data["ping_runs"]
    if not all_runs:
        lines.append("No measurements available. Latency and packet loss are N/A.")
    for run in all_runs:
        s = run["statistics"]
        lines.extend(["", f"{run['target']} ({run['ip']}) {run['hostname']} [{run['provenance']}]",
                      f"Started: {run['started_at']}; requested {run['requested_count']}; cancelled {run['cancelled']}",
                      f"Status: {s['status']}; attempted {s['attempted']}; replies {s['received']}; local errors {s['local_errors']}",
                      f"Average {value(s['average_ms'], ' ms')}; minimum {value(s.get('minimum_ms'), ' ms')}; "
                      f"maximum {value(s['maximum_ms'], ' ms')}; jitter {value(s.get('jitter_ms'), ' ms')}; loss {value(s['loss_percent'], '%')}"])
        for p in run["probes"]:
            lines.append(f"  #{p['sequence']} {p['measured_at']}: {p['status']}, RTT {value(p['latency_ms'], ' ms')} {p['detail']}")
        lines.extend(run["recommendations"])
    lines.extend(["", "GENERAL RECOMMENDATIONS", *data["general_recommendations"][1:], "", "LIMITATIONS", *data["limitations"]])
    return "\n".join(lines) + "\n"


def save_report(path, data):
    path = Path(path)
    if path.suffix.lower() not in {".txt", ".json", ".pdf"}:
        raise ValueError("Choose .txt, .json or .pdf.")
    # Replace atomically after a successful write, preserving an existing report on failure.
    temporary = path.with_name(path.name + ".tmp")
    try:
        if path.suffix.lower() == ".json":
            temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        elif path.suffix.lower() == ".txt":
            temporary.write_text(text_report(data), encoding="utf-8")
        else:
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
            style = getSampleStyleSheet()["BodyText"]
            style.fontSize, style.leading = 9, 13
            content = [Paragraph(escape(line), style) if line else Spacer(1, 10)
                       for line in text_report(data).splitlines()]
            SimpleDocTemplate(str(temporary), title=data["title"]).build(content)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()
