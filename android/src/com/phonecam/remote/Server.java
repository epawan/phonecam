package com.phonecam.remote;

import java.net.Socket;
import java.util.HashMap;
import javax.net.ssl.SSLServerSocket;
import javax.net.ssl.SSLSocket;

/** TLS accept loop on 47481. One Conn thread per socket; at most 4 sockets that have not finished the handshake. */
public final class Server implements Runnable {
    private static final HashMap<String, long[]> FAILS = new HashMap<>();   // ip -> {count, windowStartMs}
    private final CamService svc;
    private volatile boolean stop;
    private SSLServerSocket ss;
    private int pending;

    public Server(CamService svc) { this.svc = svc; }

    public void stop() {
        stop = true;
        try { if (ss != null) ss.close(); } catch (Exception ignored) { }
    }

    public synchronized void handshakeDone() { pending--; }

    private synchronized boolean tryPending() {
        if (pending >= 4) return false;
        pending++;
        return true;
    }

    public static synchronized void noteAuthFailure(String ip) {
        long now = System.currentTimeMillis();
        long[] f = FAILS.get(ip);
        if (f == null || now - f[1] > 60000) { f = new long[]{0, now}; FAILS.put(ip, f); }
        f[0]++;
    }

    public static synchronized boolean blocked(String ip) {
        long[] f = FAILS.get(ip);
        return f != null && System.currentTimeMillis() - f[1] <= 60000 && f[0] >= 5;
    }

    @Override public void run() {
        try {
            ss = Tls.serverSocket(Proto.APP_PORT);
        } catch (Exception e) {
            android.util.Log.e("PhoneCam", "TLS server failed: " + e);
            svc.serverFailed(String.valueOf(e));
            return;
        }
        while (!stop) {
            try {
                Socket s = ss.accept();
                String ip = s.getInetAddress().getHostAddress();
                if (blocked(ip) || !tryPending()) { s.close(); continue; }
                s.setTcpNoDelay(true);
                try { s.setSendBufferSize(256 * 1024); } catch (Exception ignored) { }
                new Thread(new Conn(svc, this, (SSLSocket) s, ip), "conn").start();
            } catch (Exception e) {
                if (stop) return;
            }
        }
    }
}
