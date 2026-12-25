package com.airlink.helper;

import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.ContentResolver;
import android.content.ContentUris;
import android.content.Context;
import android.content.ContextWrapper;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.drawable.BitmapDrawable;
import android.graphics.drawable.Drawable;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.util.Size;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.IOException;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * AirLink Persistent On-Device `app_process` Helper Daemon (Zero Permanent APK).
 *
 * Deployed once to `/data/local/tmp/airlink-helper-<sha256>.dex` with `chmod 444`
 * (required on Android 14+ / API 34+ to avoid Writable DEX SecurityException).
 *
 * Wire protocol over `localabstract:airlink_daemon` (big-endian):
 *   Request:  [1B cmd_id][4B payload_len][payload]
 *   Response: [1B status][4B payload_len][payload]
 */
public final class AirLinkHelper {
    private static final String SOCKET_NAME = "airlink_daemon";

    private static final int CMD_PING = 0x01;
    private static final int CMD_LIST_APPS = 0x02;
    private static final int CMD_EXTRACT_ICONS = 0x03;
    private static final int CMD_LIST_PHOTOS = 0x04;
    private static final int CMD_LOAD_THUMB = 0x05;
    private static final int CMD_CLIP_GET = 0x06;
    private static final int CMD_CLIP_SET = 0x07;
    private static final int CMD_CLIP_SUBSCRIBE = 0x08;

    private static final int STATUS_OK = 0x00;
    private static final int STATUS_ERR = 0x01;

    private static Context sShellContext;
    private static Handler sMainHandler;
    private static ClipboardManager sClipboardManager;
    private static final AtomicBoolean sSuppressClipEcho = new AtomicBoolean(false);
    private static final CopyOnWriteArrayList<DataOutputStream> sClipSubscribers = new CopyOnWriteArrayList<>();

    public static void main(String[] args) {
        int exitCode = 0;
        try {
            Looper.prepareMainLooper();
            sMainHandler = new Handler(Looper.getMainLooper());
            sShellContext = createShellContext();
            initClipboardListener();

            Thread serverThread = new Thread(AirLinkHelper::runServerLoop, "airlink-daemon-accept");
            serverThread.setDaemon(true);
            serverThread.start();

            Looper.loop();
        } catch (Throwable t) {
            t.printStackTrace(System.err);
            exitCode = 1;
        } finally {
            // Explicit exit so lingering Binder threads never keep app_process hung
            System.exit(exitCode);
        }
    }

    /**
     * Build a uid-2000 `com.android.shell` FakeContext compatible with Android 11-16 & HyperOS.
     */
    private static Context createShellContext() throws Exception {
        Class<?> activityThreadClass = Class.forName("android.app.ActivityThread");
        Method systemMain = activityThreadClass.getDeclaredMethod("systemMain");
        systemMain.setAccessible(true);
        Object activityThread = systemMain.invoke(null);

        // Android 14+ / HyperOS: ensure ConfigurationController is initialized before getSystemContext
        try {
            Method fillConfig = activityThreadClass.getDeclaredMethod("fillConfigurationController");
            fillConfig.setAccessible(true);
            fillConfig.invoke(activityThread);
        } catch (NoSuchMethodException ignored) {
        }

        Method getSystemContext = activityThreadClass.getDeclaredMethod("getSystemContext");
        getSystemContext.setAccessible(true);
        Context base = (Context) getSystemContext.invoke(activityThread);

        return new ContextWrapper(base) {
            @Override
            public String getPackageName() {
                return "com.android.shell";
            }

            @Override
            public String getOpPackageName() {
                return "com.android.shell";
            }

            @Override
            public Context getApplicationContext() {
                return this;
            }

            @SuppressWarnings("unused")
            public int getDeviceId() {
                return 0;
            }
        };
    }

    private static void initClipboardListener() {
        try {
            ClipboardManager cm = (ClipboardManager) sShellContext.getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm == null) return;
            patchClipboardContext(cm, sShellContext);
            sClipboardManager = cm;
            cm.addPrimaryClipChangedListener(() -> {
                if (sSuppressClipEcho.compareAndSet(true, false)) {
                    return;
                }
                String text = readClipboardText();
                if (text == null || text.isEmpty()) return;
                byte[] payload = text.getBytes(StandardCharsets.UTF_8);
                for (DataOutputStream out : sClipSubscribers) {
                    try {
                        synchronized (out) {
                            writeFrame(out, STATUS_OK, payload);
                        }
                    } catch (IOException e) {
                        sClipSubscribers.remove(out);
                    }
                }
            });
        } catch (Throwable ignored) {
        }
    }

    private static void patchClipboardContext(ClipboardManager cm, Context ctx) {
        try {
            Field mContext = ClipboardManager.class.getDeclaredField("mContext");
            mContext.setAccessible(true);
            mContext.set(cm, ctx);
        } catch (Throwable ignored) {
        }
    }

    private static String readClipboardText() {
        if (sClipboardManager == null) return "";
        try {
            ClipData clip = sClipboardManager.getPrimaryClip();
            if (clip != null && clip.getItemCount() > 0) {
                CharSequence cs = clip.getItemAt(0).coerceToText(sShellContext);
                return cs != null ? cs.toString() : "";
            }
        } catch (Throwable ignored) {
        }
        return "";
    }

    private static boolean writeClipboardText(String text) {
        if (sClipboardManager == null) return false;
        final AtomicBoolean done = new AtomicBoolean(false);
        final AtomicBoolean ok = new AtomicBoolean(false);
        sMainHandler.post(() -> {
            try {
                sSuppressClipEcho.set(true);
                sClipboardManager.setPrimaryClip(ClipData.newPlainText("AirLink", text));
                ok.set(true);
            } catch (Throwable t) {
                sSuppressClipEcho.set(false);
            } finally {
                synchronized (done) {
                    done.set(true);
                    done.notifyAll();
                }
            }
        });
        synchronized (done) {
            if (!done.get()) {
                try {
                    done.wait(2000);
                } catch (InterruptedException ignored) {
                }
            }
        }
        return ok.get();
    }

    private static void runServerLoop() {
        ExecutorService pool = Executors.newCachedThreadPool();
        try (LocalServerSocket server = new LocalServerSocket(SOCKET_NAME)) {
            while (true) {
                LocalSocket client = server.accept();
                pool.execute(() -> handleClient(client));
            }
        } catch (IOException e) {
            e.printStackTrace(System.err);
            System.exit(1);
        }
    }

    private static void handleClient(LocalSocket client) {
        try (LocalSocket sock = client) {
            DataInputStream in = new DataInputStream(sock.getInputStream());
            DataOutputStream out = new DataOutputStream(sock.getOutputStream());

            int cmd = in.readUnsignedByte();
            int len = in.readInt();
            byte[] payload = len > 0 ? new byte[len] : new byte[0];
            if (len > 0) {
                in.readFully(payload);
            }

            switch (cmd) {
                case CMD_PING:
                    writeFrame(out, STATUS_OK, "PONG".getBytes(StandardCharsets.UTF_8));
                    break;
                case CMD_LIST_APPS:
                    writeFrame(out, STATUS_OK, handleListApps());
                    break;
                case CMD_EXTRACT_ICONS:
                    writeFrame(out, STATUS_OK, handleExtractIcons(payload));
                    break;
                case CMD_LIST_PHOTOS:
                    writeFrame(out, STATUS_OK, handleListPhotos(payload));
                    break;
                case CMD_LOAD_THUMB:
                    writeFrame(out, STATUS_OK, handleLoadThumb(payload));
                    break;
                case CMD_CLIP_GET:
                    writeFrame(out, STATUS_OK, readClipboardText().getBytes(StandardCharsets.UTF_8));
                    break;
                case CMD_CLIP_SET: {
                    String text = new String(payload, StandardCharsets.UTF_8);
                    boolean ok = writeClipboardText(text);
                    writeFrame(out, ok ? STATUS_OK : STATUS_ERR, new byte[0]);
                    break;
                }
                case CMD_CLIP_SUBSCRIBE:
                    sClipSubscribers.add(out);
                    try {
                        // Block until desktop disconnects
                        while (in.read() != -1) {
                            // keep-alive drain
                        }
                    } finally {
                        sClipSubscribers.remove(out);
                    }
                    break;
                default:
                    writeFrame(out, STATUS_ERR, "UNKNOWN_CMD".getBytes(StandardCharsets.UTF_8));
                    break;
            }
        } catch (Throwable ignored) {
        }
    }

    private static void writeFrame(DataOutputStream out, int status, byte[] body) throws IOException {
        out.writeByte(status);
        out.writeInt(body.length);
        if (body.length > 0) {
            out.write(body);
        }
        out.flush();
    }

    private static byte[] handleListApps() throws Exception {
        PackageManager pm = sShellContext.getPackageManager();
        List<PackageInfo> packages = pm.getInstalledPackages(0);
        JSONArray arr = new JSONArray();
        for (PackageInfo pi : packages) {
            ApplicationInfo ai = pi.applicationInfo;
            if (ai == null) continue;
            boolean isSystem = (ai.flags & ApplicationInfo.FLAG_SYSTEM) != 0;
            if (isSystem) continue;

            CharSequence labelCs = ai.loadLabel(pm);
            String label = labelCs != null ? labelCs.toString() : pi.packageName;
            long vc = Build.VERSION.SDK_INT >= 28 ? pi.getLongVersionCode() : pi.versionCode;

            JSONObject obj = new JSONObject();
            obj.put("pkg", pi.packageName);
            obj.put("name", label);
            obj.put("version_code", vc);
            obj.put("is_system", false);
            arr.put(obj);
        }
        return arr.toString().getBytes(StandardCharsets.UTF_8);
    }

    private static byte[] handleExtractIcons(byte[] reqBytes) throws Exception {
        JSONObject req = new JSONObject(new String(reqBytes, StandardCharsets.UTF_8));
        JSONArray pkgs = req.getJSONArray("packages");
        int sizePx = Math.max(48, Math.min(256, req.optInt("size", 96)));

        PackageManager pm = sShellContext.getPackageManager();
        List<String> validPkgs = new ArrayList<>();
        List<byte[]> validImgs = new ArrayList<>();

        for (int i = 0; i < pkgs.length(); i++) {
            String pkg = pkgs.getString(i);
            try {
                Drawable drawable = pm.getApplicationIcon(pkg);
                byte[] webp = encodeDrawableWebp(drawable, sizePx, 82);
                if (webp != null && webp.length > 0) {
                    validPkgs.add(pkg);
                    validImgs.add(webp);
                }
            } catch (Throwable ignored) {
            }
        }

        ByteArrayOutputStream baos = new ByteArrayOutputStream();
        DataOutputStream dos = new DataOutputStream(baos);
        dos.writeInt(validPkgs.size());
        for (int i = 0; i < validPkgs.size(); i++) {
            byte[] pkgBytes = validPkgs.get(i).getBytes(StandardCharsets.UTF_8);
            byte[] imgBytes = validImgs.get(i);
            dos.writeShort(pkgBytes.length);
            dos.write(pkgBytes);
            dos.writeInt(imgBytes.length);
            dos.write(imgBytes);
        }
        dos.flush();
        return baos.toByteArray();
    }

    @SuppressWarnings("deprecation")
    private static byte[] encodeDrawableWebp(Drawable drawable, int sizePx, int quality) {
        Bitmap bmp = Bitmap.createBitmap(sizePx, sizePx, Bitmap.Config.ARGB_8888);
        Canvas canvas = new Canvas(bmp);
        if (drawable instanceof BitmapDrawable && ((BitmapDrawable) drawable).getBitmap() != null) {
            drawable.setBounds(0, 0, sizePx, sizePx);
            drawable.draw(canvas);
        } else {
            // Handles AdaptiveIconDrawable cleanly via system Canvas rasterization
            drawable.setBounds(0, 0, sizePx, sizePx);
            drawable.draw(canvas);
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        Bitmap.CompressFormat fmt = Build.VERSION.SDK_INT >= 30
                ? Bitmap.CompressFormat.WEBP_LOSSY
                : Bitmap.CompressFormat.WEBP;
        bmp.compress(fmt, quality, out);
        bmp.recycle();
        return out.toByteArray();
    }

    private static byte[] handleListPhotos(byte[] reqBytes) throws Exception {
        JSONObject req = new JSONObject(new String(reqBytes, StandardCharsets.UTF_8));
        int limit = Math.max(1, Math.min(500, req.optInt("limit", 100)));

        ContentResolver resolver = sShellContext.getContentResolver();
        String[] projection = new String[] {
                MediaStore.Images.Media._ID,
                MediaStore.Images.Media.DISPLAY_NAME,
                MediaStore.Images.Media.DATA,
                MediaStore.Images.Media.DATE_MODIFIED,
                MediaStore.Images.Media.SIZE
        };
        String selection = Build.VERSION.SDK_INT >= 29
                ? MediaStore.Images.Media.IS_PENDING + "=0"
                : null;
        String sortOrder = MediaStore.Images.Media.DATE_MODIFIED + " DESC";

        JSONArray arr = new JSONArray();
        try (Cursor c = resolver.query(
                MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                projection,
                selection,
                null,
                sortOrder
        )) {
            if (c != null) {
                int count = 0;
                while (c.moveToNext() && count < limit) {
                    JSONObject item = new JSONObject();
                    item.put("id", c.getLong(0));
                    item.put("name", c.getString(1));
                    item.put("path", c.getString(2));
                    item.put("mtime", c.getLong(3));
                    item.put("size", c.getLong(4));
                    arr.put(item);
                    count++;
                }
            }
        }
        return arr.toString().getBytes(StandardCharsets.UTF_8);
    }

    @SuppressWarnings("deprecation")
    private static byte[] handleLoadThumb(byte[] reqBytes) throws Exception {
        DataInputStream dis = new DataInputStream(new java.io.ByteArrayInputStream(reqBytes));
        long mediaId = dis.readLong();
        int sizePx = Math.max(64, Math.min(512, dis.readInt()));

        Uri uri = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, mediaId);
        Bitmap bmp = null;
        if (Build.VERSION.SDK_INT >= 29) {
            bmp = sShellContext.getContentResolver().loadThumbnail(uri, new Size(sizePx, sizePx), null);
        }
        if (bmp == null) {
            return new byte[0];
        }
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        Bitmap.CompressFormat fmt = Build.VERSION.SDK_INT >= 30
                ? Bitmap.CompressFormat.WEBP_LOSSY
                : Bitmap.CompressFormat.WEBP;
        bmp.compress(fmt, 78, out);
        bmp.recycle();
        return out.toByteArray();
    }
}
