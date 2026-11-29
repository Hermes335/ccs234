# Installation and validation

See README.md for the exact PowerShell commands. Use a fresh virtual environment inside SourceCode, install requirements.txt and launch main.py. Runtime dependencies are psutil and reportlab. The local browser interface uses only included HTML, CSS and JavaScript assets.

Supported platform: Windows, Python 3.10 or newer. Live probes require Windows iphlpapi.dll. The local web interface and mocked test logic can run elsewhere.

After launching, open the printed 127.0.0.1 URL if the browser does not open automatically. The startup state has no measurements and no probes run automatically. Refresh adapters. Only authorize networks you own or may test. For a safe rehearsal, inspect the UI and export an empty report without enabling discovery or connectivity tests; missing measurements must remain N/A.

Administrator rights are optional and only needed to add or remove Windows Firewall block rules from Access control; use `Start Network Monitor (Admin).bat` for that. To undo every rule the app created, use *Remove all rules made by this app*, or run `Remove-NetFirewallRule -Group 'CCS234 Network Monitor'` in an elevated PowerShell.

Acceptance checks: run pytest; perform four probes against an authorized local target; independently calculate mean, maximum and loss; save a report; open it and compare with the screen. Keep raw measurements private and record genuine timestamps.
