# XavierNX-LLM GUI

Portrait touchscreen chat and live cluster-monitor UI designed for a 7-inch 1024×600 HDMI capacitive touchscreen rotated **90° counterclockwise (left)** to **600×1024**.

- **Zero external Python/JS dependencies**: pure Python 3.8+ standard library backend (~10–15 MB RAM) and vanilla HTML/CSS/JS frontend, safe to co-locate on an 8 GB Jetson Xavier NX coordinator node during 6-node distributed inference.
- **Telegram-inspired simplified exhibition chat UI**:
  - **Header**: Large LLM model title + top-right Settings (`⚙`) button.
  - **Screen 1**: Tap-friendly preset prompt cards (editable in Settings) + optional free-text input bar.
  - **Screen 2**: Selected question bubble + large streaming AI response callout bubble + Stop / Back-to-Screen-1 buttons.
- **Tuned Mistral 5 Nano without thinking or tool calls**: sends `reasoning_budget_tokens: 0` with `reasoning_effort: low` and omits `tools` so replies stream directly without `[THINK]` latency or tool invocations.
- **Always-visible performance strip & 6-node heatmap dock**: large exhibition-readable `tok/s` and total cluster power (`W`) readouts above 6 Jetson node tiles (`node1`–`node6`) that shift from cool idle to amber/crimson red as GPU/compute load concentrates.
- **0.0.0.0 network preview**: open from any desktop browser to preview the exact 600×1024 portrait layout (`Fit` / `1:1` / `Fill`) before connecting an HDMI display.

## Quick Start

All site-specific settings (SSH username, hostnames/IPs, LLM endpoint, port) are isolated in a git-ignored `.env` file.

```bash
cp .env.example .env
# Replace <SSH_USER>, <MODEL_ALIAS> and each <NODE_N_HOST> in .env.
# Set LLM_API_BASE and adjust the node list for your cluster.
python3 server.py
```

Open `http://<coordinator-ip>:8085/` in a browser (use `?kiosk=1` for frameless 600×1024 fullscreen).

### Offline UI Preview (Mock Telemetry)

To preview the UI without a live Jetson cluster:

```bash
TELEMETRY_MODE=mock python3 server.py
```

## Configuration (`.env`)

| Variable | Description |
| --- | --- |
| `GUI_HOST` / `GUI_PORT` | HTTP listen address and port (default `0.0.0.0:8085`). |
| `LLM_API_BASE` | OpenAI-compatible `llama-server` URL (default `http://127.0.0.1:8080`). |
| `LLM_MODEL` | Model alias sent to `/v1/chat/completions` (default `mistral-5-nano-iq2_xxs`). |
| `LLM_DISPLAY_NAME` | Optional display label shown in the top header (defaults to `LLM_MODEL`). |
| `NODE_USER` | SSH username for remote `tegrastats` collection. |
| `CLUSTER_NODES` | Comma-separated `<label>:<ssh_host_or_local>[:<role>]` entries for the bottom dock. |
| `TELEMETRY_MODE` | `auto` (default), `tegrastats`, or `mock`. |
| `TELEMETRY_INTERVAL_MS` | Sampling & SSE push interval in ms (default `600`). |
| `DATA_DIR` | Directory where user-edited presets/system prompt (`settings.json`) are saved. |

## Running as a Service

```bash
sed "s|<USER>|$USER|g; s|<GUI_DIR>|$PWD|g" systemd/xaviernx-llm-gui.service.example \
  | sudo tee /etc/systemd/system/xaviernx-llm-gui.service >/dev/null
sudo systemctl daemon-reload
sudo systemctl enable --now xaviernx-llm-gui.service
```

## HDMI 7" Touchscreen (Physical 90° CCW / `xrandr --rotate right`)

When connecting the 1024×600 HDMI capacitive touchscreen (e.g. USB HID `222a:0001` ILITEK-TOUCH, supported out of the box by Linux `hid-multitouch` + Xorg `libinput`) physically tilted 90° counterclockwise:

1. Install the libinput touchscreen calibration matrix matching `xrandr --rotate right`:
   ```bash
   sudo cp kiosk/99-xaviernx-llm-touch-rotate-right.conf /etc/X11/xorg.conf.d/
   ```
2. Launch fullscreen rotated portrait kiosk (mouse pointer enabled, touch acts as mouse click/drag):
   ```bash
   chmod +x kiosk/start-kiosk.sh
   DISPLAY=:0 ./kiosk/start-kiosk.sh http://127.0.0.1:8085/?kiosk=1
   ```
3. Optional auto-start on boot via `kiosk/xaviernx-llm-kiosk.service.example`.
