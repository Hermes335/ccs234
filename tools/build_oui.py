"""Build SourceCode/netmonitor/data/oui.tsv.gz from the IEEE MAC registry.

Usage:  python tools/build_oui.py path/to/oui.csv
Source: https://standards-oui.ieee.org/oui/oui.csv (public IEEE MA-L registry).
Output: gzip TSV of "AABBCC<TAB>Short vendor name", sorted, for offline lookup.
"""
import csv
import gzip
from pathlib import Path
import re
import sys

OUT = Path(__file__).resolve().parents[1] / "SourceCode" / "netmonitor" / "data" / "oui.tsv.gz"

# Corporate suffixes and filler removed to get a readable brand ("Apple", "Samsung").
SUFFIX = re.compile(
    r"[,.]?\s*\b(inc|incorporated|corp|corporation|co|company|ltd|limited|llc|l\.l\.c|gmbh|ag|s\.?a|s\.?p\.?a|b\.?v|"
    r"n\.?v|plc|pte|pty|oy|ab|as|kg|srl|sas|kk|k\.k|technologies|technology|tech|electronics|electronic|"
    r"electric|communications|communication|telecommunication|telecom|systems|system|devices|device|"
    r"international|holdings|group|industrial|industries|manufacturing|enterprise|enterprises|"
    r"products|mobile|software|computer|networks|network|semiconductor|limitada)\b\.?",
    re.IGNORECASE)
OVERRIDES = {  # Common consumer brands whose registry names are long or inconsistent.
    "samsung": "Samsung", "apple": "Apple", "xiaomi": "Xiaomi", "huawei": "Huawei", "honor device": "Honor",
    "oppo": "OPPO", "vivo mobile": "vivo", "realme": "realme", "oneplus": "OnePlus", "google": "Google",
    "amazon": "Amazon", "tp-link": "TP-Link", "intel": "Intel", "microsoft": "Microsoft", "sony": "Sony",
    "lg electronics": "LG", "lg innotek": "LG Innotek", "hewlett packard": "HP", "hp inc": "HP", "dell": "Dell",
    "lenovo": "Lenovo", "asustek": "ASUS", "nintendo": "Nintendo", "espressif": "Espressif (IoT)",
    "fiberhome": "Fiberhome", "zte": "ZTE", "motorola": "Motorola", "nokia": "Nokia", "tcl": "TCL",
    "hisense": "Hisense", "roku": "Roku", "raspberry pi": "Raspberry Pi", "azurewave": "AzureWave",
    "liteon": "Lite-On", "murata": "Murata", "cisco": "Cisco", "netgear": "Netgear", "d-link": "D-Link",
    "tenda": "Tenda", "mercusys": "Mercusys", "ubiquiti": "Ubiquiti", "transsion": "Transsion (Tecno/Infinix/itel)",
    "realtek": "Realtek", "mediatek": "MediaTek", "qualcomm": "Qualcomm", "broadcom": "Broadcom",
}


def short_name(name):
    lowered = name.lower()
    for key, value in OVERRIDES.items():
        if lowered.startswith(key):
            return value
    cleaned = name
    for _ in range(3):
        cleaned = SUFFIX.sub("", cleaned).strip(" ,.-")
    return (cleaned or name).strip()[:40]


def main(source):
    rows = {}
    with open(source, newline="", encoding="utf-8", errors="replace") as handle:
        for row in csv.DictReader(handle):
            prefix = row["Assignment"].strip().upper()
            if row["Registry"] == "MA-L" and re.fullmatch(r"[0-9A-F]{6}", prefix):
                rows[prefix] = short_name(row["Organization Name"].strip())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(OUT, "wt", encoding="utf-8", compresslevel=9) as out:
        out.write("# IEEE MA-L registry, short names. Rebuild with tools/build_oui.py\n")
        for prefix in sorted(rows):
            out.write(f"{prefix}\t{rows[prefix]}\n")
    print(f"{len(rows)} prefixes -> {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main(sys.argv[1])
