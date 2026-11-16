"""Windows 蓝牙只读快照。借鉴 HaloBattery 的 PnP 思路，自写实现。

不扫描、不配对、不打开 GATT；WinRT 只读取系统已有设备的连接状态。
无额外依赖，无磁盘缓存；子进程隐藏、限时，离页可取消。
"""
import base64
import json
import os
import subprocess
import threading
import time

from PySide6.QtCore import QObject, Signal


REFRESH_SECONDS = 30
TIMEOUT_SECONDS = 18
MAX_DEVICES = 32
BATTERY_KEY = "{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2"

# 固定脚本，不拼接设备名或用户输入。ConnectionStatus 不等于 PnP Status OK。
WINDOWS_SNAPSHOT_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
} | Select-Object -First 1
$leType = [Windows.Devices.Bluetooth.BluetoothLEDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
$classicType = [Windows.Devices.Bluetooth.BluetoothDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
$nodes = @(Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match '^BTH(ENUM|LE|LEDEVICE)\\' })
$roots = @($nodes | Where-Object { $_.InstanceId -match '^BTH(ENUM|LE)\\DEV_([0-9A-F]{12})' })
$groups = @{}
foreach ($root in $roots) {
    $null = $root.InstanceId -match 'DEV_([0-9A-F]{12})'
    $address = $Matches[1].ToUpperInvariant()
    if (-not $groups.ContainsKey($address)) { $groups[$address] = @() }
    $groups[$address] += $root
}
$rows = @(); $unknown = 0; $partial = $false
$clock = [Diagnostics.Stopwatch]::StartNew()
$batteries = @()
if ($nodes.Count -gt 0) {
    $batteries = @(Get-PnpDeviceProperty -InstanceId $nodes.InstanceId -KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2' -ErrorAction SilentlyContinue | Where-Object {
        $_.Type -in @('Byte', 'UInt16', 'UInt32', 'Int16', 'Int32') -and
        $null -ne $_.Data -and $_.Data -ge 0 -and $_.Data -le 100
    })
}
$addresses = @($groups.Keys | Sort-Object)
if ($addresses.Count -gt 32) { $partial = $true }
foreach ($address in ($addresses | Select-Object -First 32)) {
    if ($clock.Elapsed.TotalSeconds -ge 12) { $partial = $true; break }
    $connected = $false; $known = $false; $name = ''
    foreach ($root in $groups[$address]) {
        $device = $null; $operation = $null
        try {
            $isLE = $root.InstanceId.StartsWith('BTHLE\')
            $type = if ($isLE) { $leType } else { $classicType }
            $value = [Convert]::ToUInt64($address, 16)
            $operation = if ($isLE) { $leType::FromBluetoothAddressAsync($value) }
                         else { $classicType::FromBluetoothAddressAsync($value) }
            $task = $asTask.MakeGenericMethod($type).Invoke($null, @($operation))
            if (-not $task.Wait(1200)) { $operation.Cancel(); $partial = $true; continue }
            $device = $task.Result
            if ($null -ne $device) {
                $known = $true
                if ($device.ConnectionStatus.ToString() -eq 'Connected') {
                    $connected = $true; $name = $device.Name; break
                }
            }
        } catch { $partial = $true }
        finally { if ($null -ne $device) { $device.Dispose() } }
    }
    if (-not $known) { $unknown++; continue }
    if (-not $connected) { continue }
    if ([string]::IsNullOrWhiteSpace($name)) { $name = $groups[$address][0].FriendlyName }
    $battery = $null
    # 同一物理设备的根/服务节点归并；不把接收器当蓝牙，不取 Status OK 充连接。
    $property = $batteries | Where-Object { $_.InstanceId.Contains($address) } | Select-Object -First 1
    if ($null -ne $property) { $battery = [int]$property.Data }
    else {
        # BLE 服务节点有时没有 MAC；只凭系统 ContainerId 归属，不猜设备名称。
        $containers = @(Get-PnpDeviceProperty -InstanceId $groups[$address].InstanceId -KeyName 'DEVPKEY_Device_ContainerId' -ErrorAction SilentlyContinue | ForEach-Object { [string]$_.Data })
        foreach ($candidate in $batteries) {
            if ($clock.Elapsed.TotalSeconds -ge 12) { $partial = $true; break }
            $container = Get-PnpDeviceProperty -InstanceId $candidate.InstanceId -KeyName 'DEVPKEY_Device_ContainerId' -ErrorAction SilentlyContinue
            if ($null -ne $container -and [string]$container.Data -ne '00000000-0000-0000-0000-000000000000' -and $containers -contains [string]$container.Data) {
                $battery = [int]$candidate.Data; break
            }
        }
    }
    $rows += [pscustomobject]@{ id = $address; name = $name; connected = $true; battery = $battery }
}
[pscustomobject]@{ devices = @($rows); unknown_count = $unknown; partial = $partial } | ConvertTo-Json -Depth 4 -Compress
"""


def parse_snapshot(data, fetched_at=None):
    """仅显示明确已连接的设备，电量缺失或异常不能冒充 0/100%。"""
    if not isinstance(data, dict) or not isinstance(data.get("devices"), list):
        raise ValueError("蓝牙快照格式无效")
    devices = {}
    for row in data["devices"][:MAX_DEVICES * 4]:
        if not isinstance(row, dict) or row.get("connected") is not True:
            continue
        identity = str(row.get("id") or "").strip().upper()[:120]
        if not identity:
            continue
        battery = row.get("battery")
        if type(battery) is not int or not 0 <= battery <= 100:
            battery = None
        clean = {"id": identity, "name": str(row.get("name") or "蓝牙设备").strip()[:120] or "蓝牙设备",
                 "battery": battery}
        if identity not in devices or devices[identity]["battery"] is None:
            devices[identity] = clean
    unknown = data.get("unknown_count", 0)
    return {"devices": sorted(devices.values(), key=lambda row: row["name"].casefold())[:MAX_DEVICES],
            "unknown_count": unknown if type(unknown) is int and 0 <= unknown <= MAX_DEVICES else 0,
            "partial": data.get("partial") is True,
            "fetched_at": time.time() if fetched_at is None else fetched_at}


class BluetoothService(QObject):
    changed = Signal()
    _finished = Signal(int, object, str)

    def __init__(self, parent=None, test_mode=False):
        super().__init__(parent)
        self.test_mode = test_mode
        self.snapshot = None
        self.message = "尚未读取"
        self.pending = False
        self._closed = False
        self._generation = 0
        self._last_start = -float("inf")
        self._process = None
        self._lock = threading.Lock()
        self._finished.connect(self._on_finished)

    def state(self):
        """供全局状态层读取；返回副本，服务内部对象不交给界面修改。"""
        return {"snapshot": self.snapshot, "message": self.message,
                "pending": self.pending}

    def request(self, force=False):
        if self._closed or self.test_mode or self.pending:
            return False
        if not force and time.monotonic() - self._last_start < REFRESH_SECONDS:
            return False
        if os.name != "nt":
            self.message = "蓝牙状态仅支持 Windows"
            self.changed.emit()
            return False
        self._last_start = time.monotonic()
        self._generation += 1
        generation = self._generation
        self.pending = True
        self.message = "正在读取…"
        self.changed.emit()

        def work():
            process = None
            snapshot, message = None, "读取失败，请重试"
            try:
                encoded = base64.b64encode(WINDOWS_SNAPSHOT_SCRIPT.encode("utf-16-le")).decode("ascii")
                executable = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                          "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
                with self._lock:
                    if self._closed or generation != self._generation:
                        return
                    process = subprocess.Popen(
                        [executable, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        creationflags=subprocess.CREATE_NO_WINDOW)
                    self._process = process
                stdout, _stderr = process.communicate(timeout=TIMEOUT_SECONDS)
                if process.returncode == 0 and len(stdout) <= 256 * 1024:
                    snapshot = parse_snapshot(json.loads(stdout.decode("utf-8-sig")))
                    message = ""
            except subprocess.TimeoutExpired:
                message = "读取超时，请重试"
            except Exception:
                pass  # 不输出设备标识或系统错误详情。
            finally:
                if process is not None:
                    try:
                        if process.poll() is None:
                            process.kill()
                        process.communicate(timeout=2)
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                with self._lock:
                    if self._process is process:
                        self._process = None
                    current = not self._closed and generation == self._generation
                if current:
                    try:
                        self._finished.emit(generation, snapshot, message)
                    except RuntimeError:
                        pass  # Qt 退出后父对象可能已销毁。

        threading.Thread(target=work, name="dfy-bluetooth-snapshot", daemon=True).start()
        return True

    def _on_finished(self, generation, snapshot, message):
        if self._closed or generation != self._generation:
            return
        self.pending = False
        if snapshot is not None:
            self.snapshot = snapshot
        self.message = message
        self.changed.emit()

    def pause(self):
        """取消本服务在途子进程，旧结果不回填；缓存仅在内存保留。"""
        with self._lock:
            self._generation += 1
            if self._process is not None and self._process.poll() is None:
                try:
                    self._process.kill()
                except OSError:
                    pass  # 完成与取消竞争时，进程可能已退出。
        if self.pending:
            self.message = "已暂停读取"
            self._last_start = -float("inf")
        self.pending = False

    def close(self):
        self._closed = True
        self.pause()
