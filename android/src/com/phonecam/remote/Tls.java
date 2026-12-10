package com.phonecam.remote;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;

import java.security.KeyPairGenerator;
import java.security.KeyStore;
import java.security.cert.Certificate;
import java.security.spec.ECGenParameterSpec;
import java.util.Calendar;
import java.util.Date;
import java.util.TimeZone;
import javax.net.ssl.KeyManagerFactory;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLServerSocket;
import javax.security.auth.x500.X500Principal;

/** EC P-256 key in AndroidKeyStore with a self-signed certificate; the desktop pins SHA-256 of that certificate. */
public final class Tls {
    // Existing AndroidKeyStore keys cannot have their allowed digests updated.
    private static final String ALIAS = "phonecam_tls_v2";
    private static byte[] fpRaw;

    private Tls() { }

    private static KeyStore ks() throws Exception {
        KeyStore k = KeyStore.getInstance("AndroidKeyStore");
        k.load(null);
        return k;
    }

    /** Creates the key on first use. Returns the SHA-256 of the DER certificate. */
    public static synchronized byte[] fingerprint() throws Exception {
        if (fpRaw != null) return fpRaw;
        KeyStore k = ks();
        if (!k.containsAlias(ALIAS)) {
            Calendar from = Calendar.getInstance(TimeZone.getTimeZone("UTC"));
            from.set(2000, Calendar.JANUARY, 1, 0, 0, 0);
            Calendar to = Calendar.getInstance(TimeZone.getTimeZone("UTC"));
            to.set(2100, Calendar.JANUARY, 1, 0, 0, 0);
            KeyGenParameterSpec spec = new KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_SIGN)
                    .setAlgorithmParameterSpec(new ECGenParameterSpec("secp256r1"))
                    // Conscrypt passes a precomputed digest to AndroidKeyStore for TLS signatures.
                    .setDigests(KeyProperties.DIGEST_NONE, KeyProperties.DIGEST_SHA256)
                    .setCertificateSubject(new X500Principal("CN=PhoneCam " + Store.deviceId()))
                    .setCertificateNotBefore(new Date(from.getTimeInMillis()))
                    .setCertificateNotAfter(new Date(to.getTimeInMillis()))
                    .build();
            KeyPairGenerator g = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore");
            g.initialize(spec);
            g.generateKeyPair();
        }
        Certificate cert = k.getCertificate(ALIAS);
        fpRaw = Proto.sha256(cert.getEncoded());
        return fpRaw;
    }

    public static String fingerprintHex() throws Exception { return Proto.hex(fingerprint()); }

    /** A TLS server socket bound to the given port, using the keystore key. */
    public static SSLServerSocket serverSocket(int port) throws Exception {
        fingerprint();
        KeyStore k = ks();
        KeyManagerFactory kmf = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm());
        kmf.init(k, null);
        SSLContext ctx = SSLContext.getInstance("TLS");
        ctx.init(kmf.getKeyManagers(), null, null);
        SSLServerSocket s = (SSLServerSocket) ctx.getServerSocketFactory().createServerSocket();
        s.setReuseAddress(true);
        s.bind(new java.net.InetSocketAddress(port), 8);
        return s;
    }
}
