# LAN testing — share the SLIC Portal on your local network

Use this when a colleague on the **same Wi-Fi / Ethernet** should open the portal in their browser for a short test. It does **not** change `.env`. The Python API stays on this PC only (`127.0.0.1:8510`).

## Preferred: SLIC Manager

1. **Firewall (once, as administrator)**  
   Right-click `allow_lan_firewall.bat` → **Run as administrator**.  
   Opens inbound **TCP 8000** and **TCP 8080** for the local subnet on the **Private** profile only (not 8510 or 5173).

2. **Start the manager**  
   Double-click `run_slic_manager.bat` (or `python tools/slic_manager.py`).

3. **Switch mode to Network** at the top of the window.  
   Check the Troubleshooting panel: LAN address, Public-profile warning, firewall rules, port ownership.

4. Click **Start all**.  
   The manager builds assets, sets session-only env vars (`APP_URL`, `APP_DEBUG=false`, `SLIC_LAN_MODE=1`, Reverb hosts), and starts services. Give your colleague the URL shown (e.g. `http://192.168.x.x:8000`).

5. Use **Apply changes** after editing code (or enable **Auto-apply**, which asks for confirmation in Network mode so a colleague’s session is not dropped silently).

Closing the manager asks whether to stop the services it started or leave them running.

## Alternate: batch launchers (still work)

- `run_portal_lan.bat` — same Network behaviour without the manager UI.  
- `run_portal_web.bat` — This PC only (localhost).  
Close one launcher before starting the other (same ports).

## Safety

- `APP_DEBUG=false` and `SLIC_LAN_MODE=1` in Network mode — the temporary web **Restart API** button / `DevApiController` stay unavailable.  
- The manager replaces that button for day-to-day restarts on Windows; the button is **left in the codebase** and remains on the pre-deployment removal list.  
- No new unauthenticated routes. The Python API is not reachable from the network.

## Switch back to This PC only

1. In the manager, **Stop all**, switch mode to **This PC only**, then **Start all** — or close the manager and run `run_portal_web.bat`.  
2. Optionally run `remove_lan_firewall.bat` as administrator.
