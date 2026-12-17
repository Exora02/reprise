package io.github.exora02.reprise;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.Process;

/** Keeps Reprise running while you use other apps: a transfer, a sync or a login in the browser goes on. */
public class ServerService extends Service {
    static final String QUIT = "quit";

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && QUIT.equals(intent.getAction())) {
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf();
            Process.killProcess(Process.myPid());  // Reprise stops with the app, as Ctrl+C does on a computer
            return START_NOT_STICKY;
        }
        NotificationManager nm = getSystemService(NotificationManager.class);
        nm.createNotificationChannel(new NotificationChannel("running", "Reprise running", NotificationManager.IMPORTANCE_LOW));
        PendingIntent open = PendingIntent.getActivity(this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_IMMUTABLE);
        PendingIntent quit = PendingIntent.getService(this, 1, new Intent(this, ServerService.class).setAction(QUIT),
                PendingIntent.FLAG_IMMUTABLE);
        Notification n = new Notification.Builder(this, "running")
                .setSmallIcon(R.drawable.ic_stat)
                .setContentTitle("Reprise is running")
                .setContentText("Transfers and syncs go on while you use other apps.")
                .setContentIntent(open)
                .addAction(new Notification.Action.Builder(null, "Quit", quit).build())
                .setOngoing(true)
                .build();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(1, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC);
        } else {
            startForeground(1, n);
        }
        return START_NOT_STICKY;
    }

    @Override
    public void onTimeout(int startId, int fgsType) {  // Android 15+ limits background data sync to 6 hours a day
        stopSelf();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
