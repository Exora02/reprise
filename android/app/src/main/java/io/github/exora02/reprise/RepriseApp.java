package io.github.exora02.reprise;

import android.app.Application;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

/** Starts Reprise (Python) once per process, off the main thread: it takes a second or two. */
public class RepriseApp extends Application {
    static final int PORT = 8765;  // fixed: it is in the login redirect URIs you register (127.0.0.1:8765/callback)
    static final String HOME = "http://127.0.0.1:" + PORT;

    @Override
    public void onCreate() {
        super.onCreate();
        new Thread(() -> {
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(this));
            }
            Python.getInstance().getModule("reprise_android")
                    .callAttr("start", getFilesDir().getAbsolutePath(), PORT);
        }, "reprise-start").start();
    }
}
