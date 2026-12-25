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
import android.graphics.drawable.Drawable;
import android.net.Credentials;
import android.net.LocalServerSocket;
import android.net.LocalSocket;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.MediaStore;
import android.util.Size;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.DataInputStream;
import java.io.DataOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

/**
 * AirLink Persistent On-Device `app_process` Helper Daemon (Performance-Hardened).
 *
 * Hardening applied:
 *  - Persistent multi-frame connection loop in `handleClient` (zero handshake-per-RPC overhead)
 *  - `CMD_LOAD_THUMBS_BATCH` (0x09) for 1-RPC gallery page thumbnail loading
 *  - `try / finally { bmp.recycle(); }` eliminating native Bitmap leaks
 *  - Bounded ThreadPoolExecutor (4..8 workers) + dedicated async clipboard broadcaster
 *  - Wire frame length upper-bound validation (16 MiB)
 *  - Android 11+ `MediaStore` RELATIVE_PATH fallback + API 26+ SQL LIMIT Bundle
 */
public final class AirLinkHelper {
    private static final String SOCKET_NAME = "airlink_daemon";
    private static final int MAX_FRAME_BYTES = 16 * 1024 * 1024;

    private static final int CMD_PING = 0x01;
    private static final int CMD_LIST_APPS = 0x02;
    private static final int CMD_EXTRACT_ICONS = 0x03;
    private static final int CMD_LIST_PHOTOS = 0x04;
    private static final int CMD_LOAD_THUMB = 0x05;
    private static final int CMD_CLIP_GET = 0x06;
    private static final int CMD_CLIP_SET = 0x07;
    private static final int CMD_CLIP_SUBSCRIBE = 0x08;
    private static final int CMD_LOAD_THUMBS_BATCH = 0x09;
    private static final int CMD_SHUTDOWN = 0x0F;

    private static final String PROTOCOL_VERSION = "v2";
    private static final long IDLE_TIMEOUT_MS = 15L * 60L * 1000L;

    private static final int STATUS_OK = 0x00;
    private static final int STATUS_ERR = 0x01;

    private static final class ClipSubscriber {
        final LocalSocket socket;
        final DataOutputStream out;

        ClipSubscriber(LocalSocket socket, DataOutputStream out) {
            this.socket = socket;
            this.out = out;
        }
    }

    private static Context sShellContext;
    private static Handler sMainHandler;
    private static ClipboardManager sClipboardManager;
    private static volatile String sDexTag = "dev";
    private static volatile int sLastWrittenClipHash = 0;
    private static final AtomicLong sSuppressClipUntilMs = new AtomicLong(0L);
    private static final AtomicLong sLastActivityMs = new AtomicLong(System.currentTimeMillis());
    private static final AtomicInteger sActiveClients = new AtomicInteger(0);
    private static final CopyOnWriteArrayList<ClipSubscriber> sClipSubscribers = new CopyOnWriteArrayList<>();
    private static final ExecutorService sClipBroadcastPool = Executors.newSingleThreadExecutor();

    public static void main(String[] args) {
        int exitCode = 0;
        if (args != null) {
            for (String a : args) {
                if (a != null && a.startsWith("--tag=")) {
                    sDexTag = a.substring("--tag=".length());
                }
            }
        }
        try {
            Looper.prepareMainLooper();
            sMainHandler = new Handler(Looper.getMainLooper());
            sShellContext = createShellContext();
            initClipboardListener();

            Thread serverThread = new Thread(AirLinkHelper::runServerLoop, "airlink-daemon-accept");
            serverThread.setDaemon(true);
            serverThread.start();

            Thread watchdog = new Thread(AirLinkHelper::runIdleWatchdog, "airlink-idle-watchdog");
            watchdog.setDaemon(true);
            watchdog.start();

            Looper.loop();
        } catch (Throwable t) {
            t.printStackTrace(System.err);
            exitCode = 1;
        } finally {
            System.exit(exitCode);
        }
    }

    private static Context createShellContext() throws Exception {
        Class<?> activityThreadClass = Class.forName("android.app.ActivityThread");
        Method systemMain = activityThreadClass.getDeclaredMethod("systemMain");
        systemMain.setAccessible(true);
        Object activityThread = systemMain.invoke(null);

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
                final String text = readClipboardText();
                if (text == null || text.isEmpty()) return;
                long now = System.currentTimeMillis();
                if (now <= sSuppressClipUntilMs.get() && text.hashCode() == sLastWrittenClipHash) {
                    return;
                }
                if (sClipSubscribers.isEmpty()) return;
                final byte[] payload = text.getBytes(StandardCharsets.UTF_8);
                // Dispatch off the main Looper thread so slow subscribers never stall writeClipboardText
                sClipBroadcastPool.execute(() -> {
                    for (ClipSubscriber sub : sClipSubscribers) {
                        try {
                            synchronized (sub.out) {
                                writeFrame(sub.out, STATUS_OK, payload);
                            }
                        } catch (IOException e) {
                            sClipSubscribers.remove(sub);
                            try {
                                sub.socket.close();
                            } catch (IOException ignored) {
                            }
                        }
                    }
                });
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
                sLastWrittenClipHash = text.hashCode();
                sSuppressClipUntilMs.set(System.currentTimeMillis() + 800L);
                sClipboardManager.setPrimaryClip(ClipData.newPlainText("AirLink", text));
                ok.set(true);
            } catch (Throwable t) {
                sSuppressClipUntilMs.set(0L);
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

    private static void runIdleWatchdog() {
        while (true) {
            try {
                Thread.sleep(60_000L);
            } catch (InterruptedException ignored) {
                return;
            }
            if (sActiveClients.get() <= 0 && sClipSubscribers.isEmpty()) {
                long idleMs = System.currentTimeMillis() - sLastActivityMs.get();
                if (idleMs >= IDLE_TIMEOUT_MS) {
                    System.exit(0);
                }
            }
        }
    }

    private static boolean isAuthorizedPeer(LocalSocket client) {
        try {
            Credentials creds = client.getPeerCredentials();
            if (creds == null) return false;
            int uid = creds.getUid();
            // 仅允许 adb shell (UID 2000) 或 root (UID 0) 连入，阻断第三方 App 越权访问抽象套接字
            return uid == 0 || uid == 2000;
        } catch (Throwable t) {
            return false;
        }
    }

    private static void runServerLoop() {
        ExecutorService rpcPool = new ThreadPoolExecutor(
                4,
                8,
                30L,
                TimeUnit.SECONDS,
                new LinkedBlockingQueue<>(64),
                new ThreadPoolExecutor.AbortPolicy()
        );
        try (LocalServerSocket server = new LocalServerSocket(SOCKET_NAME)) {
            while (true) {
                LocalSocket client = server.accept();
                if (!isAuthorizedPeer(client)) {
                    try {
                        client.close();
                    } catch (IOException ignored) {
                    }
                    continue;
                }
                sLastActivityMs.set(System.currentTimeMillis());
                try {
                    rpcPool.execute(() -> handleClient(client));
                } catch (Throwable rejected) {
                    try {
                        client.close();
                    } catch (IOException ignored) {
                    }
                }
            }
        } catch (IOException e) {
            e.printStackTrace(System.err);
            rpcPool.shutdownNow();
            System.exit(1);
        }
    }

    private static void handleClient(LocalSocket client) {
        sActiveClients.incrementAndGet();
        boolean handoffToSubscriber = false;
        try {
            DataInputStream in = new DataInputStream(client.getInputStream());
            DataOutputStream out = new DataOutputStream(client.getOutputStream());

            while (true) {
                final int cmd;
                final int len;
                try {
                    cmd = in.readUnsignedByte();
                    len = in.readInt();
                } catch (EOFException eof) {
                    break;
                }
                sLastActivityMs.set(System.currentTimeMillis());

                if (len < 0 || len > MAX_FRAME_BYTES) {
                    writeFrame(out, STATUS_ERR, "FRAME_TOO_LARGE".getBytes(StandardCharsets.UTF_8));
                    break;
                }
                byte[] payload = len > 0 ? new byte[len] : new byte[0];
                if (len > 0) {
                    in.readFully(payload);
                }

                if (cmd == CMD_CLIP_SUBSCRIBE) {
                    // 转移至独立守护线程，彻底释放 rpcPool 工作线程
                    handoffToSubscriber = true;
                    Thread subThread = new Thread(() -> runClipboardSubscriber(client, in, out), "airlink-clip-sub");
                    subThread.setDaemon(true);
                    subThread.start();
                    return;
                }

                if (cmd == CMD_SHUTDOWN) {
                    writeFrame(out, STATUS_OK, "BYE".getBytes(StandardCharsets.UTF_8));
                    System.exit(0);
                    return;
                }

                try {
                    switch (cmd) {
                        case CMD_PING:
                            writeFrame(out, STATUS_OK, (PROTOCOL_VERSION + ":" + sDexTag).getBytes(StandardCharsets.UTF_8));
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
                        case CMD_LOAD_THUMBS_BATCH:
                            writeFrame(out, STATUS_OK, handleLoadThumbsBatch(payload));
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
                        default:
                            writeFrame(out, STATUS_ERR, "UNKNOWN_CMD".getBytes(StandardCharsets.UTF_8));
                            break;
                    }
                } catch (Throwable cmdErr) {
                    String errMsg = cmdErr.getMessage() != null ? cmdErr.getMessage() : cmdErr.getClass().getSimpleName();
                    writeFrame(out, STATUS_ERR, errMsg.getBytes(StandardCharsets.UTF_8));
                }
            }
        } catch (Throwable ignored) {
        } finally {
            sActiveClients.decrementAndGet();
            if (!handoffToSubscriber) {
                try {
                    client.close();
                } catch (IOException ignored) {
                }
            }
        }
    }

    private static void runClipboardSubscriber(LocalSocket sock, DataInputStream in, DataOutputStream out) {
        ClipSubscriber sub = new ClipSubscriber(sock, out);
        sClipSubscribers.add(sub);
        try {
            while (in.read() != -1) {
                sLastActivityMs.set(System.currentTimeMillis());
            }
        } catch (IOException ignored) {
        } finally {
            sClipSubscribers.remove(sub);
            try {
                sock.close();
            } catch (IOException ignored) {
            }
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
                if (drawable == null) continue;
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
        try {
            Canvas canvas = new Canvas(bmp);
            drawable.setBounds(0, 0, sizePx, sizePx);
            drawable.draw(canvas);
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            Bitmap.CompressFormat fmt = Build.VERSION.SDK_INT >= 30
                    ? Bitmap.CompressFormat.WEBP_LOSSY
                    : Bitmap.CompressFormat.WEBP;
            if (!bmp.compress(fmt, quality, out)) {
                return new byte[0];
            }
            return out.toByteArray();
        } finally {
            bmp.recycle();
        }
    }

    @SuppressWarnings("deprecation")
    private static byte[] handleListPhotos(byte[] reqBytes) throws Exception {
        JSONObject req = new JSONObject(new String(reqBytes, StandardCharsets.UTF_8));
        int limit = Math.max(1, Math.min(500, req.optInt("limit", 100)));

        ContentResolver resolver = sShellContext.getContentResolver();
        List<String> proj = new ArrayList<>();
        proj.add(MediaStore.Images.Media._ID);
        proj.add(MediaStore.Images.Media.DISPLAY_NAME);
        proj.add(MediaStore.Images.Media.DATA);
        proj.add(MediaStore.Images.Media.DATE_MODIFIED);
        proj.add(MediaStore.Images.Media.SIZE);
        boolean hasRelPath = Build.VERSION.SDK_INT >= 29;
        if (hasRelPath) {
            proj.add(MediaStore.Images.Media.RELATIVE_PATH);
        }

        Cursor c;
        if (Build.VERSION.SDK_INT >= 26) {
            Bundle queryArgs = new Bundle();
            queryArgs.putInt(ContentResolver.QUERY_ARG_LIMIT, limit);
            queryArgs.putStringArray(
                    ContentResolver.QUERY_ARG_SORT_COLUMNS,
                    new String[] { MediaStore.Images.Media.DATE_MODIFIED }
            );
            queryArgs.putInt(ContentResolver.QUERY_ARG_SORT_DIRECTION, ContentResolver.QUERY_SORT_DIRECTION_DESCENDING);
            if (Build.VERSION.SDK_INT >= 29) {
                queryArgs.putString(ContentResolver.QUERY_ARG_SQL_SELECTION, MediaStore.Images.Media.IS_PENDING + "=0");
            }
            c = resolver.query(
                    MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                    proj.toArray(new String[0]),
                    queryArgs,
                    null
            );
        } else {
            c = resolver.query(
                    MediaStore.Images.Media.EXTERNAL_CONTENT_URI,
                    proj.toArray(new String[0]),
                    null,
                    null,
                    MediaStore.Images.Media.DATE_MODIFIED + " DESC"
            );
        }

        JSONArray arr = new JSONArray();
        try (Cursor cursor = c) {
            if (cursor != null) {
                int count = 0;
                while (cursor.moveToNext() && count < limit) {
                    String name = cursor.getString(1);
                    if (name == null || name.isEmpty()) continue;
                    String path = cursor.getString(2);
                    if ((path == null || path.isEmpty()) && hasRelPath) {
                        String rel = cursor.getString(5);
                        if (rel != null && !rel.isEmpty()) {
                            String normRel = rel.replaceFirst("^/+", "");
                            if (!normRel.isEmpty() && !normRel.endsWith("/")) {
                                normRel = normRel + "/";
                            }
                            path = "/storage/emulated/0/" + normRel + name;
                        }
                    }
                    JSONObject item = new JSONObject();
                    item.put("id", cursor.getLong(0));
                    item.put("name", name);
                    item.put("path", path != null ? path : "");
                    item.put("mtime", cursor.getLong(3));
                    item.put("size", cursor.getLong(4));
                    arr.put(item);
                    count++;
                }
            }
        }
        return arr.toString().getBytes(StandardCharsets.UTF_8);
    }

    @SuppressWarnings("deprecation")
    private static byte[] renderThumbBytes(long mediaId, int sizePx) {
        Bitmap bmp = null;
        try {
            ContentResolver cr = sShellContext.getContentResolver();
            if (Build.VERSION.SDK_INT >= 29) {
                Uri uri = ContentUris.withAppendedId(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, mediaId);
                bmp = cr.loadThumbnail(uri, new Size(sizePx, sizePx), null);
            } else {
                bmp = MediaStore.Images.Thumbnails.getThumbnail(
                        cr, mediaId, MediaStore.Images.Thumbnails.MINI_KIND, null
                );
            }
            if (bmp == null) {
                return new byte[0];
            }
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            Bitmap.CompressFormat fmt = Build.VERSION.SDK_INT >= 30
                    ? Bitmap.CompressFormat.WEBP_LOSSY
                    : Bitmap.CompressFormat.WEBP;
            if (!bmp.compress(fmt, 78, out)) {
                return new byte[0];
            }
            return out.toByteArray();
        } catch (Throwable ignored) {
            return new byte[0];
        } finally {
            if (bmp != null) {
                bmp.recycle();
            }
        }
    }

    private static byte[] handleLoadThumb(byte[] reqBytes) throws Exception {
        DataInputStream dis = new DataInputStream(new ByteArrayInputStream(reqBytes));
        long mediaId = dis.readLong();
        int sizePx = Math.max(64, Math.min(512, dis.readInt()));
        return renderThumbBytes(mediaId, sizePx);
    }

    private static byte[] handleLoadThumbsBatch(byte[] reqBytes) throws Exception {
        DataInputStream dis = new DataInputStream(new ByteArrayInputStream(reqBytes));
        int sizePx = Math.max(64, Math.min(512, dis.readInt()));
        int count = Math.max(0, Math.min(64, dis.readInt()));

        ByteArrayOutputStream baos = new ByteArrayOutputStream();
        DataOutputStream dos = new DataOutputStream(baos);
        dos.writeInt(count);
        for (int i = 0; i < count; i++) {
            long mediaId = dis.readLong();
            byte[] webp = renderThumbBytes(mediaId, sizePx);
            dos.writeLong(mediaId);
            dos.writeInt(webp.length);
            if (webp.length > 0) {
                dos.write(webp);
            }
        }
        dos.flush();
        return baos.toByteArray();
    }
}
