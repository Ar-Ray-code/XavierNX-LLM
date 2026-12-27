#!/usr/bin/env python3
"""Lightweight real-time telemetry collector for Jetson cluster nodes.

Collects GPU%, CPU%, EMC%, RAM, temperature, and module power (VDD_IN) via
persistent `tegrastats` streams (local or over SSH) with minimal CPU/RAM
footprint, plus sysfs fallback and optional mock mode for UI previewing.
Compatible with Python 3.8+ standard library only.
"""

import math
import os
import random
import re
import subprocess
import threading
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional

RAM_RE = re.compile(r"RAM\s+(\d+)/(\d+)MB")
GR3D_RE = re.compile(r"GR3D_FREQ\s+(\d+)%(?:@(\d+))?")
EMC_RE = re.compile(r"EMC_FREQ\s+(\d+)%(?:@(\d+))?")
CPU_RE = re.compile(r"CPU\s+\[([^\]]+)\]")
CPU_CORE_RE = re.compile(r"(\d+)%@(\d+)")
VDD_IN_RE = re.compile(r"VDD_IN\s+(\d+)mW")
TEMP_GPU_RE = re.compile(r"GPU@([\d.]+)C")
TEMP_CPU_RE = re.compile(r"CPU@([\d.]+)C")
TEMP_THM_RE = re.compile(r"thermal@([\d.]+)C")


def parse_tegrastats_line(line: str) -> Optional[Dict[str, Any]]:
    """Parse one line of Jetson tegrastats output into normalized metrics."""
    ram_m = RAM_RE.search(line)
    gr3d_m = GR3D_RE.search(line)
    if not ram_m and not gr3d_m:
        return None

    ram_used = int(ram_m.group(1)) if ram_m else 0
    ram_total = int(ram_m.group(2)) if ram_m else 0
    ram_pct = round((ram_used / ram_total) * 100.0, 1) if ram_total > 0 else 0.0

    gpu_pct = int(gr3d_m.group(1)) if gr3d_m else 0
    gpu_mhz = int(gr3d_m.group(2)) if (gr3d_m and gr3d_m.group(2)) else 0

    emc_m = EMC_RE.search(line)
    emc_pct = int(emc_m.group(1)) if emc_m else 0

    cpu_pct = 0.0
    cpu_m = CPU_RE.search(line)
    if cpu_m:
        vals = [int(m.group(1)) for m in CPU_CORE_RE.finditer(cpu_m.group(1))]
        if vals:
            cpu_pct = round(sum(vals) / len(vals), 1)

    vdd_m = VDD_IN_RE.search(line)
    power_w = round(int(vdd_m.group(1)) / 1000.0, 2) if vdd_m else None

    temp_c = None
    for rx in (TEMP_GPU_RE, TEMP_THM_RE, TEMP_CPU_RE):
        tm = rx.search(line)
        if tm:
            try:
                temp_c = round(float(tm.group(1)), 1)
                break
            except ValueError:
                pass

    # Compute concentration score (0-100): GPU load is primary during LLM inference,
    # supplemented by EMC bandwidth and CPU activity.
    heat = min(
        100,
        int(round(max(gpu_pct, 0.72 * gpu_pct + 0.28 * emc_pct, 0.50 * cpu_pct))),
    )

    return {
        "online": True,
        "gpu_pct": gpu_pct,
        "gpu_mhz": gpu_mhz,
        "cpu_pct": cpu_pct,
        "emc_pct": emc_pct,
        "ram_used_mb": ram_used,
        "ram_total_mb": ram_total,
        "ram_pct": ram_pct,
        "temp_c": temp_c,
        "power_w": power_w,
        "heat": heat,
        "updated_at": time.time(),
    }


def parse_cluster_nodes(spec: str) -> List[Dict[str, str]]:
    """Parse CLUSTER_NODES env spec: 'label:host[:role],...'."""
    nodes: List[Dict[str, str]] = []
    for raw in spec.split(","):
        item = raw.strip()
        if not item:
            continue
        parts = item.split(":")
        label = parts[0].strip()
        host = parts[1].strip() if len(parts) > 1 else "local"
        role = parts[2].strip() if len(parts) > 2 else ""
        nodes.append({"id": label, "label": label, "host": host, "role": role})
    if not nodes:
        for i in range(1, 7):
            nodes.append(
                {
                    "id": f"node{i}",
                    "label": f"node{i}",
                    "host": "local" if i == 2 else f"node-0{i}.local",
                    "role": "HOST" if i == 2 else ("SRV" if i == 4 else "RPC"),
                }
            )
    return nodes


class LogBuffer:
    """Thread-safe bounded ring buffer for structured live log entries."""

    def __init__(self, maxlen: int = 250) -> None:
        self._lock = threading.Lock()
        self._items: Deque[Dict[str, Any]] = deque(maxlen=maxlen)
        self._seq = 0
        self._listeners: List[Callable[[Dict[str, Any]], None]] = []

    def add(self, source: str, message: str, level: str = "info") -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            entry = {
                "id": self._seq,
                "ts": time.time(),
                "time": time.strftime("%H:%M:%S"),
                "level": level,
                "source": source,
                "message": message,
            }
            self._items.append(entry)
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(entry)
            except Exception:
                pass
        return entry

    def recent(self, limit: int = 120) -> List[Dict[str, Any]]:
        with self._lock:
            if limit <= 0:
                return list(self._items)
            return list(self._items)[-limit:]

    def clear(self) -> None:
        with self._lock:
            self._items.clear()

    def subscribe(self, cb: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            self._listeners.append(cb)

    def unsubscribe(self, cb: Callable[[Dict[str, Any]], None]) -> None:
        with self._lock:
            try:
                self._listeners.remove(cb)
            except ValueError:
                pass


class ClusterTelemetry:
    """Background collector maintaining latest metrics for every cluster node."""

    def __init__(
        self,
        nodes: List[Dict[str, str]],
        node_user: str,
        interval_ms: int,
        mode: str,
        logs: LogBuffer,
    ) -> None:
        self.nodes = nodes
        self.node_user = node_user
        self.interval_ms = max(250, min(5000, interval_ms))
        self.mode = mode.lower().strip()
        self.logs = logs

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._procs: List[subprocess.Popen] = []
        self._threads: List[threading.Thread] = []
        self._generating = False
        self._state: Dict[str, Dict[str, Any]] = {}

        for n in self.nodes:
            self._state[n["id"]] = {
                "id": n["id"],
                "label": n["label"],
                "role": n["role"],
                "online": False,
                "gpu_pct": 0,
                "gpu_mhz": 0,
                "cpu_pct": 0.0,
                "emc_pct": 0,
                "ram_used_mb": 0,
                "ram_total_mb": 0,
                "ram_pct": 0.0,
                "temp_c": None,
                "power_w": None,
                "heat": 0,
                "updated_at": 0.0,
            }

    def set_generating(self, active: bool) -> None:
        self._generating = active

    def start(self) -> None:
        use_mock = self.mode == "mock"
        if self.mode == "auto":
            has_tegrastats = os.path.exists("/usr/bin/tegrastats") or any(
                n["host"] != "local" for n in self.nodes
            )
            use_mock = not has_tegrastats

        if use_mock:
            self.logs.add("cluster", "Telemetry started in mock preview mode", "info")
            t = threading.Thread(target=self._mock_loop, daemon=True, name="telemetry-mock")
            t.start()
            self._threads.append(t)
            return

        self.logs.add(
            "cluster",
            f"Starting tegrastats collectors for {len(self.nodes)} nodes ({self.interval_ms}ms)",
            "info",
        )
        for node in self.nodes:
            t = threading.Thread(
                target=self._node_loop,
                args=(node,),
                daemon=True,
                name=f"tegrastats-{node['id']}",
            )
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            procs = list(self._procs)
            self._procs.clear()
        for p in procs:
            try:
                p.terminate()
            except Exception:
                pass

    def snapshot(self) -> Dict[str, Any]:
        now = time.time()
        with self._lock:
            items = []
            total_power = 0.0
            power_count = 0
            online_count = 0
            for n in self.nodes:
                st = dict(self._state[n["id"]])
                # Mark stale if no sample for > 6 seconds
                if st["online"] and (now - st["updated_at"]) > 6.0:
                    st["online"] = False
                    st["heat"] = 0
                    st["gpu_pct"] = 0
                if st["online"]:
                    online_count += 1
                    if st["power_w"] is not None:
                        total_power += st["power_w"]
                        power_count += 1
                items.append(st)
        return {
            "ts": now,
            "nodes": items,
            "online_count": online_count,
            "total_nodes": len(items),
            "total_power_w": round(total_power, 1) if power_count > 0 else None,
        }

    def _update_node(self, node_id: str, metrics: Dict[str, Any]) -> None:
        with self._lock:
            prev_online = self._state[node_id]["online"]
            self._state[node_id].update(metrics)
        if not prev_online and metrics.get("online"):
            self.logs.add("cluster", f"{node_id} telemetry connected", "info")

    def _mark_offline(self, node_id: str) -> None:
        with self._lock:
            was_online = self._state[node_id]["online"]
            self._state[node_id]["online"] = False
            self._state[node_id]["gpu_pct"] = 0
            self._state[node_id]["heat"] = 0
        if was_online:
            self.logs.add("cluster", f"{node_id} telemetry disconnected", "warn")

    def _build_command(self, node: Dict[str, str]) -> List[str]:
        host = node["host"]
        tegra_cmd = f"sudo -n tegrastats --interval {self.interval_ms}"
        if host in ("local", "localhost", "127.0.0.1"):
            return ["sudo", "-n", "tegrastats", "--interval", str(self.interval_ms)]
        target = host if "@" in host or not self.node_user else f"{self.node_user}@{host}"
        return [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "GSSAPIAuthentication=no",
            "-o",
            "AddressFamily=inet",
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ConnectTimeout=5",
            "-o",
            "ServerAliveInterval=10",
            "-o",
            "ServerAliveCountMax=2",
            target,
            tegra_cmd,
        ]

    def _node_loop(self, node: Dict[str, str]) -> None:
        node_id = node["id"]
        backoff = 1.5
        while not self._stop.is_set():
            cmd = self._build_command(node)
            proc: Optional[subprocess.Popen] = None
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    bufsize=1,
                )
                with self._lock:
                    self._procs.append(proc)
                got_line = False
                assert proc.stdout is not None
                for raw_line in proc.stdout:
                    if self._stop.is_set():
                        break
                    parsed = parse_tegrastats_line(raw_line)
                    if parsed:
                        got_line = True
                        backoff = 1.5
                        self._update_node(node_id, parsed)
                proc.wait(timeout=3)
                if not got_line and node["host"] in ("local", "localhost", "127.0.0.1"):
                    # Fallback to local sysfs polling if tegrastats unavailable
                    self._local_sysfs_fallback(node_id)
                    return
            except FileNotFoundError:
                if node["host"] in ("local", "localhost", "127.0.0.1"):
                    self._local_sysfs_fallback(node_id)
                    return
            except Exception:
                pass
            finally:
                if proc is not None:
                    with self._lock:
                        if proc in self._procs:
                            self._procs.remove(proc)
                    try:
                        proc.terminate()
                    except Exception:
                        pass
            self._mark_offline(node_id)
            self._stop.wait(backoff)
            backoff = min(15.0, backoff * 1.6)

    def _local_sysfs_fallback(self, node_id: str) -> None:
        """Fallback local collector reading /proc and /sys when tegrastats is absent."""
        prev_total = 0
        prev_idle = 0
        interval_s = self.interval_ms / 1000.0
        while not self._stop.is_set():
            try:
                gpu_pct = 0
                for p in ("/sys/devices/gpu.0/load", "/sys/devices/57000000.gpu/load"):
                    if os.path.exists(p):
                        with open(p, "r", encoding="utf-8") as f:
                            gpu_pct = min(100, int(int(f.read().strip()) / 10))
                        break

                ram_total = 0
                ram_avail = 0
                with open("/proc/meminfo", "r", encoding="utf-8") as f:
                    for ln in f:
                        if ln.startswith("MemTotal:"):
                            ram_total = int(ln.split()[1]) // 1024
                        elif ln.startswith("MemAvailable:"):
                            ram_avail = int(ln.split()[1]) // 1024
                ram_used = max(0, ram_total - ram_avail)
                ram_pct = round((ram_used / ram_total) * 100.0, 1) if ram_total else 0.0

                cpu_pct = 0.0
                with open("/proc/stat", "r", encoding="utf-8") as f:
                    parts = [int(x) for x in f.readline().split()[1:8]]
                idle = parts[3] + parts[4]
                total = sum(parts)
                if prev_total > 0 and total > prev_total:
                    cpu_pct = round(100.0 * (1.0 - (idle - prev_idle) / (total - prev_total)), 1)
                prev_total, prev_idle = total, idle

                temp_c = None
                for z in range(6):
                    tp = f"/sys/class/thermal/thermal_zone{z}/temp"
                    if os.path.exists(tp):
                        with open(tp, "r", encoding="utf-8") as f:
                            v = int(f.read().strip())
                        temp_c = round(v / 1000.0 if v > 1000 else float(v), 1)
                        break

                heat = min(100, int(round(max(gpu_pct, 0.6 * cpu_pct))))
                self._update_node(
                    node_id,
                    {
                        "online": True,
                        "gpu_pct": gpu_pct,
                        "gpu_mhz": 0,
                        "cpu_pct": cpu_pct,
                        "emc_pct": 0,
                        "ram_used_mb": ram_used,
                        "ram_total_mb": ram_total,
                        "ram_pct": ram_pct,
                        "temp_c": temp_c,
                        "power_w": None,
                        "heat": heat,
                        "updated_at": time.time(),
                    },
                )
            except Exception:
                self._mark_offline(node_id)
            self._stop.wait(interval_s)

    def _mock_loop(self) -> None:
        """Simulated realistic 6-node pipeline telemetry for offline UI previews."""
        step = 0
        interval_s = self.interval_ms / 1000.0
        while not self._stop.is_set():
            step += 1
            for idx, n in enumerate(self.nodes):
                if self._generating:
                    wave = 0.5 + 0.5 * math.sin(step * 0.9 - idx * 0.7)
                    base_gpu = 55 + 42 * wave + (8 if n["role"] == "SRV" else 0)
                    gpu = min(99, max(20, int(base_gpu + random.uniform(-6, 6))))
                    emc = min(95, max(25, int(gpu * 0.85)))
                    cpu = round(min(98.0, 28.0 + gpu * 0.45), 1)
                    power = round(5.2 + (gpu / 100.0) * 3.8, 2)
                    temp = round(35.0 + (gpu / 100.0) * 11.0, 1)
                else:
                    gpu = random.randint(0, 4)
                    emc = random.randint(0, 6)
                    cpu = round(random.uniform(3.0, 14.0), 1)
                    power = round(random.uniform(3.9, 4.6), 2)
                    temp = round(random.uniform(29.0, 35.5), 1)

                ram_total = 6855
                ram_used = 5600 if n["role"] == "SRV" else (5100 if n["role"] == "HOST" else 5900)
                heat = min(100, int(round(max(gpu, 0.72 * gpu + 0.28 * emc, 0.50 * cpu))))
                self._update_node(
                    n["id"],
                    {
                        "online": True,
                        "gpu_pct": gpu,
                        "gpu_mhz": 1109,
                        "cpu_pct": cpu,
                        "emc_pct": emc,
                        "ram_used_mb": ram_used,
                        "ram_total_mb": ram_total,
                        "ram_pct": round(ram_used / ram_total * 100.0, 1),
                        "temp_c": temp,
                        "power_w": power,
                        "heat": heat,
                        "updated_at": time.time(),
                    },
                )
            self._stop.wait(interval_s)
