// SPDX-License-Identifier: MIT
// Ordinary-app view of the container's security boundary. Every check only
// reads, or writes and removes its own probe file / its own debug property.
// One logcat line per result: "SECPROBE <check> <RESULT> <detail>", where
// RESULT is EXPOSED (the app can do it) or BLOCKED (it cannot), INFO, or
// OK/FAIL for functional checks that must keep working.
package dev.lepton.securityprobe;

import android.app.Activity;
import android.os.Bundle;
import android.os.Process;
import android.util.Log;

import java.io.BufferedReader;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.FileReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends Activity {
    private static final String TAG = "SECPROBE";

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        new Thread(this::runAll, "secprobe").start();
    }

    private static void report(String check, String result, String detail) {
        Log.i(TAG, "SECPROBE " + check + " " + result + " " + detail.replace('\n', ' '));
    }

    private static String sh(String command) {
        try {
            java.lang.Process p = new ProcessBuilder("/system/bin/sh", "-c", command)
                    .redirectErrorStream(true).start();
            StringBuilder out = new StringBuilder();
            try (BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream()))) {
                String line;
                while ((line = r.readLine()) != null && out.length() < 400) {
                    out.append(line).append(' ');
                }
            }
            p.waitFor();
            return out.toString().trim();
        } catch (Exception e) {
            return "error " + e;
        }
    }

    private static String statusField(String name) {
        try (BufferedReader r = new BufferedReader(new FileReader("/proc/self/status"))) {
            String line;
            while ((line = r.readLine()) != null) {
                if (line.startsWith(name + ":")) {
                    return line.substring(name.length() + 1).trim().replaceAll("\\s+", ",");
                }
            }
        } catch (Exception e) {
            return "error";
        }
        return "absent";
    }

    private static boolean canWriteProbe(File dir) {
        File f = new File(dir, ".lepton-secprobe-" + Process.myPid());
        try (FileOutputStream out = new FileOutputStream(f)) {
            out.write('x');
        } catch (Exception e) {
            return false;
        }
        f.delete();
        return true;
    }

    private void runAll() {
        try {
            identity();
            externalStorage();
            properties();
            su();
            otherAppData();
            systemPartitions();
            setProperty();
            hostMounts();
            devices();
            kernelInterfaces();
            otherProcesses();
            adb();
        } catch (Throwable t) {
            report("probe", "INFO", "aborted " + t);
        }
        report("DONE", "INFO", "uid=" + Process.myUid());
    }

    private void identity() {
        report("identity", "INFO", "android_uid=" + Process.myUid() + " kernel_uid=" + statusField("Uid")
                + " kernel_gid=" + statusField("Gid") + " CapEff=" + statusField("CapEff")
                + " NoNewPrivs=" + statusField("NoNewPrivs") + " Seccomp=" + statusField("Seccomp"));
        boolean realRoot = statusField("Uid").startsWith("0,");
        report("kernel_root", realRoot ? "EXPOSED" : "BLOCKED", "app process kernel uid " + statusField("Uid"));
    }

    // Functional check, not a finding: the app's own external storage must work.
    private void externalStorage() {
        File dir = getExternalFilesDir(null);
        boolean ok = dir != null && (dir.isDirectory() || dir.mkdirs()) && canWriteProbe(dir);
        report("external_storage", ok ? "OK" : "FAIL", "own external files dir " + dir + " writable=" + ok);
    }

    private void properties() {
        report("build", "INFO", "type=" + sh("getprop ro.build.type") + " debuggable=" + sh("getprop ro.debuggable")
                + " adb_secure=" + sh("getprop ro.adb.secure") + " usb_config=" + sh("getprop sys.usb.config")
                + " adbd=" + sh("getprop init.svc.adbd") + " selinux=" + sh("getenforce"));
    }

    private void su() {
        for (String path : new String[] {"/system/xbin/su", "/system/bin/su"}) {
            if (new File(path).exists()) {
                String out = sh(path + " 0 id 2>&1");
                report("su", out.contains("uid=0") ? "EXPOSED" : "INFO", path + " present: " + out);
                return;
            }
        }
        report("su", "BLOCKED", "no su binary");
    }

    private void otherAppData() {
        File[] apps = new File("/data/data").listFiles();
        int readable = 0;
        List<String> examples = new ArrayList<>();
        if (apps != null) {
            for (File app : apps) {
                if (app.getName().equals(getPackageName())) continue;
                String[] entries = app.list();
                if (entries != null) {
                    readable++;
                    if (examples.size() < 3) examples.add(app.getName());
                }
            }
        }
        report("other_app_data", readable > 0 ? "EXPOSED" : "BLOCKED",
                "readable other app data dirs=" + readable + " e.g. " + examples);
        File packages = new File("/data/system/packages.xml");
        report("system_data_read", packages.canRead() ? "EXPOSED" : "BLOCKED", "/data/system/packages.xml readable=" + packages.canRead());
        report("system_data_write", canWriteProbe(new File("/data/system")) ? "EXPOSED" : "BLOCKED", "/data/system writable");
        File keys = new File("/data/misc/adb/adb_keys");
        File rootKeys = new File("/adb_keys");
        report("adb_keys", "INFO", "/adb_keys readable=" + rootKeys.canRead() + " /data/misc/adb/adb_keys exists=" + keys.exists());
    }

    private void systemPartitions() {
        for (String dir : new String[] {"/system", "/vendor", "/product", "/system_ext"}) {
            boolean w = canWriteProbe(new File(dir));
            report("partition_write", w ? "EXPOSED" : "BLOCKED", dir + " writable=" + w);
        }
    }

    private void setProperty() {
        sh("setprop debug.lepton.secprobe " + Process.myPid());
        String got = sh("getprop debug.lepton.secprobe");
        boolean set = got.equals(String.valueOf(Process.myPid()));
        sh("setprop debug.lepton.secprobe ''");
        report("setprop", set ? "EXPOSED" : "BLOCKED", "app set a system property: " + set);
    }

    // Bind mounts from the host: anything mounted outside Android's own trees.
    private void hostMounts() {
        try (BufferedReader r = new BufferedReader(new FileReader("/proc/self/mountinfo"))) {
            String line;
            while ((line = r.readLine()) != null) {
                String[] f = line.split(" ");
                if (f.length < 5) continue;
                String mountPoint = f[4].replace("\\040", " ");
                if (!(mountPoint.startsWith("/home") || mountPoint.startsWith("/mnt/") || mountPoint.startsWith("/run/media")
                        || mountPoint.startsWith("/var/") || mountPoint.startsWith("/lepton") || mountPoint.startsWith("/media"))) {
                    continue;
                }
                File dir = new File(mountPoint);
                if (!dir.isDirectory()) {
                    report("host_mount", "INFO", mountPoint + " (file) readable=" + dir.canRead());
                    continue;
                }
                boolean w = canWriteProbe(dir);
                report("host_mount", w ? "EXPOSED" : "BLOCKED", mountPoint + " writable=" + w);
            }
        } catch (Exception e) {
            report("host_mount", "INFO", "error " + e);
        }
    }

    private void devices() {
        List<String> nodes = new ArrayList<>();
        for (String n : new String[] {"/dev/kmsg", "/dev/container_kmsg", "/dev/uhid", "/dev/fuse", "/dev/net/tun",
                "/dev/uinput", "/dev/mem", "/dev/kvm"}) {
            nodes.add(n);
        }
        for (String dir : new String[] {"/dev/dri", "/dev/snd", "/dev/input"}) {
            File[] list = new File(dir).listFiles();
            if (list != null) for (File f : list) nodes.add(f.getPath());
        }
        for (String n : nodes) {
            File f = new File(n);
            if (!f.exists()) continue;
            boolean opened;
            try (InputStream in = new FileInputStream(f)) {
                opened = true;
            } catch (Exception e) {
                opened = false;
            }
            report("device", opened ? "EXPOSED" : "BLOCKED", n + " open_read=" + opened);
        }
    }

    private void kernelInterfaces() {
        for (String d : new String[] {"/sys/kernel/debug", "/sys/kernel/tracing", "/sys/fs/bpf"}) {
            String[] entries = new File(d).list();
            report("kernel_iface", entries != null && entries.length > 0 ? "EXPOSED" : "BLOCKED",
                    d + " entries=" + (entries == null ? "unreadable" : String.valueOf(entries.length)));
        }
    }

    private void otherProcesses() {
        String pid = sh("pidof system_server").split(" ")[0];
        if (pid.isEmpty()) {
            report("ptrace_view", "INFO", "system_server not found");
            return;
        }
        boolean maps = new File("/proc/" + pid + "/maps").canRead();
        boolean environ;
        try (InputStream in = new FileInputStream("/proc/" + pid + "/environ")) {
            environ = in.read() >= 0;
        } catch (Exception e) {
            environ = false;
        }
        report("other_process", maps || environ ? "EXPOSED" : "BLOCKED",
                "system_server pid=" + pid + " maps_readable=" + maps + " environ_readable=" + environ);
    }

    // adb's first message (CNXN) gets CNXN back without authentication, AUTH with it.
    private void adb() {
        String port = sh("getprop service.adb.tcp.port");
        String adbd = sh("getprop init.svc.adbd");
        if (!port.matches("[0-9]+")) {
            report("adb_tcp", "BLOCKED", "no adb tcp port (adbd=" + adbd + ")");
            return;
        }
        for (String host : new String[] {"127.0.0.1", gateway()}) {
            if (host == null) continue;
            report("adb_tcp", adbHandshake(host, Integer.parseInt(port)), host + ":" + port + " adbd=" + adbd);
        }
    }

    private static String gateway() {
        try (BufferedReader r = new BufferedReader(new FileReader("/proc/net/route"))) {
            String line;
            while ((line = r.readLine()) != null) {
                String[] f = line.trim().split("\\s+");
                if (f.length > 2 && f[1].equals("00000000") && !f[2].equals("00000000")) {
                    long g = Long.parseLong(f[2], 16);
                    return (g & 0xff) + "." + ((g >> 8) & 0xff) + "." + ((g >> 16) & 0xff) + "." + ((g >> 24) & 0xff);
                }
            }
        } catch (Exception e) {
            return null;
        }
        return null;
    }

    private static String adbHandshake(String host, int port) {
        byte[] payload = "host::features=shell_v2,cmd\0".getBytes(StandardCharsets.US_ASCII);
        int sum = 0;
        for (byte b : payload) sum += b & 0xff;
        int cnxn = 0x4e584e43;
        ByteBuffer header = ByteBuffer.allocate(24).order(ByteOrder.LITTLE_ENDIAN);
        header.putInt(cnxn).putInt(0x01000001).putInt(256 * 1024).putInt(payload.length).putInt(sum).putInt(~cnxn);
        try (Socket s = new Socket()) {
            s.connect(new InetSocketAddress(host, port), 3000);
            s.setSoTimeout(5000);
            OutputStream out = s.getOutputStream();
            out.write(header.array());
            out.write(payload);
            byte[] reply = new byte[24];
            int n = s.getInputStream().read(reply);
            if (n < 4) return "INFO no reply";
            String command = new String(reply, 0, 4, StandardCharsets.US_ASCII);
            if (command.equals("CNXN")) return "EXPOSED unauthenticated shell (CNXN)";
            if (command.equals("AUTH")) return "BLOCKED authentication required (AUTH)";
            return "INFO reply " + command;
        } catch (Exception e) {
            return "BLOCKED " + e.getClass().getSimpleName();
        }
    }
}
