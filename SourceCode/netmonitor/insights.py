"""Action items: each problem found, in plain words, with buttons that fix it.

Findings are rule-based project heuristics. Each item has:
  title   - what is wrong, in everyday words
  detail  - what it means / why it matters
  fix     - what to do, one sentence
  actions - button descriptors; the one marked ``primary`` is the recommended fix
Exported reports list the same items as suggested steps. ``admin`` marks actions
that need the signed-in app administrator.
"""
from __future__ import annotations

from .core import statistics

SEVERITY_ORDER = {"critical": 0, "warning": 1, "info": 2, "good": 3}
SEVERITY_LABEL = {"critical": "Needs attention now", "warning": "Should check", "info": "Tip", "good": "All good"}
MAX_DEVICE_ITEMS = 6


def act(kind, label, ip="", admin=False, primary=False, **extra):
    return {"kind": kind, "label": label, "ip": ip, "admin": admin, "primary": primary, **extra}


def item(severity, title, detail, fix, actions=(), key=""):
    actions = list(actions)
    if actions and not any(a["primary"] for a in actions):
        actions[0]["primary"] = True  # Every item has one obvious button.
    return {"severity": severity, "label": SEVERITY_LABEL[severity], "title": title, "detail": detail,
            "fix": fix, "actions": actions, "key": key or title}


def watch(ip, monitored, primary=False):
    if ip in monitored:
        return act("view-monitor", "View live graph", ip, primary=primary)
    return act("monitor", "Watch it live", ip, primary=primary)


def unknown_device_actions(ip, monitored, router_supported):
    block = (act("router-block", "Not mine: block it on the router", ip, admin=True) if router_supported
             else act("disconnect", "Not mine: disconnect it…", ip, admin=True))
    return [act("trust", "It's mine: trust it", ip, admin=True, primary=True), block, watch(ip, monitored)]


def build(*, interfaces, discovery, latest, monitors, access_entries, gateway, firewall_admin, router=None):
    router = router or {}
    router_supported = bool(router.get("supported"))
    items = []
    monitored = {m["ip"] for m in monitors if m["running"]}
    listed = {e["ip"]: e for e in access_entries}
    # The router and this computer are known by definition; never flag them as unknown.
    listed.update({ip: None for ip in {i.get("ip") for i in interfaces} | {gateway} if ip})

    if not interfaces:
        items.append(item("info", "This computer is not connected to a network",
                          "The app could not find an active Wi-Fi or Ethernet connection.",
                          "Connect to Wi-Fi or plug in a cable, then press Refresh.",
                          [act("refresh", "Refresh")]))
    if discovery is None:
        items.append(item("info", "Scan your network to see who is connected",
                          "No scan has run yet, so the map only shows this computer and the router.",
                          "Open Discovery, tick the permission box and press Start discovery.",
                          [act("goto", "Go to Discovery", view="discovery")]))
    else:
        unknown = [d for d in discovery["devices"] if d["ip"] not in listed]
        if unknown and not any(e["list"] == "allow" for e in access_entries if e):
            items.append(item("info", "Tell the app which devices are yours",
                              "Nothing is marked as trusted yet, so every device counts as unknown.",
                              "Press \"It's mine\" on each device you recognise. New devices will then stand out.",
                              [act("goto", "Go to the device list", view="dashboard")], key="no-allowlist"))
        for device in unknown[:MAX_DEVICE_ITEMS]:
            ident = device.get("identity") or {}
            name = ident.get("display") or device["ip"]
            what = ident.get("kind_label") or "unknown type"
            mac = f", MAC {device['mac']}" if device.get("mac") else ""
            private = (" It hides its real hardware address (private MAC), so its brand is unknown."
                       if ident.get("private_mac") else "")
            items.append(item("warning", f"Unknown device on your network: {name}",
                              f"{device['ip']} ({what}{mac}) is connected but you have not marked it as yours.{private}",
                              "If you recognise it, trust it. If not, block it so it cannot use your network.",
                              unknown_device_actions(device["ip"], monitored, router_supported),
                              key=f"unknown-{device['ip']}"))
        if len(unknown) > MAX_DEVICE_ITEMS:
            items.append(item("warning", f"{len(unknown) - MAX_DEVICE_ITEMS} more unknown devices",
                              "Only the first few are listed here.",
                              "Review the rest in the device list on the Overview page.",
                              [act("goto", "Go to the device list", view="dashboard")]))

    if latest is not None:
        s = statistics(latest.probes)
        ip = latest.ip
        fixes = [act("retest", "Test again (20 packets)", ip, count=20, primary=True), watch(ip, monitored)]
        if gateway and ip != gateway:
            fixes.append(act("retest", "Test the router instead", gateway, count=20))
        if s["attempted"] and not s["received"]:
            items.append(item("critical", f"{latest.target} is not answering",
                              "It did not reply to any test. It may be off, asleep, out of range, or set to ignore pings.",
                              "Check that the device is on and nearby, then test again or watch it live.",
                              fixes, key=f"down-{ip}"))
        else:
            if s["loss_percent"] is not None and s["loss_percent"] >= 20:
                items.append(item("warning", f"Connection to {latest.target} is dropping data ({s['loss_percent']:.0f}% lost)",
                                  "1 in 5 or more test packets never arrived. Websites and calls may stutter.",
                                  "Move closer to the router or check the cable, then test again.",
                                  fixes, key=f"loss-{ip}"))
            if s["average_ms"] is not None and s["average_ms"] >= 100:
                items.append(item("warning", f"Connection to {latest.target} is slow ({s['average_ms']:.0f} ms)",
                                  "Replies took 100 ms or more on average, which is slow for a home network. "
                                  "Usually caused by weak Wi-Fi or a big download.",
                                  "Pause large downloads or move closer to the router, then test again.",
                                  fixes, key=f"lat-{ip}"))

    for m in monitors:
        if m["samples"] < 5:
            continue
        view = [act("view-monitor", "View live graph", m["ip"], primary=True),
                act("stop-monitor", "Stop watching", m["ip"]) if m["running"] else act("monitor", "Watch again", m["ip"])]
        if m["health"] == "down":
            items.append(item("critical", f"{m['target']} stopped answering",
                              "Every live check timed out.",
                              "Check that the device is on and connected. The graph shows when it went down.",
                              view, key=f"mon-down-{m['ip']}"))
        elif m["health"] == "poor":
            bits = []
            if (m["loss_percent"] or 0) >= 5:
                bits.append(f"{m['loss_percent']:.1f}% lost")
            if (m["average_ms"] or 0) >= 100:
                bits.append(f"{m['average_ms']:.0f} ms average")
            if (m["jitter_ms"] or 0) >= 30:
                bits.append(f"{m['jitter_ms']:.0f} ms jitter")
            items.append(item("warning", f"Unstable connection to {m['target']}",
                              f"The live check shows {', '.join(bits)}. Video and games may lag.",
                              "Move the device closer to the router or reduce other heavy use, and watch the graph.",
                              view, key=f"mon-poor-{m['ip']}"))

    for entry in access_entries:
        if entry["list"] == "block" and entry["firewall"] and not entry["rule_present"]:
            items.append(item("warning", f"Block on this PC is missing for {entry['ip']}",
                              "This address should be blocked by Windows Firewall, but the rule is gone.",
                              "Put the rule back with one click.",
                              [act("apply-rule", "Put the block back", entry["ip"], admin=True)] if firewall_admin else
                              [act("goto", "Go to Access control", view="access")], key=f"rule-{entry['ip']}"))

    missing = [b for b in router.get("blocks", []) if b.get("on_router") is False]
    if missing and router_supported:
        names = ", ".join(b.get("label") or b["mac"] for b in missing[:4]) + (" …" if len(missing) > 4 else "")
        items.append(item("warning", f"{len(missing)} blocked device(s) can use your network again",
                          f"The router no longer lists {names}. This happens after a router reset or replacement.",
                          "Send the app's block list to the router again.",
                          [act("router-reapply", "Block them again on the router", admin=True)], key="router-missing"))

    if not any(i["severity"] in {"critical", "warning"} for i in items):
        items.append(item("good", "No problems found",
                          "Nothing in the latest checks needs fixing. This is not a full security audit.",
                          "Nothing to do. Watch the router live if you want to keep an eye on your connection.",
                          [act("goto", "Go to Live monitor", view="monitor")], key="ok"))
    items.sort(key=lambda i: SEVERITY_ORDER[i["severity"]])
    return items


def as_text(items):
    lines = []
    for i in items:
        lines.append(f"[{i['label'].upper()}] {i['title']}: {i['detail']}")
        lines.append(f"  What to do: {i['fix']}")
        if i["actions"]:
            lines.append("  Buttons in the app: " + "; ".join(
                a["label"].rstrip("…") + (" (admin)" if a["admin"] else "") for a in i["actions"]))
    return lines
