package com.phonecam.remote;

import android.net.DhcpInfo;
import android.net.wifi.WifiManager;

import org.json.JSONObject;

import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.InetAddress;
import java.net.SocketTimeoutException;

/** UDP 47480: broadcasts a beacon every 2 s and answers `PCAM?1\n` probes by unicast. */
public final class Beacon implements Runnable {
    private final CamService svc;
    private volatile boolean stop;
    private DatagramSocket sock;

    public Beacon(CamService svc) { this.svc = svc; }

    public void stop() {
        stop = true;
        if (sock != null) sock.close();
    }

    private byte[] packet() {
        try {
            JSONObject o = new JSONObject();
            o.put("id", Store.deviceId()).put("name", Store.name()).put("port", Proto.APP_PORT)
                    .put("fp8", Tls.fingerprintHex().substring(0, 16)).put("pair", svc.pairOpen())
                    .put("busy", svc.busy()).put("app", CamService.APP_VERSION);
            byte[] j = o.toString().getBytes("UTF-8");
            byte[] p = new byte[Proto.BEACON_MAGIC.length + j.length];
            System.arraycopy(Proto.BEACON_MAGIC, 0, p, 0, Proto.BEACON_MAGIC.length);
            System.arraycopy(j, 0, p, Proto.BEACON_MAGIC.length, j.length);
            return p;
        } catch (Exception e) {
            return null;
        }
    }

    private InetAddress subnetBroadcast() {
        try {
            WifiManager wm = (WifiManager) svc.getApplicationContext().getSystemService(android.content.Context.WIFI_SERVICE);
            DhcpInfo d = wm.getDhcpInfo();
            if (d == null || d.ipAddress == 0) return null;
            int b = (d.ipAddress & d.netmask) | ~d.netmask;
            return InetAddress.getByAddress(new byte[]{(byte) b, (byte) (b >> 8), (byte) (b >> 16), (byte) (b >> 24)});
        } catch (Exception e) {
            return null;
        }
    }

    private void send(byte[] p, InetAddress to) {
        try { sock.send(new DatagramPacket(p, p.length, to, Proto.DISCOVERY_PORT)); } catch (Exception ignored) { }
    }

    @Override public void run() {
        try {
            sock = new DatagramSocket(null);
            sock.setReuseAddress(true);
            sock.setBroadcast(true);
            sock.bind(new java.net.InetSocketAddress(Proto.DISCOVERY_PORT));
            sock.setSoTimeout(300);
        } catch (Exception e) {
            return;
        }
        long next = 0;
        byte[] buf = new byte[256];
        while (!stop) {
            long now = System.currentTimeMillis();
            if (now >= next) {
                next = now + 2000;
                byte[] p = packet();
                if (p != null) {
                    try { send(p, InetAddress.getByName("255.255.255.255")); } catch (Exception ignored) { }
                    InetAddress sb = subnetBroadcast();
                    if (sb != null) send(p, sb);
                }
            }
            try {
                DatagramPacket in = new DatagramPacket(buf, buf.length);
                sock.receive(in);
                if (in.getLength() == Proto.PROBE.length) {
                    boolean same = true;
                    for (int i = 0; i < Proto.PROBE.length; i++) if (buf[i] != Proto.PROBE[i]) same = false;
                    byte[] p = packet();
                    if (same && p != null) {
                        try { sock.send(new DatagramPacket(p, p.length, in.getAddress(), in.getPort())); } catch (Exception ignored) { }
                    }
                }
            } catch (SocketTimeoutException ignored) {
            } catch (Exception e) {
                if (stop) return;
            }
        }
    }
}
