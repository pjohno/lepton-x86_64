#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Run as container root (podman exec): records what the Android runtime exposes.
s() { echo; echo "=== $*"; }
s build; for p in ro.build.type ro.build.tags ro.build.fingerprint ro.debuggable ro.secure ro.adb.secure ro.force.debuggable service.adb.root ro.boot.verifiedbootstate ro.boot.flash.locked ro.boot.vbmeta.device_state ro.boot.selinux ro.build.selinux persist.sys.usb.config sys.usb.config ro.adb.nonblocking_ffs service.adb.tcp.port persist.adb.tcp.port ro.kernel.qemu ro.product.model ro.product.brand ro.hardware ro.zygote dalvik.vm.isa.arm64.variant ro.dalvik.vm.native.bridge ro.lepton.local_display; do echo "$p=$(getprop $p)"; done
s identity; id; cat /proc/self/status | grep -E '^(Cap|NoNewPrivs|Seccomp)'
s selinux; getenforce 2>&1; ls -Z /system/bin/init 2>&1 | head -1; cat /sys/fs/selinux/enforce 2>&1; ls /sys/fs/selinux 2>&1 | head -3
s su; for f in /system/xbin/su /system/bin/su /sbin/su /system/xbin/daemonsu /debug_ramdisk/su; do ls -la $f 2>/dev/null; done; ls -la /system/xbin 2>&1 | head -20
s setuid; find /system /vendor /system_ext /product -xdev -perm -4000 -o -xdev -perm -2000 2>/dev/null | head -20
s caps-files; for f in /system/bin/* ; do :; done; getcap -r /system/bin 2>/dev/null | head
s adbd; ps -A -o USER,PID,PPID,NAME 2>/dev/null | grep -E 'adbd|su$|magisk|debuggerd|traced|perfetto|gdb|lldb' ; ls -la /data/misc/adb 2>&1; cat /data/misc/adb/adb_keys 2>/dev/null | wc -l; settings get global adb_enabled 2>&1; settings get global development_settings_enabled 2>&1
s listeners; netstat -ltnup 2>/dev/null || cat /proc/net/tcp /proc/net/tcp6
s mounts; cat /proc/mounts
s dev; ls -la /dev | head -80; ls -la /dev/dri /dev/input /dev/snd /dev/binderfs 2>&1 | head -40
s processes-root; ps -A -o USER,PID,NAME | awk '$1=="root"' | head -80
s writable-system; for d in /system /vendor /system_ext /product /odm; do touch $d/.lepton-audit-w 2>&1 && echo "$d WRITABLE" && rm -f $d/.lepton-audit-w; done
s data-perms; ls -ld /data /data/data /data/app /data/local/tmp /sdcard /storage/emulated/0 2>&1
s packages-debuggable; dumpsys package 2>/dev/null | grep -B1 -E 'flags=.*DEBUGGABLE' | grep -E 'Package \[' | head
s kernel; uname -a; cat /proc/sys/kernel/yama/ptrace_scope 2>&1; cat /proc/sys/kernel/perf_event_paranoid 2>&1; cat /proc/sys/kernel/kptr_restrict 2>&1; cat /proc/sys/kernel/dmesg_restrict 2>&1
