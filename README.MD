<div align="center">

# ESC Telemetry Studio

<p>
  <img src="./assets/logo.png" alt="Ground Control Station Logo" width="140">
</p>

**Standalone real-time dual-ESC telemetry monitor, crash-safe flight recorder, and MATLAB-grade propulsion data analyzer.**

*Engineered by Murodov Narimonjon Muxtorovich*

![Platform](https://img.shields.io/badge/PLATFORM-WINDOWS_%7C_UBUNTU_LINUX-111827?style=for-the-badge)
![Hardware](https://img.shields.io/badge/ESC-HOBBYWING_PLATINUM_HV_260A_SBEC-0284C7?style=for-the-badge)
![Protocol](https://img.shields.io/badge/TRANSPORT-UDP_5056_%7C_ZERO--LOSS_CSV-16A34A?style=for-the-badge)

</div>

---

## Direct One-Click Asset Download

Download the pre-compiled standalone installer for your operating system from the [Latest GitHub Release](https://github.com/narimonjonmurodov/esc-telemetry-studio/releases/latest) (no Python environment or dependencies required):

| Operating System | Installer Package | Architecture | Direct Download |
| :--- | :--- | :--- | :--- |
| **Ubuntu / Debian Linux** | `esc-telemetry-studio_1.0.0_amd64.deb` | `x86_64` (`amd64`) | [Download `.deb` Installer](https://github.com/narimonjonmurodov/esc-telemetry-studio/releases/latest/download/esc-telemetry-studio_1.0.0_amd64.deb) |
| **Windows 10 / 11** | `ESC_Telemetry_Studio_Setup_1.0.0.exe` | `x64` | [Download `.exe` Installer](https://github.com/narimonjonmurodov/esc-telemetry-studio/releases/latest/download/ESC_Telemetry_Studio_Setup_1.0.0.exe) |

---

## What Problem Does This Solve?

Standard UAV Ground Control Stations (GCS) either hide granular ESC propulsion metrics behind low-rate summary widgets or require deploying an entire mission-control stack just to inspect motor health. **ESC Telemetry Studio** solves this as a dedicated, standalone propulsion engineering workstation:

* **Independent Propulsion Diagnostics:** Deployable on any ground laptop without needing a full GCS or camera control suite—ideal for bench thrust-stand testing, dual-motor synchronization checks, thermal endurance runs, and live flight monitoring.
* **Zero-Loss Capture During RF Dropouts:** Wireless air-to-ground links inevitably experience brief signal dropouts or forwarder restarts. Recording never auto-aborts on link timeout; instead, missed packets (`Seq_Gap`) and forwarder resets are logged explicitly while disk writes are protected via `os.fsync()`.
* **Honest Visual Representation:** Unlike basic plotters that bridge across missing data or distort axes with auto-scaling prefixes, every genuine packet is plotted on true elapsed time with discrete sample markers, `NaN` gap breaks, and red shaded dropout zones.

---

## Hardware & Companion Air-Unit Requirements

> **Important Compatibility Notice:** This application will **not** function standalone without the specific ESC hardware and companion air-unit forwarder listed below.

1. **Supported Electronic Speed Controllers (Exact Model):**
   * **Hobbywing Platinum HV 260A SBEC** (V5 binary telemetry protocol, `0x4857` 19-byte frames). Other ESC brands or firmware protocols are not supported.
2. **Required Companion Air-Unit Forwarder:**
   * **[uav-dual-esc-realtime-telemetry](https://github.com/narimonjonmurodov/uav-dual-esc-realtime-telemetry)** must be running on your onboard companion computer (e.g., NVIDIA Jetson) to parse the Hobbywing MAVLink `TUNNEL` frames and stream event-driven JSON packets to this ground application.
3. **Network Transport:**
   * Ground station machine must be reachable on **UDP Port `5056`** (default target IP `192.168.144.20:5056` in the air-unit forwarder).

---

## End-to-End System Workflow

```text
[Hobbywing Platinum HV 260A SBEC (Port & Starboard)]
                         │  Binary Telemetry (0x4857, 19-byte frames)
                         ▼
[Flight Controller -> Companion Computer (uav-dual-esc-realtime-telemetry)]
                         │  Event-Driven UDP JSON Stream (Port 5056)
                         ▼
[ESC Telemetry Studio (Ground Station Desktop App)]
   ├── EscReceiverThread   : 1 MB OS socket buffer + non-blocking burst drain
   ├── CsvRecordingManager : Unbounded queue -> batched writes + os.fsync() -> 36-column CSV
   ├── Live Dashboard      : Dual-ESC gauges + 60 FPS MATLAB-style real-time plots
   └── Historical Science  : Post-flight inspector, dropout shading & per-parameter stats
```

1. **Airside Ingestion & Forwarding:** The onboard forwarder (`uav-dual-esc-realtime-telemetry`) reads each Hobbywing Platinum HV 260A SBEC frame over UART/MAVLink `TUNNEL`, attaches a monotonic `seq` ID, `Forwarder_Timestamp`, and `trigger_esc` (`1` = Port ESC, `2` = Starboard ESC, `0` = 1 Hz link keepalive), and transmits immediately over UDP `5056`.
2. **Zero-Delay Ground Reception:** `ESC Telemetry Studio` drains all queued UDP datagrams in a non-blocking loop, validates JSON integrity, and pushes every valid packet into an unbounded recording queue before UI rendering.
3. **Crash-Safe CSV Recording:** When **START RECORDING** is active (enabled automatically once the UDP datalink comes online), all 36 telemetry columns are saved in full unrounded precision to `~/Documents/ESC_MNM_Logs/FlightData_ESC_YYYY-MM-DD_HH-MM-SS.csv` with periodic `os.fsync()` disk flushes.
4. **Live & Post-Flight Analysis:** Engineers monitor live RPM, phase current, temperature, voltage, power, consumed mAh, throttle in/out, status flags, and CRC16 in real time, then load any recorded CSV in the **Historical Data Science** tab to inspect exact timestamps, dropout intervals, and independent Min/Max/Average tables.

---

## Key Features

* **Dual-ESC Live Telemetry Cards:** Dedicated Port (ESC 1) and Starboard (ESC 2) panels displaying RPM, Current (`A`), Temperature (`°C`), Power (`W`), Pack Voltage (`V`), Consumed Capacity (`mAh`), Serial Hex ID, Motor State, Throttle In/Out (`%`), Status Code, Valid Frame Counter, RSV, and CRC16.
* **Multi-Parameter Real-Time Matrix:** Toggle any combination of 13 live dual-ESC curves (`Core 5`, `Select All`, or individual parameters) rendered at 60 FPS with MATLAB dark-theme styling and `+` axis crosshairs.
* **Datalink-Gated Manual Recording:** Prevents empty recordings when offline, stays active through temporary radio dropouts, logs exact packet loss in `Seq_Gap`, and finalizes cleanly on manual stop or app exit.
* **Historical Flight Data Inspector:**
  * Plots against true airside `Forwarder_Timestamp` elapsed seconds.
  * Automatically breaks lines and highlights RF/ESC dropouts in translucent red (`⚠ DATA DROPOUT / GAP`) with full-width hover inspection.
  * Supports **Raw True Values** and **Normalized (0–100%)** comparison modes, toggleable **Keepalive (`Trigger=0`)** filtering, toggleable **Data Markers**, and a **Summary** table with independent per-parameter Min, Max, and Average metrics.

---

## Installation & Quick Start

### Ubuntu / Debian Linux
```bash
sudo apt install ./esc-telemetry-studio_1.0.0_amd64.deb
esc-telemetry-studio
```
*(Also available directly from your Ubuntu Applications menu as **ESC Telemetry Studio**.)*

### Windows 10 / 11
1. Run `ESC_Telemetry_Studio_Setup_1.0.0.exe`.
2. Launch **ESC Telemetry Studio** from the Start Menu or Desktop shortcut.

### Running From Source (Python 3.12+)
```bash
pip install pyqt5 pyqtgraph
python ESC-Monitor.py
```

### Connecting Telemetry
1. Ensure your ground PC network interface is configured on the datalink subnet (e.g., `192.168.144.20`) with UDP port `5056` open.
2. Start [uav-dual-esc-realtime-telemetry](https://github.com/narimonjonmurodov/uav-dual-esc-realtime-telemetry) on the air unit with Hobbywing Platinum HV 260A SBEC ESCs connected.
3. Confirm the top-left indicator turns green (**`● DATALINK ONLINE (Port 5056)`**) and click **`▶ START RECORDING`**.