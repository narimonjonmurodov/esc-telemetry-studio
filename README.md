<div align="center">

<img src="./assets/logo.png" alt="ESC Telemetry Studio logo" width="140">

# ESC Telemetry Studio

**Real-time dual-ESC telemetry monitor, crash-safe flight recorder, and MATLAB-style propulsion data analyzer.**

[![Release](https://img.shields.io/github/v/release/narimonjonmurodov/esc-telemetry-studio?style=for-the-badge&color=1f6feb&label=RELEASE)](https://github.com/narimonjonmurodov/esc-telemetry-studio/releases/latest)
![Platform](https://img.shields.io/badge/PLATFORM-WINDOWS_%7C_LINUX-111827?style=for-the-badge&logo=linux&logoColor=white)
![Python](https://img.shields.io/badge/PYTHON-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![Qt](https://img.shields.io/badge/GUI-PyQt5_%2B_pyqtgraph-41CD52?style=for-the-badge&logo=qt&logoColor=white)
<br>
![Hardware](https://img.shields.io/badge/ESC-HOBBYWING_PLATINUM_HV_260A_SBEC-0284C7?style=for-the-badge)
![Transport](https://img.shields.io/badge/TRANSPORT-UDP_5056-16A34A?style=for-the-badge)
![Recording](https://img.shields.io/badge/RECORDING-ZERO--LOSS_CSV-F59E0B?style=for-the-badge)

[**Download**](#-download) · [**Features**](#-key-features) · [**Quick Start**](#-quick-start) · [**Run from Source**](#-run-from-source) · [**Data Format**](#-data-formats) · [**Troubleshooting**](#-troubleshooting)

<br>

<img src="./assets/screenshot-live-dashboard.png" alt="ESC Telemetry Studio live dashboard" width="100%">

<sub><i>Live Data Dashboard on Ubuntu, showing simulated dual-ESC test telemetry with the <b>Core 5</b> parameters selected.</i></sub>

</div>

---

## 📑 Table of Contents

- [Overview](#-overview)
- [Key Features](#-key-features)
- [Download](#-download)
- [Hardware Requirements](#-hardware-requirements)
- [System Architecture](#-system-architecture)
- [Quick Start](#-quick-start)
- [Run from Source](#-run-from-source)
- [Using the Application](#-using-the-application)
- [Data Formats](#-data-formats)
- [Troubleshooting](#-troubleshooting)
- [Project Structure](#-project-structure)
- [Related Projects](#-related-projects)
- [Author](#-author)

---

## 🔭 Overview

Standard UAV Ground Control Stations either hide detailed ESC propulsion data behind low-rate summary widgets, or require a full mission-control stack just to check motor health. **ESC Telemetry Studio** is a dedicated, standalone propulsion engineering workstation that runs on any ground laptop.

| | Problem | How ESC Telemetry Studio solves it |
| :---: | :--- | :--- |
| 🛠️ | Motor diagnostics need a full GCS | Standalone app for bench thrust-stand tests, dual-motor sync checks, thermal endurance runs and live flight monitoring |
| 📡 | RF dropouts corrupt or abort logs | Recording never auto-aborts on link loss; missed packets are logged in `Seq_Gap` and disk writes are protected with `os.fsync()` |
| 📉 | Plotters hide gaps and distort data | Every real packet is plotted on true elapsed time with `NaN` gap breaks and red shaded dropout zones |

---

## ✨ Key Features

<table>
<tr>
<td width="50%" valign="top">

### 📡 Live Data Dashboard
- Dedicated **Port (ESC 1)** and **Starboard (ESC 2)** cards
- RPM, phase current, temperature, power, pack voltage, consumed mAh
- Serial ID, motor state, throttle in/out, status code, valid frames, RSV, CRC16
- **13 toggleable live curves** (`Core 5`, `Select All`, or individually) in a MATLAB dark theme with crosshairs
- Live counters for sequence, dropped and corrupt packets

</td>
<td width="50%" valign="top">

### 💾 Crash-Safe Recorder
- Recording unlocks only when the **datalink is online**, so there are no empty logs
- Keeps recording through temporary radio dropouts
- Unbounded queue → batched writes → periodic `os.fsync()`
- **36-column CSV** in full, unrounded precision
- Finalizes cleanly on manual stop or app exit

</td>
</tr>
<tr>
<td width="50%" valign="top">

### 📜 Historical Data Science
- Load any recorded CSV and plot against true airside `Forwarder_Timestamp`
- Automatic line breaks and red `⚠ DATA DROPOUT / GAP` shading
- **Raw** and **Normalized (0–100 %)** comparison modes
- Toggle keepalive (`Trigger=0`) filtering and data markers
- Summary table with per-parameter **Min / Max / Average**

</td>
<td width="50%" valign="top">

### ⚡ High-Throughput Receiver
- Dedicated `QThread` UDP listener on port `5056`
- 1 MB OS socket buffer and non-blocking burst drain
- JSON schema validation with a corrupt-packet counter
- Every valid packet is queued for recording **before** UI rendering
- Cross-platform: **Windows 10/11** and **Ubuntu/Debian Linux**

</td>
</tr>
</table>

---

## 📦 Download

Pre-built installers are available on the [**Latest Release**](https://github.com/narimonjonmurodov/esc-telemetry-studio/releases/latest) page. They do not need Python or any other dependencies.

| Operating System | Package | Architecture | Download |
| :--- | :--- | :---: | :---: |
| 🐧 **Ubuntu / Debian Linux** | `esc-telemetry-studio_1.0.0_amd64.deb` | `x86_64` | [**⬇ .deb installer**](https://github.com/narimonjonmurodov/esc-telemetry-studio/releases/latest/download/esc-telemetry-studio_1.0.0_amd64.deb) |
| 🪟 **Windows 10 / 11** | `ESC_Telemetry_Studio_Setup_1.0.0.exe` | `x64` | [**⬇ .exe installer**](https://github.com/narimonjonmurodov/esc-telemetry-studio/releases/latest/download/ESC_Telemetry_Studio_Setup_1.0.0.exe) |

---

## 🔌 Hardware Requirements

> [!IMPORTANT]
> ESC Telemetry Studio is a **ground-side receiver**. It shows data only when the ESC hardware and the companion air-unit forwarder below are running.

| Component | Requirement |
| :--- | :--- |
| **ESC** | **Hobbywing Platinum HV 260A SBEC** (V5 binary telemetry, `0x4857` 19-byte frames). Other ESC brands and protocols are not supported. |
| **Air-unit forwarder** | [**uav-dual-esc-realtime-telemetry**](https://github.com/narimonjonmurodov/uav-dual-esc-realtime-telemetry) running on the companion computer (e.g. NVIDIA Jetson). It parses the MAVLink `TUNNEL` frames and streams JSON over UDP. |
| **Network** | The ground PC must be reachable on **UDP port `5056`**. The forwarder's default target is `192.168.144.20:5056`. |

---

## 🏗️ System Architecture

```text
┌──────────────────────────────────────────────────────────────┐
│  Hobbywing Platinum HV 260A SBEC  ×2  (Port & Starboard)     │
└──────────────────────────────┬───────────────────────────────┘
                               │  Binary telemetry (0x4857, 19-byte frames)
                               ▼
┌──────────────────────────────────────────────────────────────┐
│  Flight Controller → Companion Computer                      │
│  uav-dual-esc-realtime-telemetry  (seq, timestamp, trigger)  │
└──────────────────────────────┬───────────────────────────────┘
                               │  Event-driven JSON over UDP :5056
                               ▼
┌──────────────────────────────────────────────────────────────┐
│  ESC Telemetry Studio  (Ground Station)                      │
│   ├─ EscReceiverThread   1 MB buffer · burst drain · validate│
│   ├─ CsvRecordingManager queue → batched write → os.fsync()  │
│   ├─ Live Dashboard      dual-ESC gauges · real-time plots   │
│   └─ Historical Science  CSV inspector · dropouts · stats    │
└──────────────────────────────────────────────────────────────┘
```

1. **Airside forwarding.** The forwarder reads each ESC frame, attaches a monotonic `seq`, a `timestamp` and a `trigger_esc` (`1` = Port, `2` = Starboard, `0` = 1 Hz keepalive), then sends it over UDP right away.
2. **Ground reception.** The receiver thread drains every queued datagram, validates the JSON, and queues each valid packet for recording before the UI renders it.
3. **Recording.** While recording, all 36 columns are written to `~/Documents/ESC_FlightData_Logs/YYYY-MM-DD_HH-MM-SS.csv` with periodic disk syncs.
4. **Analysis.** Monitor live, then open any CSV in the **Historical Data Science** tab.

---

## 🚀 Quick Start

### 🐧 Ubuntu / Debian Linux

```bash
sudo apt install ./esc-telemetry-studio_1.0.0_amd64.deb
```

```bash
esc-telemetry-studio
```

You can also launch **ESC Telemetry Studio** from the Applications menu.

### 🪟 Windows 10 / 11

1. Run `ESC_Telemetry_Studio_Setup_1.0.0.exe` and follow the installer.
2. Launch **ESC Telemetry Studio** from the Start Menu or the desktop shortcut.
3. When Windows Defender Firewall asks, click **Allow access** so that UDP port `5056` can receive data.

### 📶 Connect to the Telemetry Stream

1. Put the ground PC's network interface on the datalink subnet (e.g. `192.168.144.20`).
2. Start [uav-dual-esc-realtime-telemetry](https://github.com/narimonjonmurodov/uav-dual-esc-realtime-telemetry) on the air unit with both ESCs connected.
3. Wait for the top-left indicator to turn green: **`● DATALINK ONLINE (Port 5056)`**.
4. Click **`▶ START RECORDING`**. Click **`⏹ STOP RECORDING`** to finalize the CSV.

---

## 🐍 Run from Source

**Requirements:** Python **3.10+**, `PyQt5`, `pyqtgraph`

<details open>
<summary><b>🐧 Linux (Ubuntu / Debian)</b></summary>

```bash
git clone https://github.com/narimonjonmurodov/esc-telemetry-studio.git
```

```bash
cd esc-telemetry-studio
```

```bash
python3 -m venv .venv && source .venv/bin/activate
```

```bash
pip install pyqt5 pyqtgraph
```

```bash
python3 esc-telemetry-studio.py
```

> [!TIP]
> If Qt reports a missing `xcb` platform plugin, install the system library with `sudo apt install libxcb-xinerama0`.

</details>

<details open>
<summary><b>🪟 Windows (PowerShell)</b></summary>

```powershell
git clone https://github.com/narimonjonmurodov/esc-telemetry-studio.git
cd esc-telemetry-studio
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install pyqt5 pyqtgraph
py esc-telemetry-studio.py
```

</details>

---

## 🖥️ Using the Application

| Element | Description |
| :--- | :--- |
| **`● DATALINK ONLINE / OFFLINE`** | Green when valid packets arrive on UDP `5056`. Turns red after about 0.5 s without data. |
| **`▶ START RECORDING`** | Enabled only while the datalink is online. Starts a new timestamped CSV session. |
| **`⏹ STOP RECORDING`** | Flushes, syncs and closes the current CSV. |
| **📡 Live Data Dashboard** | Dual-ESC cards, packet counters (`Seq`, `Dropped`, `Corrupt`, `Trigger`, `Active ESCs`) and the real-time plot matrix. |
| **📜 Historical Data Science** | Load a recorded CSV, select parameters, switch Raw/Normalized modes, and view the Min/Max/Average summary. |

**Default log location**

| OS | Path |
| :--- | :--- |
| Linux | `~/Documents/ESC_FlightData_Logs/` |
| Windows | `C:\Users\<you>\Documents\ESC_FlightData_Logs\` |

---

## 📄 Data Formats

<details>
<summary><b>Incoming UDP JSON packet (port 5056)</b></summary>

Every datagram must be a JSON object that contains `esc1` and `esc2` objects. Datagrams that fail validation are counted as **Corrupt**.

```json
{
  "seq": 1024,
  "timestamp": 1733923200.512,
  "trigger_esc": 1,
  "active_escs": 2,
  "esc1": {
    "connected": true, "serial": "0x485701A3", "rpm": 4520,
    "voltage": 49.2, "current": 48.9, "temp": 37, "status": 0,
    "thr_in": 35, "thr_out": 34, "motor_on": true,
    "rsv": 0, "crc16": "0x1F2E", "frames_ok": 1024, "total_mah": 92.0
  },
  "esc2": { "...": "same fields as esc1" }
}
```

</details>

<details>
<summary><b>Recorded CSV columns (36)</b></summary>

| Group | Columns |
| :--- | :--- |
| **Packet** | `Timestamp_UTC`, `Packet_Seq`, `Forwarder_Timestamp`, `Trigger_ESC`, `Active_ESCs` |
| **ESC 1** | `ESC1_Connected`, `ESC1_Serial`, `ESC1_RPM`, `ESC1_Voltage_V`, `ESC1_Current_A`, `ESC1_Power_W`, `ESC1_Consumed_mAh`, `ESC1_Temp_C`, `ESC1_Status`, `ESC1_Thr_In`, `ESC1_Thr_Out`, `ESC1_Motor_On`, `ESC1_RSV`, `ESC1_CRC16`, `ESC1_Frames_OK` |
| **ESC 2** | `ESC2_Connected`, `ESC2_Serial`, `ESC2_RPM`, `ESC2_Voltage_V`, `ESC2_Current_A`, `ESC2_Power_W`, `ESC2_Consumed_mAh`, `ESC2_Temp_C`, `ESC2_Status`, `ESC2_Thr_In`, `ESC2_Thr_Out`, `ESC2_Motor_On`, `ESC2_RSV`, `ESC2_CRC16`, `ESC2_Frames_OK` |
| **Integrity** | `Seq_Gap`: packets missed since the previous recorded packet |

</details>

---

## 🩺 Troubleshooting

| Symptom | Fix |
| :--- | :--- |
| Indicator stays **● DATALINK OFFLINE** | Check that the ground PC IP matches the forwarder's target (`192.168.144.20` by default) and that the forwarder is running. |
| No data on **Linux** with a firewall enabled | `sudo ufw allow 5056/udp` |
| No data on **Windows** | Allow the app in Windows Defender Firewall, or add an inbound rule as Administrator: `netsh advfirewall firewall add rule name="ESC Telemetry Studio" dir=in action=allow protocol=UDP localport=5056` |
| **Corrupt** counter increasing | Another program is sending non-telemetry data to port `5056`, or the forwarder version does not match. |
| **Dropped** counter increasing | RF link packet loss. The gaps are logged in `Seq_Gap` and shaded red in Historical Data Science. |
| `pyqtgraph` is required error | `pip install pyqtgraph` |
| Port `5056` already in use | Close any other instance of the app or any other UDP listener on that port. |

---

## 🗂️ Project Structure

```text
esc-telemetry-studio/
├── esc-telemetry-studio.py   # Complete application (receiver, recorder, UI, analytics)
├── assets/
│   ├── logo.png                    # Application logo
│   └── screenshot-live-dashboard.png
└── README.md
```

---

## 🔗 Related Projects

- **[uav-dual-esc-realtime-telemetry](https://github.com/narimonjonmurodov/uav-dual-esc-realtime-telemetry)**: the companion air-unit forwarder that produces the UDP stream this app consumes.

---

## 👤 Author

<div align="center">

**Murodov Narimonjon Muxtorovich**

[![GitHub](https://img.shields.io/badge/GitHub-narimonjonmurodov-181717?style=for-the-badge&logo=github)](https://github.com/narimonjonmurodov)

<sub>If this project helps your propulsion testing, consider giving it a ⭐ on GitHub.</sub>

</div>
