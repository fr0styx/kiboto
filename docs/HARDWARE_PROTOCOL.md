# Kiboto — Hardware Protocol & Interface Reference

This document provides a low-level specification of the hardware interfaces, serial packet protocols, sysfs thermal paths, direct framebuffer bindings, and input mechanisms used by Kiboto.

---

## 1. Supported Hardware Platforms

| Chassis / Subsystem | Fan control | Fan Channels | LCD Display | Light bar link |
|---|---|---|---|---|
| **ZettLab D8U** | `zettlab_d8_fans` hwmon driver, else MMIO (3.3) | 2x Disk + 1x CPU | 172×640 (rotated 270°) | USB serial (`/dev/serial/by-id/*ZettOS_RGB*`) |
| **ZettLab D6U** | `zettlab_d8_fans` hwmon driver, else MMIO (3.3) | 2x Disk + 1x CPU | 172×640 (rotated 270°) | USB serial (`/dev/serial/by-id/*ZettOS_RGB*`) |
| **ZettLab D4** | Standard hwmon / Super I/O; never MMIO | 1x Disk + 1x CPU | Optional | The board's UART, `/dev/ttyS7` |
| **Generic Homelab** | Standard Motherboard it87/nct6775 | Detected hwmon | Direct fb or WebUI only | None (serial ports are not probed) |

`LED_PORT` names the light bar's port when it is somewhere else.

---

## 2. Light Bar Protocol (`backend/hardware/led.py`)

The front light bar takes 11-byte frames over a serial line at **115200 baud, 8N1, raw**. The
D4's bar uses the same frames as the D6/D8 bar.

### 2.1 Frame

```
+-----------+--------+--------------+--------------+-----------+---------+
| Header    | Mode   | Colour 1     | Colour 2     | Delay     | CRC-8   |
| 0xFF 0xFF | 1 byte | R1 G1 B1     | R2 G2 B2     | 1..255    | 1 byte  |
+-----------+--------+--------------+--------------+-----------+---------+
```

The CRC is CRC-8 (polynomial 0x07) over the eight bytes from Mode to Delay. A longer delay is a
slower effect; Kiboto turns the speed slider into it.

### 2.2 Modes

| Mode Byte | Effect | Colours |
|---|---|---|
| `0x00` | Off | none |
| `0x01` | Breathe | colour 1; fades into colour 2 when a second colour is chosen |
| `0x02` | Flow | as above |
| `0x03` | Chase | as above |
| `0x04` | Gradient | colour 1 to colour 2 |
| `0x05` | Flashing | as above |
| `0x06` | Solid | colour 1 (sent in both slots) |

Rainbow is not a mode of the bar: Kiboto sends Solid frames with a moving colour several times a
second. The D4's bar keeps its last effect in its own memory, even across a restart, so it is
written only when the effect changes, and Rainbow is not offered there.

---

## 3. Cooling Subsystem & Sysfs Fan Control

Thermal management interfaces directly with the Linux kernel hardware monitoring subsystem (`sysfs`).

### 3.1 Hwmon Discovery

The daemon traverses `/host/sys/class/hwmon/hwmon*` and drives the first device named:
- `zettlab_d8_fans` or `zettos_pwm_fan` (the Zettlab chassis drivers)
- `nct6775` (Nuvoton Super I/O on standard consumer boards)
- `it87` (ITE Super I/O)

Failing those, it takes the first hwmon device with `pwm*` files. A device the kernel already
cools by itself is left alone. CPU temperatures come from `coretemp` / `k10temp`.

### 3.2 Sysfs Fan Controls & Safety Semantics

| Sysfs Node | Type | Perms | Valid Range | Function |
|---|---|---|---|---|
| `pwm1` | Integer | RW | `0..183` or `0..255` | Rear HDD Fan 1 Duty Cycle |
| `pwm2` | Integer | RW | `0..183` or `0..255` | Rear HDD Fan 2 Duty Cycle |
| `pwm3` | Integer | RW | `0..183` or `0..255` | CPU Fan Duty Cycle |
| `pwm1_enable` | Integer | RO/RW | `1` (Manual), `2` (Auto) | PWM1 mode control |
| `pwm2_enable` | Integer | RO/RW | `1` (Manual), `2` (Auto) | PWM2 mode control |
| `pwm3_enable` | Integer | RW | `1` (Manual), `2` (Auto) | PWM3 mode control |
| `fan1_input` | Integer | RO | RPM | Fan 1 Tachometer speed |
| `fan2_input` | Integer | RO | RPM | Fan 2 Tachometer speed |
| `fan3_input` | Integer | RO | RPM | Fan 3 Tachometer speed |

#### Hardware Safety Guarantees:
1. **Critical Temperature Floor**: Any HDD reading >= 55 °C, or a CPU within 15 °C of its own limit for six seconds (at once within 5 °C; 80 and 90 °C when it reports no limit), triggers a hard hardware override setting PWM to 100% duty cycle.
2. **Watchdog Failsafe**: If the control daemon crashes or stalls for > 15 seconds, firmware control (`pwmN_enable = 2`) is automatically restored.
3. **Shutdown Failsafe**: On `SIGTERM` or `SIGINT`, fans are locked to full speed / firmware auto before process termination.
4. **State Pruning & Non-Blocking Sysfs Reads**: Fan state trackers are purged via `cleanup_stale_fan_trackers()` each cycle to prevent memory leaks from detached or renumbered hardware, and sysfs reads are executed non-blocking.
5. **Parallel SMART Telemetry**: Drive health checks run concurrently (`ThreadPoolExecutor`) so slow spinning drives cannot starve time-critical UPS battery telemetry.
6. **Zero RPM Fan Mode & Binary Motor Cutoff**: HDD bay exhaust fans (`pwm1`, `pwm2`) can stop completely (`0 PWM`) only when all assigned bay drives are spun down in standby and thermal conditions are cool ($\le 34^\circ\text{C}$). To protect BLDC fan motors from electrical stall current and coil buzzing, duty cycles between 1 and 57 PWM are strictly prohibited (snapped to 0 or 58). Upon restart from 0, a non-blocking 2.0-second `150 PWM` kickstart pulse is automatically applied to overcome rotor stiction.
7. **Absolute CPU Fan Invariance**: CPU cooling (`pwm3`) is strictly isolated and immune to Zero RPM stop commands; it is unconditionally maintained at $\ge 58\text{ PWM}$ (~950 RPM) or higher at all times.
8. **NVMe Wind-Tunnel & Subsystem Interlocks**: Zero RPM is automatically revoked if any M.2 NVMe SSD exceeds $50^\circ\text{C}$ to maintain convective wind-tunnel cooling, or during active Unraid `mover` or `parity_check` operations.

### 3.3 Direct Userspace MMIO Fallback (`0xFE0B0456`)

To ensure seamless fan control on modern Linux kernels (e.g. Unraid 7.3.3+, custom homelab kernels, or Alpine) where out-of-tree kernel modules (`zettlab_d8_fans.ko`) may not be compiled or loaded, Kiboto features a built-in **Direct Userspace MMIO Fallback Engine**:

- **Physical Base Address**: `0xFE0B0456`
- **Device Access**: `/dev/mem` (or container mount `/host/dev/mem`) with `cgroup2fs` rule `'c 1:1 rwm'` and `cap_add: [SYS_RAWIO]`.
- **Register Architecture**:

| Offset | Width | Access | Semantics | Description |
|---|---|---|---|---|
| `+0x00` | 16-bit BE | RO | RPM (`0..8000`) | Disk Zone 1 Tachometer (Bays 1–4) |
| `+0x02` | 8-bit | RW | PWM (`0..183`) | Disk Zone 1 PWM Duty Cycle |
| `+0x03` | 16-bit BE | RO | RPM (`0..8000`) | Disk Zone 2 Tachometer (Bays 5–8) |
| `+0x05` | 8-bit | RW | PWM (`0..183`) | Disk Zone 2 PWM Duty Cycle |
| `+0x06` | 16-bit BE | RO | RPM (`0..8000`) | CPU Package Fan Tachometer |
| `+0x08` | 8-bit | RW | `0` = Auto, `58..183` = Manual | CPU Package Fan PWM Duty Cycle |

- **Automatic Failover**: When `_find_hwmon()` detects no compatible kernel driver, `ZettlabMmioFanController` memory-maps the physical page on Zettlab/Aoostar hardware without requiring any kernel module rebuilds or host reboots.

---

## 4. Direct LCD Framebuffer (`/dev/fb0`)

The physical front-panel telemetry screen is driven directly via the Linux Framebuffer driver.

### 4.1 Panel Geometry & Memory Mapping

```
Native Panel Orientation (Portrait):
   +-----------------------+
   | (0, 0)         W: 172 |
   |                       |
   |                       |
   |                       |
   |                       |  Height: 640
   |                       |
   |                       |
   |              (171,639)|
   +-----------------------+
Hardware Stride: 704 bytes / row (padded)
Pixel Format: 32-bit BGRA (8 bits per channel)
```

### 4.2 Rendering Pipeline

1. **Frame source** (`LCD_RENDERER`): the built-in renderer draws the page with Pillow and rotates it to the portrait panel; the Chromium renderer captures `index.html?mode=lcd` from headless Chromium, rendered with an upright portrait transform (`transform: rotate(90deg) translate(0, -172px)`).
2. **Buffer Alignment**:
   - Padded row-stride to align with 704-byte hardware stride.
   - Converted to 32-bit BGRA, or to RGB565 on 16-bit framebuffers.
3. **Memory-Mapped Framebuffer I/O**: Direct framebuffer memory map (`mmap.mmap`) writes pixel data with explicit `fb_mem.close()` in `finally` blocks to prevent descriptor leaks.
4. **Crash Resiliency**: the Chromium renderer backs off from 2 s to 60 s between restarts; the built-in renderer has no browser to restart.
5. **Backlight Control**: Display brightness is regulated via `/sys/class/backlight/*/brightness`.

---

## 5. Front-Panel Button & Event Daemon

The chassis front-panel momentary switch is handled through Linux GPIO sysfs or the `evdev` event interface.

### 5.1 Click Thresholds & Actions

- **Debounce Window**: 50ms noise rejection filter.
- **Short Press (< 1000ms)**:
  - If LCD is sleeping: Wakes display and restores backlight.
  - If LCD is awake: Cycles dashboard carousel pages.
- **Long Press (>= 2000ms)**:
  - Initiates one-touch storage ingest / SD card copy workflow.
  - Confirmation status is displayed directly on the physical screen.
