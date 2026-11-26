package com.openneon.music;

import android.app.Activity;
import android.app.Application;
import android.content.ContentProvider;
import android.content.ContentValues;
import android.content.Context;
import android.content.pm.ProviderInfo;
import android.database.Cursor;
import android.media.AudioAttributes;
import android.media.MediaPlayer;
import android.net.Uri;
import android.os.Bundle;
import android.util.Log;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * Plays the menu music, which the game would take from audio banks nobody has.
 *
 * The server says when the player has reached the menu; the track is fetched from
 * it once and looped while the game is on screen. Android creates providers
 * before anything else in an app, so this one stands in the manifest for
 * Facebook's start-up provider and starts that one itself.
 */
public final class MenuMusic extends ContentProvider
        implements Application.ActivityLifecycleCallbacks, Runnable {
    private static final String TAG = "FM19";
    private static final String SERVER = "@SERVER@";
    private static final String REPLACED = "com.facebook.internal.FacebookInitProvider";

    private volatile int visible;       // activities between start and stop
    private MediaPlayer player;         // used by the polling thread only
    private int game;

    @Override
    public void attachInfo(Context context, ProviderInfo info) {
        super.attachInfo(context, info);
        try {
            ContentProvider facebook = (ContentProvider) Class.forName(REPLACED).newInstance();
            facebook.attachInfo(context, info);
        } catch (Exception e) {
            Log.w(TAG, "music: Facebook start-up failed: " + e);
        }
    }

    @Override
    public boolean onCreate() {
        Context context = getContext().getApplicationContext();
        if (!(context instanceof Application)) return true;
        try {
            String version = context.getPackageManager()
                    .getPackageInfo(context.getPackageName(), 0).versionName;
            game = Integer.parseInt(version.substring(0, version.indexOf('.')));
        } catch (Exception e) {
            Log.w(TAG, "music: no version: " + e);
        }
        ((Application) context).registerActivityLifecycleCallbacks(this);
        Thread thread = new Thread(this, "menu-music");
        thread.setDaemon(true);
        thread.start();
        return true;
    }

    @Override
    public void run() {
        boolean fresh = true, wanted = false;
        while (true) {
            try {
                if (fresh || visible > 0) {
                    String state = fetch("/music/state?game=" + game + (fresh ? "&start=1" : ""));
                    fresh = false;
                    wanted = state.startsWith("1");
                }
            } catch (IOException e) {
                // The server is away: carry on with what it last said.
            }
            try {
                play(wanted && visible > 0);
            } catch (Exception e) {
                Log.w(TAG, "music: " + e);
                release();
            }
            try {
                Thread.sleep(500);
            } catch (InterruptedException e) {
                return;
            }
        }
    }

    private void play(boolean on) throws IOException {
        if (!on) {
            if (player != null && player.isPlaying()) player.pause();
            return;
        }
        if (player == null) {
            File track = new File(getContext().getCacheDir(), "menu.mp3");
            download("/music/menu.mp3", track);
            player = new MediaPlayer();
            player.setAudioAttributes(new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_GAME)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build());
            player.setDataSource(track.getPath());
            player.setLooping(true);
            player.prepare();
            Log.i(TAG, "music: menu track ready");
        }
        if (!player.isPlaying()) player.start();
    }

    private void release() {
        if (player != null) player.release();
        player = null;
    }

    private static HttpURLConnection open(String path) throws IOException {
        HttpURLConnection connection = (HttpURLConnection) new URL(SERVER + path).openConnection();
        connection.setConnectTimeout(3000);
        connection.setReadTimeout(10000);
        if (connection.getResponseCode() != 200) {
            throw new IOException(path + ": HTTP " + connection.getResponseCode());
        }
        return connection;
    }

    private static String fetch(String path) throws IOException {
        InputStream in = open(path).getInputStream();
        try {
            byte[] buffer = new byte[16];
            int length = in.read(buffer);
            return length > 0 ? new String(buffer, 0, length, "US-ASCII") : "";
        } finally {
            in.close();
        }
    }

    private static void download(String path, File target) throws IOException {
        InputStream in = open(path).getInputStream();
        try {
            OutputStream out = new FileOutputStream(target);
            try {
                byte[] buffer = new byte[65536];
                for (int length; (length = in.read(buffer)) > 0; ) out.write(buffer, 0, length);
            } finally {
                out.close();
            }
        } finally {
            in.close();
        }
    }

    @Override public void onActivityStarted(Activity activity) { visible++; }
    @Override public void onActivityStopped(Activity activity) { visible--; }
    @Override public void onActivityCreated(Activity activity, Bundle state) { }
    @Override public void onActivityResumed(Activity activity) { }
    @Override public void onActivityPaused(Activity activity) { }
    @Override public void onActivitySaveInstanceState(Activity activity, Bundle state) { }
    @Override public void onActivityDestroyed(Activity activity) { }

    // Not a data provider.
    @Override public Cursor query(Uri u, String[] p, String s, String[] a, String o) { return null; }
    @Override public String getType(Uri uri) { return null; }
    @Override public Uri insert(Uri uri, ContentValues values) { return null; }
    @Override public int delete(Uri uri, String s, String[] a) { return 0; }
    @Override public int update(Uri uri, ContentValues v, String s, String[] a) { return 0; }
}
