package com.local.workbench;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioAttributes;
import android.media.AudioManager;
import android.media.MediaPlayer;
import android.media.PlaybackParams;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.TextUtils;
import android.util.DisplayMetrics;
import android.view.MotionEvent;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.SeekBar;
import android.widget.TextView;
import android.widget.Toast;
import com.local.workbench.core.CoreApi;
import com.local.workbench.core.LlmService;
import com.local.workbench.kb.KbExtractor;
import com.local.workbench.pipeline.CloudPayload;
import com.local.workbench.stream.MagnetEngine;
import com.local.workbench.stream.MagnetHistory;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import org.json.JSONArray;
import org.json.JSONObject;

/* JADX INFO: loaded from: <WB_ROOT>\_phone_pull\dex_now\classes.dex */
public class MagnetPlayerActivity extends Activity {
    private static final long CONTROLS_HIDE_MS = 3500;
    private static final long DOUBLE_TAP_MS = 280;
    public static final String EXTRA_FILE_INDEX = "fileIndex";
    public static final String EXTRA_HASH = "hash";
    public static final String EXTRA_MAGNET = "magnet";
    public static final String EXTRA_PLAYLIST = "playlist";
    public static final String EXTRA_POS = "pos";
    public static final String EXTRA_STAT_URL = "statUrl";
    public static final String EXTRA_SUBS = "subs";
    public static final String EXTRA_TASK_ID = "taskId";
    public static final String EXTRA_TITLE = "title";
    public static final String EXTRA_URL = "url";
    private static final long LONG_PRESS_MS = 500;
    private static final int MODE_BRIGHT = 2;
    private static final int MODE_NONE = 0;
    private static final int MODE_SEEK = 1;
    private static final int MODE_VOLUME = 3;
    private static final int NET_TIMEOUT_MS = 8000;
    private static final long SAVE_PROGRESS_MS = 5000;
    private static final float[] SPEEDS = {0.75f, 1.0f, 1.25f, 1.5f, 2.0f, 3.0f};
    private static final String[] SPEED_LABELS = {"0.75x", "1.0x", "1.25x", "1.5x", "2.0x", "3.0x"};
    private static final long STAT_POLL_MS = 2500;
    private static final long SUB_MAX_BYTES = 8388608;
    private static final int SUB_OFF = -1;
    private static final long SUB_WAIT_MS = 3500;
    private static final long TICK_MS = 1000;
    private AudioManager am;
    private int attachedSubs;
    private boolean boostWasPlaying;
    private int bufferPercent;
    private boolean buffering;
    private Button closeBtn;
    private LinearLayout controls;
    private TextView curTime;
    private float downX;
    private float downY;
    private long durationMs;
    private TextView errorMsg;
    private LinearLayout errorPanel;
    private int fileIndex;
    private String hash;
    private TextView hintView;
    private SurfaceHolder holder;
    private long lastKnownPos;
    private long lastTapTime;
    private Button listBtn;
    private boolean longPressDone;
    private String magnet;
    private boolean moved;
    private Button playBtn;
    private boolean playBtnShowsPlaying;
    private MediaPlayer player;
    private AlertDialog playlistDialog;
    private boolean prepared;
    private boolean preparing;
    private boolean resumeOnResume;
    private Button retryBtn;
    private FrameLayout root;
    private Button rotateBtn;
    private SeekBar seekBar;
    private long seekPreviewMs;
    private long seekStartMs;
    private Button speedBtn;
    private long startAtMs;
    private String statUrl;
    private TextView statusView;
    private Button subBtn;
    private boolean subsAbandoned;
    private boolean subsDisabled;
    private int subsPending;
    private boolean subsSettled;
    private boolean subtitleFallbackTried;
    private boolean surfaceReady;
    private SurfaceView surfaceView;
    private String taskId;
    private int tickCount;
    private TextView titleView;
    private TextView totalTime;
    private View touchLayer;
    private int touchSlop;
    private String url;
    private boolean userSeekingFlag;
    private int videoH;
    private int videoW;
    private int volStart;
    private String titleText = "磁力播放";
    private boolean autoPlay = true;
    private float speed = 1.0f;
    private int speedIdx = 1;
    private int dragMode = 0;
    private int volMax = 1;
    private float brightStart = 0.5f;
    private float lastBrightness = -1.0f;
    private final List<PlayItem> playlist = new ArrayList();
    private final List<SubItem> subs = new ArrayList();
    private final List<Integer> textTracks = new ArrayList();
    private int subState = -1;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private volatile boolean alive = true;
    private final Runnable hideControlsTask = new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.12
        @Override // java.lang.Runnable
        public void run() {
            if (MagnetPlayerActivity.this.alive && MagnetPlayerActivity.this.controlsVisible()) {
                if (MagnetPlayerActivity.this.isUserSeeking()) {
                    MagnetPlayerActivity.this.ui.postDelayed(this, 1500L);
                } else if (MagnetPlayerActivity.this.errorPanel == null || MagnetPlayerActivity.this.errorPanel.getVisibility() != 0) {
                    MagnetPlayerActivity.this.setChromeVisible(false);
                }
            }
        }
    };
    private final Runnable hideHintTask = new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.13
        @Override // java.lang.Runnable
        public void run() {
            if (MagnetPlayerActivity.this.hintView != null) {
                MagnetPlayerActivity.this.hintView.setVisibility(8);
            }
        }
    };
    private final Runnable subSettleFallback = new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.22
        @Override // java.lang.Runnable
        public void run() {
            if (MagnetPlayerActivity.this.alive && !MagnetPlayerActivity.this.subsSettled) {
                MagnetPlayerActivity.this.subsAbandoned = true;
                MagnetPlayerActivity.this.subsSettled = true;
                MagnetEngine.note("subtitle wait timeout, abort attach");
                MagnetPlayerActivity.this.updateSubButton();
                MagnetPlayerActivity.this.maybeStartPlayback();
            }
        }
    };
    private final Runnable tick = new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.27
        @Override // java.lang.Runnable
        public void run() {
            int currentPosition;
            if (MagnetPlayerActivity.this.alive) {
                try {
                    if (MagnetPlayerActivity.this.player != null && MagnetPlayerActivity.this.prepared) {
                        try {
                            currentPosition = MagnetPlayerActivity.this.player.getCurrentPosition();
                        } catch (Throwable th) {
                            currentPosition = 0;
                        }
                        if (currentPosition > 0) {
                            MagnetPlayerActivity.this.lastKnownPos = currentPosition;
                        }
                        if (MagnetPlayerActivity.this.seekBar != null && MagnetPlayerActivity.this.durationMs > 0 && !MagnetPlayerActivity.this.isUserSeeking()) {
                            MagnetPlayerActivity.this.seekBar.setProgress((int) Math.min(currentPosition, MagnetPlayerActivity.this.durationMs));
                        }
                        if (MagnetPlayerActivity.this.curTime != null) {
                            MagnetPlayerActivity.this.curTime.setText(MagnetPlayerActivity.fmt(currentPosition));
                        }
                        MagnetPlayerActivity.this.updatePlayPause();
                        MagnetPlayerActivity.access$5708(MagnetPlayerActivity.this);
                        if (((long) MagnetPlayerActivity.this.tickCount) * 1000 >= MagnetPlayerActivity.SAVE_PROGRESS_MS) {
                            MagnetPlayerActivity.this.tickCount = 0;
                            MagnetPlayerActivity.this.saveProgressNow();
                        }
                    }
                } catch (Throwable th2) {
                }
                MagnetPlayerActivity.this.ui.postDelayed(this, 1000L);
            }
        }
    };
    private final Runnable statTask = new AnonymousClass28();
    private final Runnable singleTapTask = new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.29
        @Override // java.lang.Runnable
        public void run() {
            if (MagnetPlayerActivity.this.alive) {
                MagnetPlayerActivity.this.showChrome(!MagnetPlayerActivity.this.controlsVisible());
            }
        }
    };
    private final Runnable longPressTask = new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.30
        @Override // java.lang.Runnable
        public void run() {
            if (MagnetPlayerActivity.this.alive && MagnetPlayerActivity.this.prepared) {
                MagnetPlayerActivity.this.startBoost();
            }
        }
    };

    static /* synthetic */ int access$5708(MagnetPlayerActivity magnetPlayerActivity) {
        int i = magnetPlayerActivity.tickCount;
        magnetPlayerActivity.tickCount = i + 1;
        return i;
    }

    private static final class PlayItem {
        int index;
        String path;
        long size;

        private PlayItem() {
            this.path = "";
        }
    }

    private static final class SubItem {
        File file;
        int index;
        String mime;
        String path;
        String url;

        private SubItem() {
            this.path = "";
            this.mime = "";
            this.url = "";
        }
    }

    @Override // android.app.Activity
    protected void onCreate(Bundle bundle) {
        super.onCreate(bundle);
        getWindow().addFlags(CoreApi.MAX_DOC_ID);
        Intent intent = getIntent();
        this.url = intent == null ? null : intent.getStringExtra(EXTRA_URL);
        this.statUrl = intent == null ? null : intent.getStringExtra(EXTRA_STAT_URL);
        String stringExtra = intent == null ? null : intent.getStringExtra(EXTRA_TITLE);
        if (stringExtra != null && stringExtra.length() > 0) {
            this.titleText = stringExtra;
        }
        this.taskId = intent == null ? null : intent.getStringExtra(EXTRA_TASK_ID);
        this.hash = intent == null ? null : intent.getStringExtra(EXTRA_HASH);
        this.magnet = intent == null ? null : intent.getStringExtra(EXTRA_MAGNET);
        this.fileIndex = intent == null ? 0 : intent.getIntExtra(EXTRA_FILE_INDEX, 0);
        this.startAtMs = intent == null ? 0L : intent.getLongExtra(EXTRA_POS, 0L);
        if (this.startAtMs < 0) {
            this.startAtMs = 0L;
        }
        this.lastKnownPos = this.startAtMs;
        parsePlaylist(intent == null ? null : intent.getStringExtra(EXTRA_PLAYLIST));
        parseSubs(intent != null ? intent.getStringExtra(EXTRA_SUBS) : null);
        if (this.url == null || this.url.length() == 0) {
            Toast.makeText(this, "缺少播放地址", 0).show();
            finish();
            return;
        }
        this.am = (AudioManager) getSystemService("audio");
        this.touchSlop = ViewConfiguration.get(this).getScaledTouchSlop();
        buildUi();
        enterImmersive();
        startSubtitleDownloads();
        this.ui.postDelayed(this.statTask, 800L);
        this.ui.postDelayed(this.tick, LONG_PRESS_MS);
        MagnetEngine.note("player open file=" + this.fileIndex + " subs=" + this.subs.size() + " playlist=" + this.playlist.size());
    }

    @Override // android.app.Activity
    protected void onResume() {
        super.onResume();
        enterImmersive();
        if (this.resumeOnResume && this.player != null && this.prepared && this.surfaceReady) {
            try {
                this.player.start();
            } catch (Throwable th) {
            }
            applySpeed(this.speed);
        }
        this.resumeOnResume = false;
        updatePlayPause();
    }

    @Override // android.app.Activity
    protected void onPause() {
        super.onPause();
        saveProgressNow();
        try {
            if (this.player != null && this.prepared && this.player.isPlaying()) {
                this.resumeOnResume = true;
                this.player.pause();
            }
        } catch (Throwable th) {
        }
        updatePlayPause();
        hideHint();
    }

    @Override // android.app.Activity
    protected void onDestroy() {
        this.alive = false;
        this.ui.removeCallbacksAndMessages(null);
        if (this.playlistDialog != null) {
            try {
                this.playlistDialog.dismiss();
            } catch (Throwable th) {
            }
            this.playlistDialog = null;
        }
        saveProgressNow();
        releasePlayer();
        MagnetEngine.note("player close file=" + this.fileIndex + " pos=" + this.lastKnownPos);
        super.onDestroy();
    }

    @Override // android.app.Activity, android.content.ComponentCallbacks
    public void onConfigurationChanged(Configuration configuration) {
        super.onConfigurationChanged(configuration);
        this.ui.postDelayed(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.1
            @Override // java.lang.Runnable
            public void run() {
                if (MagnetPlayerActivity.this.alive) {
                    MagnetPlayerActivity.this.enterImmersive();
                    MagnetPlayerActivity.this.applyAspect();
                }
            }
        }, 120L);
    }

    @Override // android.app.Activity, android.view.Window.Callback
    public void onWindowFocusChanged(boolean z) {
        super.onWindowFocusChanged(z);
        if (z) {
            enterImmersive();
        }
    }

    @Override // android.app.Activity
    public void onBackPressed() {
        if (this.controls == null) {
            super.onBackPressed();
        } else if (!controlsVisible()) {
            showChrome(true);
        } else {
            saveProgressNow();
            super.onBackPressed();
        }
    }

    private void parsePlaylist(String str) {
        if (str == null || str.length() == 0) {
            return;
        }
        try {
            JSONArray jSONArray = new JSONArray(str);
            for (int i = 0; i < jSONArray.length(); i++) {
                JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
                if (jSONObjectOptJSONObject != null) {
                    PlayItem playItem = new PlayItem();
                    playItem.index = jSONObjectOptJSONObject.optInt("index", -1);
                    playItem.path = jSONObjectOptJSONObject.optString("path", "");
                    playItem.size = jSONObjectOptJSONObject.optLong("size", 0L);
                    if (playItem.index >= 0) {
                        this.playlist.add(playItem);
                    } else {
                        continue;
                    }
                }
            }
        } catch (Throwable th) {
            MagnetEngine.note("player playlist json bad: " + th);
        }
    }

    private void parseSubs(String str) {
        if (str == null || str.length() == 0) {
            return;
        }
        try {
            JSONArray jSONArray = new JSONArray(str);
            for (int i = 0; i < jSONArray.length(); i++) {
                JSONObject jSONObjectOptJSONObject = jSONArray.optJSONObject(i);
                if (jSONObjectOptJSONObject != null) {
                    SubItem subItem = new SubItem();
                    subItem.index = jSONObjectOptJSONObject.optInt("index", i);
                    subItem.path = jSONObjectOptJSONObject.optString("path", "");
                    subItem.mime = jSONObjectOptJSONObject.optString("mime", "");
                    subItem.url = jSONObjectOptJSONObject.optString(EXTRA_URL, "");
                    if (subItem.url.length() != 0 && subItem.mime.length() != 0) {
                        this.subs.add(subItem);
                    }
                }
            }
        } catch (Throwable th) {
            MagnetEngine.note("player subs json bad: " + th);
        }
    }

    private int dp(float f) {
        return (int) ((f * getResources().getDisplayMetrics().density) + 0.5f);
    }

    private GradientDrawable rounded(int i, int i2) {
        GradientDrawable gradientDrawable = new GradientDrawable();
        gradientDrawable.setColor(i);
        gradientDrawable.setCornerRadius(dp(i2));
        return gradientDrawable;
    }

    private Button makeButton(String str) {
        Button button = new Button(this);
        button.setText(str);
        button.setTextSize(12.0f);
        button.setAllCaps(false);
        button.setTextColor(-1);
        button.setBackgroundColor(872415231);
        button.setPadding(dp(4.0f), dp(4.0f), dp(4.0f), dp(4.0f));
        button.setMinWidth(0);
        button.setMinimumWidth(0);
        button.setMinHeight(0);
        button.setMinimumHeight(dp(36.0f));
        return button;
    }

    private TextView makeTimeView() {
        TextView textView = new TextView(this);
        textView.setTextColor(-1513240);
        textView.setTextSize(12.0f);
        textView.setGravity(17);
        textView.setMinimumWidth(dp(46.0f));
        textView.setSingleLine(true);
        textView.setText("00:00");
        return textView;
    }

    private void buildUi() {
        this.root = new FrameLayout(this);
        this.root.setBackgroundColor(-16777216);
        this.surfaceView = new SurfaceView(this);
        FrameLayout.LayoutParams layoutParams = new FrameLayout.LayoutParams(-1, -1);
        layoutParams.gravity = 17;
        this.root.addView(this.surfaceView, layoutParams);
        this.holder = this.surfaceView.getHolder();
        this.holder.addCallback(new SurfaceHolder.Callback() { // from class: com.local.workbench.MagnetPlayerActivity.2
            @Override // android.view.SurfaceHolder.Callback
            public void surfaceCreated(SurfaceHolder surfaceHolder) {
                if (MagnetPlayerActivity.this.alive) {
                    MagnetPlayerActivity.this.surfaceReady = true;
                    MagnetPlayerActivity.this.ensurePlayer();
                    if (MagnetPlayerActivity.this.player != null) {
                        try {
                            MagnetPlayerActivity.this.player.setDisplay(surfaceHolder);
                        } catch (Throwable th) {
                        }
                    }
                    if (!MagnetPlayerActivity.this.subsSettled) {
                        MagnetPlayerActivity.this.status("正在准备字幕…");
                    }
                    MagnetPlayerActivity.this.maybeStartPlayback();
                }
            }

            @Override // android.view.SurfaceHolder.Callback
            public void surfaceChanged(SurfaceHolder surfaceHolder, int i, int i2, int i3) {
            }

            @Override // android.view.SurfaceHolder.Callback
            public void surfaceDestroyed(SurfaceHolder surfaceHolder) {
                MagnetPlayerActivity.this.surfaceReady = false;
                MagnetPlayerActivity.this.saveProgressNow();
                MagnetPlayerActivity.this.startAtMs = MagnetPlayerActivity.this.lastKnownPos;
                MagnetPlayerActivity.this.releasePlayer();
            }
        });
        this.touchLayer = new View(this);
        this.root.addView(this.touchLayer, new FrameLayout.LayoutParams(-1, -1));
        this.touchLayer.setOnTouchListener(new View.OnTouchListener() { // from class: com.local.workbench.MagnetPlayerActivity.3
            @Override // android.view.View.OnTouchListener
            public boolean onTouch(View view, MotionEvent motionEvent) {
                return MagnetPlayerActivity.this.handleTouchEvent(motionEvent);
            }
        });
        this.titleView = new TextView(this);
        this.titleView.setText(this.titleText);
        this.titleView.setTextColor(-1);
        this.titleView.setTextSize(14.0f);
        this.titleView.setShadowLayer(6.0f, KbExtractor.TEMPERATURE, 1.0f, -16777216);
        this.titleView.setSingleLine(true);
        this.titleView.setEllipsize(TextUtils.TruncateAt.END);
        this.titleView.setPadding(dp(16.0f), dp(14.0f), dp(16.0f), dp(14.0f));
        FrameLayout.LayoutParams layoutParams2 = new FrameLayout.LayoutParams(-1, -2);
        layoutParams2.gravity = 48;
        this.root.addView(this.titleView, layoutParams2);
        this.titleView.setVisibility(8);
        this.statusView = new TextView(this);
        this.statusView.setTextColor(-2039584);
        this.statusView.setTextSize(13.0f);
        this.statusView.setGravity(17);
        this.statusView.setPadding(dp(12.0f), dp(8.0f), dp(12.0f), dp(8.0f));
        this.statusView.setBackground(rounded(-1442840576, 10));
        this.statusView.setText("正在缓冲…");
        FrameLayout.LayoutParams layoutParams3 = new FrameLayout.LayoutParams(-2, -2);
        layoutParams3.gravity = 49;
        layoutParams3.topMargin = dp(60.0f);
        this.root.addView(this.statusView, layoutParams3);
        this.statusView.setVisibility(8);
        this.hintView = new TextView(this);
        this.hintView.setTextColor(-1);
        this.hintView.setTextSize(20.0f);
        this.hintView.setGravity(17);
        this.hintView.setPadding(dp(18.0f), dp(12.0f), dp(18.0f), dp(12.0f));
        this.hintView.setShadowLayer(6.0f, KbExtractor.TEMPERATURE, 2.0f, -872415232);
        this.hintView.setBackground(rounded(-1728053248, 12));
        FrameLayout.LayoutParams layoutParams4 = new FrameLayout.LayoutParams(-2, -2);
        layoutParams4.gravity = 17;
        this.root.addView(this.hintView, layoutParams4);
        this.hintView.setVisibility(8);
        this.errorPanel = buildErrorPanel();
        FrameLayout.LayoutParams layoutParams5 = new FrameLayout.LayoutParams(-2, -2);
        layoutParams5.gravity = 17;
        this.root.addView(this.errorPanel, layoutParams5);
        this.errorPanel.setVisibility(8);
        this.controls = buildControls();
        FrameLayout.LayoutParams layoutParams6 = new FrameLayout.LayoutParams(-1, -2);
        layoutParams6.gravity = 80;
        this.root.addView(this.controls, layoutParams6);
        this.controls.setVisibility(8);
        this.controls.setClickable(true);
        setContentView(this.root);
    }

    private LinearLayout buildControls() {
        LinearLayout linearLayout = new LinearLayout(this);
        linearLayout.setOrientation(1);
        linearLayout.setBackground(rounded(-654311424, 0));
        linearLayout.setPadding(dp(10.0f), dp(6.0f), dp(10.0f), dp(10.0f));
        LinearLayout linearLayout2 = new LinearLayout(this);
        linearLayout2.setOrientation(0);
        linearLayout2.setGravity(16);
        this.curTime = makeTimeView();
        this.totalTime = makeTimeView();
        this.totalTime.setText("--:--");
        this.seekBar = new SeekBar(this);
        this.seekBar.setMax(1000);
        this.seekBar.setPadding(dp(6.0f), 0, dp(6.0f), 0);
        this.seekBar.setEnabled(false);
        this.seekBar.setOnSeekBarChangeListener(new SeekBar.OnSeekBarChangeListener() { // from class: com.local.workbench.MagnetPlayerActivity.4
            @Override // android.widget.SeekBar.OnSeekBarChangeListener
            public void onProgressChanged(SeekBar seekBar, int i, boolean z) {
                if (z) {
                    MagnetPlayerActivity.this.curTime.setText(MagnetPlayerActivity.fmt(i));
                }
            }

            @Override // android.widget.SeekBar.OnSeekBarChangeListener
            public void onStartTrackingTouch(SeekBar seekBar) {
                MagnetPlayerActivity.this.userSeeking(true);
            }

            @Override // android.widget.SeekBar.OnSeekBarChangeListener
            public void onStopTrackingTouch(SeekBar seekBar) {
                MagnetPlayerActivity.this.userSeeking(false);
                MagnetPlayerActivity.this.doSeek(seekBar.getProgress());
                MagnetPlayerActivity.this.showChrome(true);
            }
        });
        LinearLayout.LayoutParams layoutParams = new LinearLayout.LayoutParams(-2, -2);
        LinearLayout.LayoutParams layoutParams2 = new LinearLayout.LayoutParams(0, -2, 1.0f);
        linearLayout2.addView(this.curTime, layoutParams);
        linearLayout2.addView(this.seekBar, layoutParams2);
        linearLayout2.addView(this.totalTime, new LinearLayout.LayoutParams(-2, -2));
        linearLayout.addView(linearLayout2, new LinearLayout.LayoutParams(-1, -2));
        LinearLayout linearLayout3 = new LinearLayout(this);
        linearLayout3.setOrientation(0);
        linearLayout3.setGravity(16);
        this.playBtn = makeButton("播放");
        this.speedBtn = makeButton(SPEED_LABELS[this.speedIdx]);
        this.subBtn = makeButton("字幕");
        this.rotateBtn = makeButton("旋转");
        this.listBtn = makeButton("列表");
        this.closeBtn = makeButton("关闭");
        View[] viewArr = {this.playBtn, this.speedBtn, this.subBtn, this.rotateBtn, this.listBtn, this.closeBtn};
        for (int i = 0; i < 6; i++) {
            LinearLayout.LayoutParams layoutParams3 = new LinearLayout.LayoutParams(0, -2, 1.0f);
            layoutParams3.leftMargin = dp(2.0f);
            layoutParams3.rightMargin = dp(2.0f);
            linearLayout3.addView(viewArr[i], layoutParams3);
        }
        linearLayout.addView(linearLayout3, new LinearLayout.LayoutParams(-1, -2));
        this.playBtn.setOnClickListener(new View.OnClickListener() { // from class: com.local.workbench.MagnetPlayerActivity.5
            @Override // android.view.View.OnClickListener
            public void onClick(View view) {
                MagnetPlayerActivity.this.togglePlay();
                MagnetPlayerActivity.this.showChrome(true);
            }
        });
        this.speedBtn.setOnClickListener(new View.OnClickListener() { // from class: com.local.workbench.MagnetPlayerActivity.6
            @Override // android.view.View.OnClickListener
            public void onClick(View view) {
                MagnetPlayerActivity.this.cycleSpeed();
                MagnetPlayerActivity.this.showChrome(true);
            }
        });
        this.subBtn.setOnClickListener(new View.OnClickListener() { // from class: com.local.workbench.MagnetPlayerActivity.7
            @Override // android.view.View.OnClickListener
            public void onClick(View view) {
                MagnetPlayerActivity.this.cycleSubtitle();
                MagnetPlayerActivity.this.showChrome(true);
            }
        });
        this.rotateBtn.setOnClickListener(new View.OnClickListener() { // from class: com.local.workbench.MagnetPlayerActivity.8
            @Override // android.view.View.OnClickListener
            public void onClick(View view) {
                MagnetPlayerActivity.this.rotateScreen();
                MagnetPlayerActivity.this.showChrome(true);
            }
        });
        this.listBtn.setOnClickListener(new View.OnClickListener() { // from class: com.local.workbench.MagnetPlayerActivity.9
            @Override // android.view.View.OnClickListener
            public void onClick(View view) {
                MagnetPlayerActivity.this.showPlaylistDialog();
            }
        });
        this.closeBtn.setOnClickListener(new View.OnClickListener() { // from class: com.local.workbench.MagnetPlayerActivity.10
            @Override // android.view.View.OnClickListener
            public void onClick(View view) {
                MagnetPlayerActivity.this.saveProgressNow();
                MagnetPlayerActivity.this.finish();
            }
        });
        return linearLayout;
    }

    private LinearLayout buildErrorPanel() {
        LinearLayout linearLayout = new LinearLayout(this);
        linearLayout.setOrientation(1);
        linearLayout.setGravity(17);
        linearLayout.setBackground(rounded(-301989888, 12));
        linearLayout.setPadding(dp(20.0f), dp(16.0f), dp(20.0f), dp(16.0f));
        linearLayout.setClickable(true);
        this.errorMsg = new TextView(this);
        this.errorMsg.setTextColor(-1);
        this.errorMsg.setTextSize(14.0f);
        this.errorMsg.setGravity(17);
        linearLayout.addView(this.errorMsg, new LinearLayout.LayoutParams(-2, -2));
        this.retryBtn = makeButton("重试（从当前位置）");
        this.retryBtn.setMinimumWidth(dp(160.0f));
        LinearLayout.LayoutParams layoutParams = new LinearLayout.LayoutParams(-2, -2);
        layoutParams.gravity = 1;
        layoutParams.topMargin = dp(12.0f);
        this.retryBtn.setOnClickListener(new View.OnClickListener() { // from class: com.local.workbench.MagnetPlayerActivity.11
            @Override // android.view.View.OnClickListener
            public void onClick(View view) {
                MagnetPlayerActivity.this.retryFromPosition();
            }
        });
        linearLayout.addView(this.retryBtn, layoutParams);
        return linearLayout;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public boolean controlsVisible() {
        return this.controls != null && this.controls.getVisibility() == 0;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void setChromeVisible(boolean z) {
        if (this.controls == null) {
            return;
        }
        int i = z ? 0 : 8;
        this.controls.setVisibility(i);
        this.titleView.setVisibility(i);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void showChrome(boolean z) {
        setChromeVisible(z);
        this.ui.removeCallbacks(this.hideControlsTask);
        if (z) {
            this.ui.postDelayed(this.hideControlsTask, 3500L);
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void hint(String str, long j) {
        if (this.hintView == null) {
            return;
        }
        this.hintView.setText(str);
        this.hintView.setVisibility(0);
        this.ui.removeCallbacks(this.hideHintTask);
        if (j > 0) {
            this.ui.postDelayed(this.hideHintTask, j);
        }
    }

    private void hintPersist(String str) {
        if (this.hintView == null) {
            return;
        }
        this.hintView.setText(str);
        this.hintView.setVisibility(0);
        this.ui.removeCallbacks(this.hideHintTask);
    }

    private void hideHint() {
        if (this.hintView == null) {
            return;
        }
        this.ui.removeCallbacks(this.hideHintTask);
        this.hintView.setVisibility(8);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void status(String str) {
        if (this.statusView == null) {
            return;
        }
        this.statusView.setText(str);
        this.statusView.setVisibility(0);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void hideStatus() {
        if (this.statusView == null) {
            return;
        }
        this.statusView.setVisibility(8);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void ensurePlayer() {
        if (this.player != null) {
            return;
        }
        try {
            this.player = new MediaPlayer();
            applyAudioAttrs();
            this.player.setOnPreparedListener(new MediaPlayer.OnPreparedListener() { // from class: com.local.workbench.MagnetPlayerActivity.14
                @Override // android.media.MediaPlayer.OnPreparedListener
                public void onPrepared(MediaPlayer mediaPlayer) {
                    MagnetPlayerActivity.this.onPlaybackPrepared(mediaPlayer);
                }
            });
            this.player.setOnCompletionListener(new MediaPlayer.OnCompletionListener() { // from class: com.local.workbench.MagnetPlayerActivity.15
                @Override // android.media.MediaPlayer.OnCompletionListener
                public void onCompletion(MediaPlayer mediaPlayer) {
                    MagnetPlayerActivity.this.onPlaybackCompleted();
                }
            });
            this.player.setOnErrorListener(new MediaPlayer.OnErrorListener() { // from class: com.local.workbench.MagnetPlayerActivity.16
                @Override // android.media.MediaPlayer.OnErrorListener
                public boolean onError(MediaPlayer mediaPlayer, int i, int i2) {
                    MagnetPlayerActivity.this.showPlaybackError(i, i2);
                    return true;
                }
            });
            this.player.setOnInfoListener(new MediaPlayer.OnInfoListener() { // from class: com.local.workbench.MagnetPlayerActivity.17
                @Override // android.media.MediaPlayer.OnInfoListener
                public boolean onInfo(MediaPlayer mediaPlayer, int i, int i2) {
                    if (i == 701) {
                        MagnetPlayerActivity.this.buffering = true;
                        MagnetPlayerActivity.this.status("缓冲中…");
                    } else if (i == 702) {
                        MagnetPlayerActivity.this.buffering = false;
                        if (MagnetPlayerActivity.this.prepared) {
                            MagnetPlayerActivity.this.hideStatus();
                        }
                    }
                    return false;
                }
            });
            this.player.setOnSeekCompleteListener(new MediaPlayer.OnSeekCompleteListener() { // from class: com.local.workbench.MagnetPlayerActivity.18
                @Override // android.media.MediaPlayer.OnSeekCompleteListener
                public void onSeekComplete(MediaPlayer mediaPlayer) {
                    MagnetPlayerActivity.this.applySpeed(MagnetPlayerActivity.this.speed);
                }
            });
            this.player.setOnBufferingUpdateListener(new MediaPlayer.OnBufferingUpdateListener() { // from class: com.local.workbench.MagnetPlayerActivity.19
                @Override // android.media.MediaPlayer.OnBufferingUpdateListener
                public void onBufferingUpdate(MediaPlayer mediaPlayer, int i) {
                    MagnetPlayerActivity.this.bufferPercent = i;
                    if (MagnetPlayerActivity.this.seekBar != null && MagnetPlayerActivity.this.seekBar.getMax() > 0) {
                        MagnetPlayerActivity.this.seekBar.setSecondaryProgress((int) (((double) MagnetPlayerActivity.this.seekBar.getMax()) * (((double) i) / 100.0d)));
                    }
                }
            });
            this.player.setOnVideoSizeChangedListener(new MediaPlayer.OnVideoSizeChangedListener() { // from class: com.local.workbench.MagnetPlayerActivity.20
                @Override // android.media.MediaPlayer.OnVideoSizeChangedListener
                public void onVideoSizeChanged(MediaPlayer mediaPlayer, int i, int i2) {
                    MagnetPlayerActivity.this.videoW = i;
                    MagnetPlayerActivity.this.videoH = i2;
                    MagnetPlayerActivity.this.applyAspect();
                }
            });
        } catch (Throwable th) {
            this.player = null;
            MagnetEngine.note("player create failed: " + th);
            Toast.makeText(this, "播放器初始化失败", 1).show();
        }
    }

    private void applyAudioAttrs() {
        if (this.player == null) {
            return;
        }
        try {
            this.player.setAudioAttributes(new AudioAttributes.Builder().setUsage(1).setContentType(3).build());
        } catch (Throwable th) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void maybeStartPlayback() {
        if (!this.alive || !this.surfaceReady || this.prepared || this.preparing || this.player == null || !this.subsSettled) {
            return;
        }
        prepareNow();
    }

    private void prepareNow() {
        int i;
        if (!this.alive || this.player == null || this.preparing || this.prepared) {
            return;
        }
        this.preparing = true;
        this.buffering = true;
        try {
            this.player.reset();
            applyAudioAttrs();
            this.player.setDataSource(this.url);
            if (this.subsDisabled) {
                i = 0;
            } else {
                i = 0;
                for (int i2 = 0; i2 < this.subs.size(); i2++) {
                    SubItem subItem = this.subs.get(i2);
                    if (subItem.file != null && subItem.file.exists() && subItem.file.length() > 0 && subItem.mime != null && subItem.mime.length() > 0) {
                        try {
                            this.player.addTimedTextSource(subItem.file.getAbsolutePath(), subItem.mime);
                            i++;
                        } catch (Throwable th) {
                        }
                    }
                }
            }
            this.attachedSubs = i;
            if (this.holder != null && this.surfaceReady) {
                this.player.setDisplay(this.holder);
            }
            this.player.prepareAsync();
            status("正在缓冲…");
            MagnetEngine.note("player prepare file=" + this.fileIndex + " subs=" + i);
        } catch (Throwable th2) {
            this.preparing = false;
            this.buffering = false;
            MagnetEngine.note("player prepare failed: " + th2);
            showPlaybackError(-1, 0);
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void onPlaybackPrepared(MediaPlayer mediaPlayer) {
        if (this.alive) {
            this.prepared = true;
            this.preparing = false;
            this.buffering = false;
            if (this.errorPanel != null) {
                this.errorPanel.setVisibility(8);
            }
            hideStatus();
            try {
                this.durationMs = Math.max(0, mediaPlayer.getDuration());
            } catch (Throwable th) {
                this.durationMs = 0L;
            }
            if (this.seekBar != null) {
                if (this.durationMs > 0) {
                    this.seekBar.setMax((int) Math.min(this.durationMs, 2147483647L));
                    this.seekBar.setEnabled(true);
                    this.totalTime.setText(fmt(this.durationMs));
                } else {
                    this.seekBar.setMax(1000);
                    this.seekBar.setEnabled(false);
                    this.totalTime.setText("--:--");
                }
                this.seekBar.setSecondaryProgress(0);
            }
            if (this.startAtMs > LlmService.QUEUE_WAIT_MS && this.durationMs > 0) {
                int iMin = (int) Math.min(this.startAtMs, Math.max(0L, this.durationMs - 1500));
                try {
                    mediaPlayer.seekTo(iMin);
                    this.lastKnownPos = iMin;
                } catch (Throwable th2) {
                }
            }
            this.startAtMs = this.lastKnownPos;
            if (this.autoPlay) {
                try {
                    mediaPlayer.start();
                } catch (Throwable th3) {
                }
                applySpeed(this.speed);
            }
            selectDefaultSubtitle();
            updatePlayPause();
            updateSpeedButton();
            showChrome(true);
            MagnetEngine.note("player prepared dur=" + this.durationMs + " at=" + this.lastKnownPos + " tracks=" + this.textTracks.size());
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void onPlaybackCompleted() {
        if (this.alive) {
            updatePlayPause();
            if (playNextIfAny()) {
                return;
            }
            hint("播放结束", STAT_POLL_MS);
            showChrome(true);
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void showPlaybackError(int i, int i2) {
        if (!this.subtitleFallbackTried && this.attachedSubs > 0 && this.player != null) {
            this.subtitleFallbackTried = true;
            this.subsDisabled = true;
            this.attachedSubs = 0;
            MagnetEngine.note("player error with subs, retry without subtitles: " + i + "/" + i2);
            try {
                prepareNow();
                return;
            } catch (Throwable th) {
            }
        }
        this.prepared = false;
        this.preparing = false;
        this.buffering = false;
        updatePlayPause();
        hideStatus();
        hideHint();
        String str = i < 0 ? "" : "（" + i + "/" + i2 + "）";
        if (this.errorMsg != null) {
            this.errorMsg.setText("播放失败" + str + "\n可能是容器/编码不受支持，或这个文件暂时没有可用 peer。\n点「重试」会从当前位置继续。");
        }
        if (this.errorPanel != null) {
            this.errorPanel.setVisibility(0);
        }
        showChrome(true);
        MagnetEngine.note("player error what=" + i + " extra=" + i2);
        Toast.makeText(this, "播放失败" + str, 1).show();
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void retryFromPosition() {
        if (this.errorPanel != null) {
            this.errorPanel.setVisibility(8);
        }
        this.startAtMs = this.lastKnownPos;
        this.autoPlay = true;
        releasePlayer();
        ensurePlayer();
        status("正在重试…");
        maybeStartPlayback();
        if (!this.surfaceReady) {
            MagnetEngine.note("player retry waiting surface");
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void releasePlayer() {
        MediaPlayer mediaPlayer = this.player;
        this.player = null;
        this.prepared = false;
        this.preparing = false;
        this.buffering = false;
        this.textTracks.clear();
        this.subState = -1;
        if (mediaPlayer != null) {
            try {
                mediaPlayer.reset();
            } catch (Throwable th) {
            }
            try {
                mediaPlayer.release();
            } catch (Throwable th2) {
            }
        }
        updateSubButton();
        updatePlayPause();
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void applyAspect() {
        FrameLayout.LayoutParams layoutParams;
        if (this.surfaceView == null || this.videoW <= 0 || this.videoH <= 0) {
            return;
        }
        try {
            DisplayMetrics displayMetrics = getResources().getDisplayMetrics();
            int i = displayMetrics.widthPixels;
            int i2 = displayMetrics.heightPixels;
            if (i > 0 && i2 > 0) {
                float f = this.videoW / this.videoH;
                int i3 = (int) (i / f);
                if (i3 <= i2) {
                    i2 = i3;
                } else {
                    i = (int) (i2 * f);
                }
                if (i > 0 && i2 > 0) {
                    ViewGroup.LayoutParams layoutParams2 = this.surfaceView.getLayoutParams();
                    if (layoutParams2 instanceof FrameLayout.LayoutParams) {
                        layoutParams = (FrameLayout.LayoutParams) layoutParams2;
                    } else {
                        layoutParams = new FrameLayout.LayoutParams(i, i2);
                    }
                    layoutParams.width = i;
                    layoutParams.height = i2;
                    layoutParams.gravity = 17;
                    this.surfaceView.setLayoutParams(layoutParams);
                }
            }
        } catch (Throwable th) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void togglePlay() {
        if (this.player == null || !this.prepared) {
            hint(this.subsSettled ? "正在缓冲…" : "正在准备字幕…", 1200L);
            return;
        }
        try {
            if (this.player.isPlaying()) {
                this.player.pause();
                this.autoPlay = false;
                hint("已暂停", 800L);
            } else {
                int currentPosition = this.player.getCurrentPosition();
                if (this.durationMs > 0 && currentPosition >= this.durationMs - 800) {
                    this.player.seekTo(0);
                    this.lastKnownPos = 0L;
                }
                this.player.start();
                applySpeed(this.speed);
                this.autoPlay = true;
                hint("播放中", 800L);
            }
        } catch (Throwable th) {
            MagnetEngine.note("player toggle failed: " + th);
        }
        updatePlayPause();
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void doSeek(long j) {
        if (this.player == null || !this.prepared) {
            return;
        }
        try {
            int iClampL = (int) clampL(j, 0L, this.durationMs > 0 ? this.durationMs : 2147483647L);
            this.player.seekTo(iClampL);
            long j2 = iClampL;
            this.lastKnownPos = j2;
            if (this.seekBar != null) {
                this.seekBar.setProgress(iClampL);
            }
            if (this.curTime != null) {
                this.curTime.setText(fmt(j2));
            }
        } catch (Throwable th) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void applySpeed(float f) {
        PlaybackParams playbackParams;
        if (this.player == null || !this.prepared) {
            return;
        }
        try {
            playbackParams = this.player.getPlaybackParams();
        } catch (Throwable th) {
            playbackParams = null;
        }
        if (playbackParams == null) {
            try {
                playbackParams = new PlaybackParams();
            } catch (Throwable th2) {
                MagnetEngine.note("setPlaybackParams failed: " + th2);
                return;
            }
        }
        playbackParams.setSpeed(f);
        this.player.setPlaybackParams(playbackParams);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void cycleSpeed() {
        this.speedIdx = (this.speedIdx + 1) % SPEEDS.length;
        this.speed = SPEEDS[this.speedIdx];
        applySpeed(this.speed);
        updateSpeedButton();
        hint(SPEED_LABELS[this.speedIdx], 900L);
        this.ui.removeCallbacks(this.hideControlsTask);
        this.ui.postDelayed(this.hideControlsTask, 3500L);
    }

    private void updateSpeedButton() {
        if (this.speedBtn != null) {
            this.speedBtn.setText(SPEED_LABELS[this.speedIdx]);
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void updatePlayPause() {
        if (this.playBtn == null) {
            return;
        }
        boolean z = false;
        try {
            if (this.prepared && this.player != null && this.player.isPlaying()) {
                z = true;
            }
        } catch (Throwable th) {
        }
        if (z != this.playBtnShowsPlaying) {
            this.playBtnShowsPlaying = z;
            this.playBtn.setText(z ? "暂停" : "播放");
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void startBoost() {
        if (this.player == null || !this.prepared) {
            return;
        }
        this.longPressDone = true;
        this.boostWasPlaying = false;
        try {
            this.boostWasPlaying = this.player.isPlaying();
            if (!this.boostWasPlaying) {
                this.player.start();
            }
        } catch (Throwable th) {
        }
        applySpeed(2.0f);
        hintPersist("2x 快进中");
    }

    private void endBoost() {
        if (this.longPressDone) {
            this.longPressDone = false;
            applySpeed(this.speed);
            if (!this.boostWasPlaying) {
                try {
                    this.player.pause();
                } catch (Throwable th) {
                }
            }
            hideHint();
            updatePlayPause();
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void rotateScreen() {
        try {
            if (getResources().getConfiguration().orientation == 2) {
                setRequestedOrientation(7);
                hint("竖屏", 900L);
            } else {
                setRequestedOrientation(6);
                hint("横屏", 900L);
            }
        } catch (Throwable th) {
        }
    }

    private void startSubtitleDownloads() {
        if (this.subs.isEmpty()) {
            this.subsSettled = true;
            updateSubButton();
            return;
        }
        File file = new File(getCacheDir(), EXTRA_SUBS);
        for (int i = 0; i < this.subs.size(); i++) {
            final SubItem subItem = this.subs.get(i);
            final File file2 = new File(file, subItem.index + extOf(subItem.path));
            if (file2.exists() && file2.length() > 0) {
                subItem.file = file2;
            } else {
                this.subsPending++;
                new Thread(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.21
                    @Override // java.lang.Runnable
                    public void run() {
                        MagnetPlayerActivity.this.downloadSubtitle(subItem, file2);
                    }
                }, "wb-magnet-sub").start();
            }
        }
        if (this.subsPending == 0) {
            this.subsSettled = true;
            updateSubButton();
        } else {
            this.ui.postDelayed(this.subSettleFallback, 3500L);
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    /* JADX WARN: Code duplicated, block: B:63:0x010d  */
    /* JADX WARN: Code duplicated, block: B:87:0x00ff A[EXC_TOP_SPLITTER, SYNTHETIC] */
    /* JADX WARN: Code duplicated, block: B:93:0x0106 A[EXC_TOP_SPLITTER, SYNTHETIC] */
    public void downloadSubtitle(final SubItem subItem, final File file) {
        InputStream inputStream;
        FileOutputStream fileOutputStream;
        File file2 = new File(file.getAbsolutePath() + ".tmp");
        final boolean z = false;
        HttpURLConnection httpURLConnection = null;
        try {
            HttpURLConnection httpURLConnection2 = (HttpURLConnection) new URL(subItem.url).openConnection();
            try {
                httpURLConnection2.setConnectTimeout(8000);
                httpURLConnection2.setReadTimeout(8000);
                httpURLConnection2.setRequestProperty("Accept", "*/*");
                if (httpURLConnection2.getResponseCode() != 200) {
                    throw new IOException("http " + httpURLConnection2.getResponseCode());
                }
                File parentFile = file.getParentFile();
                if (parentFile != null && !parentFile.exists()) {
                    parentFile.mkdirs();
                }
                inputStream = httpURLConnection2.getInputStream();
                try {
                    fileOutputStream = new FileOutputStream(file2);
                    try {
                        byte[] bArr = new byte[CoreApi.MAX_META_BYTES];
                        long j = 0;
                        while (true) {
                            int i = inputStream.read(bArr);
                            try {
                                if (i > 0) {
                                    fileOutputStream.write(bArr, 0, i);
                                    j += (long) i;
                                    if (j > SUB_MAX_BYTES) {
                                        throw new IOException("subtitle too large");
                                    }
                                } else {
                                    fileOutputStream.close();
                                    inputStream.close();
                                    if (file2.length() > 0 && file2.renameTo(file)) {
                                        z = true;
                                    } else if (file.exists()) {
                                        file.delete();
                                    }
                                    if (httpURLConnection2 != null) {
                                        httpURLConnection2.disconnect();
                                    }
                                    if (!z && file2.exists()) {
                                        break;
                                    }
                                    this.ui.post(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.23
                                        @Override // java.lang.Runnable
                                        public void run() {
                                            if (MagnetPlayerActivity.this.alive) {
                                                MagnetPlayerActivity.this.onSubtitleReady(subItem, file, z);
                                            }
                                        }
                                    });
                                }
                                MagnetEngine.note("subtitle download failed: " + th);
                                if (fileOutputStream != null) {
                                    try {
                                        fileOutputStream.close();
                                    } catch (Throwable th) {
                                    }
                                }
                                if (inputStream != null) {
                                    try {
                                        inputStream.close();
                                    } catch (Throwable th2) {
                                    }
                                }
                                if (httpURLConnection != null) {
                                    httpURLConnection.disconnect();
                                }
                                if (file2.exists()) {
                                    break;
                                }
                                this.ui.post(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.23
                                    @Override // java.lang.Runnable
                                    public void run() {
                                        if (MagnetPlayerActivity.this.alive) {
                                            MagnetPlayerActivity.this.onSubtitleReady(subItem, file, z);
                                        }
                                    }
                                });
                            } catch (Throwable th3) {
                                if (fileOutputStream != null) {
                                    try {
                                        fileOutputStream.close();
                                    } catch (Throwable th4) {
                                    }
                                }
                                if (inputStream != null) {
                                    try {
                                        inputStream.close();
                                    } catch (Throwable th5) {
                                    }
                                }
                                if (httpURLConnection != null) {
                                    httpURLConnection.disconnect();
                                }
                                if (file2.exists()) {
                                    file2.delete();
                                    throw th3;
                                }
                                throw th3;
                            }
                            httpURLConnection = httpURLConnection2;
                        }
                    } catch (Throwable th6) {
                        th = th6;
                        httpURLConnection = httpURLConnection2;
                        MagnetEngine.note("subtitle download failed: " + th);
                        if (fileOutputStream != null) {
                            fileOutputStream.close();
                        }
                        if (inputStream != null) {
                            inputStream.close();
                        }
                        if (httpURLConnection != null) {
                            httpURLConnection.disconnect();
                        }
                        if (file2.exists()) {
                            break;
                        }
                        this.ui.post(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.23
                            @Override // java.lang.Runnable
                            public void run() {
                                if (MagnetPlayerActivity.this.alive) {
                                    MagnetPlayerActivity.this.onSubtitleReady(subItem, file, z);
                                }
                            }
                        });
                    }
                } catch (Throwable th7) {
                    th = th7;
                    fileOutputStream = null;
                }
                file2.delete();
                this.ui.post(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.23
                    @Override // java.lang.Runnable
                    public void run() {
                        if (MagnetPlayerActivity.this.alive) {
                            MagnetPlayerActivity.this.onSubtitleReady(subItem, file, z);
                        }
                    }
                });
            } catch (Throwable th8) {
                th = th8;
                inputStream = null;
                fileOutputStream = null;
            }
        } catch (Throwable th9) {
            th = th9;
            inputStream = null;
            fileOutputStream = null;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void onSubtitleReady(SubItem subItem, File file, boolean z) {
        if (!z) {
            file = null;
        }
        subItem.file = file;
        if (this.subsPending > 0) {
            this.subsPending--;
        }
        if (this.subsPending == 0) {
            this.subsSettled = true;
            this.ui.removeCallbacks(this.subSettleFallback);
            updateSubButton();
            maybeStartPlayback();
            return;
        }
        updateSubButton();
    }

    private void selectDefaultSubtitle() {
        this.textTracks.clear();
        this.subState = -1;
        if (this.player == null || !this.prepared) {
            updateSubButton();
            return;
        }
        try {
            MediaPlayer.TrackInfo[] trackInfo = this.player.getTrackInfo();
            for (int i = 0; trackInfo != null && i < trackInfo.length; i++) {
                int trackType = trackInfo[i].getTrackType();
                if (trackType == 3 || trackType == 4) {
                    this.textTracks.add(Integer.valueOf(i));
                }
            }
        } catch (Throwable th) {
            MagnetEngine.note("getTrackInfo failed: " + th);
        }
        if (!this.textTracks.isEmpty()) {
            try {
                this.player.selectTrack(this.textTracks.get(0).intValue());
                this.subState = 0;
            } catch (Throwable th2) {
                this.subState = -1;
                MagnetEngine.note("selectTrack failed: " + th2);
            }
        }
        updateSubButton();
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void cycleSubtitle() {
        if (this.textTracks.isEmpty()) {
            boolean zAnySubtitleFile = anySubtitleFile();
            if (!this.subs.isEmpty() && !zAnySubtitleFile && this.subsSettled) {
                hint("字幕下载失败，本片无字幕", 1600L);
                return;
            } else if (this.subs.isEmpty()) {
                hint("本片没有字幕", 1400L);
                return;
            } else {
                hint("字幕还没准备好", 1400L);
                return;
            }
        }
        if (this.player == null || !this.prepared) {
            hint("等播放开始后再切字幕", 1400L);
            return;
        }
        try {
            if (this.subState == -1) {
                this.subState = 0;
                this.player.selectTrack(this.textTracks.get(0).intValue());
                hint("字幕 " + (this.subState + 1), 900L);
            } else if (this.subState + 1 < this.textTracks.size()) {
                try {
                    this.player.deselectTrack(this.textTracks.get(this.subState).intValue());
                } catch (Throwable th) {
                }
                this.subState++;
                this.player.selectTrack(this.textTracks.get(this.subState).intValue());
                hint("字幕 " + (this.subState + 1), 900L);
            } else {
                try {
                    this.player.deselectTrack(this.textTracks.get(this.subState).intValue());
                } catch (Throwable th2) {
                }
                this.subState = -1;
                hint("字幕关", 900L);
            }
        } catch (Throwable th3) {
            MagnetEngine.note("subtitle switch failed: " + th3);
        }
        updateSubButton();
    }

    private boolean anySubtitleFile() {
        for (int i = 0; i < this.subs.size(); i++) {
            if (this.subs.get(i).file != null) {
                return true;
            }
        }
        return false;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void updateSubButton() {
        if (this.subBtn == null) {
            return;
        }
        String str = "字幕";
        if (!this.textTracks.isEmpty()) {
            str = this.subState == -1 ? "字幕关" : "字幕" + (this.subState + 1);
        } else if (!this.subs.isEmpty() && !anySubtitleFile() && this.subsSettled) {
            str = "字幕无";
        }
        this.subBtn.setText(str);
    }

    private static String extOf(String str) {
        String lowerCase = str == null ? "" : str.toLowerCase(Locale.ROOT);
        if (lowerCase.endsWith(".srt")) {
            return ".srt";
        }
        if (lowerCase.endsWith(".ass")) {
            return ".ass";
        }
        if (lowerCase.endsWith(".ssa")) {
            return ".ssa";
        }
        if (!lowerCase.endsWith(".vtt")) {
            return ".srt";
        }
        return ".vtt";
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void showPlaylistDialog() {
        if (this.playlist.isEmpty()) {
            hint("这个种没有其他可播文件", 1500L);
            return;
        }
        String[] strArr = new String[this.playlist.size()];
        int i = -1;
        int i2 = 0;
        while (i2 < this.playlist.size()) {
            PlayItem playItem = this.playlist.get(i2);
            int i3 = i2 + 1;
            strArr[i2] = i3 + ". " + baseName(playItem.path) + "  ·  " + sizeText(playItem.size);
            if (playItem.index == this.fileIndex) {
                i = i2;
            }
            i2 = i3;
        }
        if (this.playlistDialog != null) {
            try {
                this.playlistDialog.dismiss();
            } catch (Throwable th) {
            }
            this.playlistDialog = null;
        }
        AlertDialog.Builder builder = new AlertDialog.Builder(this);
        builder.setTitle("播放列表（" + this.playlist.size() + " 个文件）");
        builder.setSingleChoiceItems(strArr, i, new DialogInterface.OnClickListener() { // from class: com.local.workbench.MagnetPlayerActivity.24
            @Override // android.content.DialogInterface.OnClickListener
            public void onClick(DialogInterface dialogInterface, int i4) {
                if (MagnetPlayerActivity.this.playlistDialog != null) {
                    try {
                        MagnetPlayerActivity.this.playlistDialog.dismiss();
                    } catch (Throwable th2) {
                    }
                }
                if (i4 >= 0 && i4 < MagnetPlayerActivity.this.playlist.size()) {
                    PlayItem playItem2 = (PlayItem) MagnetPlayerActivity.this.playlist.get(i4);
                    if (playItem2.index == MagnetPlayerActivity.this.fileIndex) {
                        MagnetPlayerActivity.this.hint("已经是这个文件", 1200L);
                    } else {
                        MagnetPlayerActivity.this.switchToFile(playItem2.index);
                    }
                }
            }
        });
        builder.setNegativeButton("取消", (DialogInterface.OnClickListener) null);
        this.playlistDialog = builder.create();
        this.playlistDialog.setOnDismissListener(new DialogInterface.OnDismissListener() { // from class: com.local.workbench.MagnetPlayerActivity.25
            @Override // android.content.DialogInterface.OnDismissListener
            public void onDismiss(DialogInterface dialogInterface) {
                MagnetPlayerActivity.this.playlistDialog = null;
                if (MagnetPlayerActivity.this.alive) {
                    MagnetPlayerActivity.this.showChrome(true);
                }
            }
        });
        this.playlistDialog.show();
        this.ui.removeCallbacks(this.hideControlsTask);
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void switchToFile(int i) {
        if (i == this.fileIndex) {
            hint("已经是这个文件", 1200L);
            return;
        }
        final String strBuildPlayUrl = buildPlayUrl(i);
        if (strBuildPlayUrl == null) {
            hint("切换失败：播放地址无效", 1800L);
            return;
        }
        saveProgressNow();
        status("正在切换文件…");
        new Thread(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.26
            @Override // java.lang.Runnable
            public void run() {
                final String strHitPlayEndpoint;
                final boolean z = false;
                try {
                    strHitPlayEndpoint = MagnetPlayerActivity.this.hitPlayEndpoint(strBuildPlayUrl);
                    if (strHitPlayEndpoint != null) {
                        z = true;
                    }
                } catch (Throwable th) {
                    MagnetEngine.note("play switch failed: " + th);
                    strHitPlayEndpoint = null;
                }
                MagnetPlayerActivity.this.ui.post(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.26.1
                    @Override // java.lang.Runnable
                    public void run() {
                        if (MagnetPlayerActivity.this.alive) {
                            if (!z) {
                                MagnetPlayerActivity.this.hideStatus();
                                MagnetPlayerActivity.this.hint("切换失败，请重试", 1800L);
                            } else {
                                if (strHitPlayEndpoint != null && strHitPlayEndpoint.contains("\"queued\":true")) {
                                    Toast.makeText(MagnetPlayerActivity.this, "正在准备下一个文件，就绪后自动打开", 1).show();
                                }
                                MagnetPlayerActivity.this.finish();
                            }
                        }
                    }
                });
            }
        }, "wb-magnet-play").start();
    }

    private String buildPlayUrl(int i) {
        try {
            Uri uri = Uri.parse(this.url);
            String queryParameter = uri.getQueryParameter("id");
            if (queryParameter == null || queryParameter.length() == 0) {
                queryParameter = this.taskId;
            }
            String queryParameter2 = uri.getQueryParameter("t");
            if (queryParameter != null && queryParameter.length() != 0 && queryParameter2 != null && queryParameter2.length() != 0) {
                return (uri.getScheme() == null ? "http" : uri.getScheme()) + "://" + (uri.getAuthority() == null ? "127.0.0.1:8790" : uri.getAuthority()) + "/api/magnet/play?id=" + queryParameter + "&index=" + i + "&t=" + queryParameter2;
            }
            return null;
        } catch (Throwable th) {
            return null;
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public String hitPlayEndpoint(String str) {
        HttpURLConnection httpURLConnection;
        InputStream inputStream;
        try {
            httpURLConnection = (HttpURLConnection) new URL(str).openConnection();
            try {
                httpURLConnection.setConnectTimeout(3000);
                httpURLConnection.setReadTimeout(5000);
                int responseCode = httpURLConnection.getResponseCode();
                if (responseCode >= 200 && responseCode < 400) {
                    inputStream = httpURLConnection.getInputStream();
                    try {
                        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                        byte[] bArr = new byte[CloudPayload.DEFAULT_MAX_TOKENS];
                        do {
                            int i = inputStream.read(bArr);
                            if (i <= 0) {
                                break;
                            }
                            byteArrayOutputStream.write(bArr, 0, i);
                        } while (byteArrayOutputStream.size() <= 8192);
                        String str2 = new String(byteArrayOutputStream.toByteArray(), "UTF-8");
                        if (inputStream != null) {
                            try {
                                inputStream.close();
                            } catch (Throwable th) {
                            }
                        }
                        if (httpURLConnection != null) {
                            httpURLConnection.disconnect();
                        }
                        return str2;
                    } catch (Throwable th2) {
                        if (inputStream != null) {
                            try {
                                inputStream.close();
                            } catch (Throwable th3) {
                            }
                        }
                        if (httpURLConnection != null) {
                            httpURLConnection.disconnect();
                        }
                        return null;
                    }
                }
                if (httpURLConnection != null) {
                    httpURLConnection.disconnect();
                }
                return null;
            } catch (Throwable th4) {
                inputStream = null;
            }
        } catch (Throwable th5) {
            httpURLConnection = null;
            inputStream = null;
        }
    }

    private boolean playNextIfAny() {
        int i;
        int i2 = 0;
        while (true) {
            if (i2 >= this.playlist.size()) {
                i2 = -1;
                break;
            }
            if (this.playlist.get(i2).index == this.fileIndex) {
                break;
            }
            i2++;
        }
        if (i2 < 0 || (i = i2 + 1) >= this.playlist.size()) {
            return false;
        }
        int i3 = this.playlist.get(i).index;
        hint("即将播放：" + baseName(this.playlist.get(i).path), 1500L);
        switchToFile(i3);
        return true;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void saveProgressNow() {
        long j;
        long j2;
        if (this.hash == null || this.hash.length() == 0) {
            return;
        }
        long j3 = this.lastKnownPos;
        long duration = this.durationMs;
        if (this.player != null && this.prepared) {
            try {
                int currentPosition = this.player.getCurrentPosition();
                if (currentPosition >= 0) {
                    j3 = currentPosition;
                }
                if (duration <= 0) {
                    duration = this.player.getDuration();
                }
            } catch (Throwable th) {
            }
            j = j3;
            j2 = duration;
        } else {
            j = j3;
            j2 = duration;
        }
        if (j <= 0) {
            return;
        }
        this.lastKnownPos = j;
        try {
            MagnetHistory.saveProgress(this, this.hash, this.fileIndex, j, j2);
        } catch (Throwable th2) {
            MagnetEngine.note("saveProgress failed: " + th2);
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public boolean isUserSeeking() {
        return this.userSeekingFlag;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void userSeeking(boolean z) {
        this.userSeekingFlag = z;
        if (z) {
            this.ui.removeCallbacks(this.hideControlsTask);
        } else {
            showChrome(true);
        }
    }

    /* JADX INFO: renamed from: com.local.workbench.MagnetPlayerActivity$28, reason: invalid class name */
    class AnonymousClass28 implements Runnable {
        AnonymousClass28() {
        }

        @Override // java.lang.Runnable
        public void run() {
            if (MagnetPlayerActivity.this.alive) {
                final String str = MagnetPlayerActivity.this.statUrl;
                if (str == null || str.length() <= 0 || (MagnetPlayerActivity.this.prepared && !MagnetPlayerActivity.this.buffering)) {
                    if (MagnetPlayerActivity.this.prepared && !MagnetPlayerActivity.this.buffering) {
                        MagnetPlayerActivity.this.hideStatus();
                    }
                } else {
                    new Thread(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.28.1
                        @Override // java.lang.Runnable
                        public void run() {
                            final String strFetchStatLine = MagnetPlayerActivity.this.fetchStatLine(str);
                            if (strFetchStatLine == null) {
                                return;
                            }
                            MagnetPlayerActivity.this.ui.post(new Runnable() { // from class: com.local.workbench.MagnetPlayerActivity.28.1.1
                                @Override // java.lang.Runnable
                                public void run() {
                                    if (MagnetPlayerActivity.this.alive) {
                                        if (!MagnetPlayerActivity.this.prepared || MagnetPlayerActivity.this.buffering) {
                                            MagnetPlayerActivity.this.status(strFetchStatLine);
                                        } else {
                                            MagnetPlayerActivity.this.hideStatus();
                                        }
                                    }
                                }
                            });
                        }
                    }, "wb-magnet-stat").start();
                }
                MagnetPlayerActivity.this.ui.postDelayed(this, MagnetPlayerActivity.STAT_POLL_MS);
            }
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public String fetchStatLine(String str) {
        HttpURLConnection httpURLConnection;
        InputStream inputStream;
        String str2;
        try {
            httpURLConnection = (HttpURLConnection) new URL(str).openConnection();
            try {
                httpURLConnection.setConnectTimeout(2500);
                httpURLConnection.setReadTimeout(2500);
                if (httpURLConnection.getResponseCode() == 200) {
                    inputStream = httpURLConnection.getInputStream();
                    try {
                        ByteArrayOutputStream byteArrayOutputStream = new ByteArrayOutputStream();
                        byte[] bArr = new byte[CloudPayload.DEFAULT_MAX_TOKENS];
                        while (true) {
                            int i = inputStream.read(bArr);
                            if (i <= 0) {
                                break;
                            }
                            byteArrayOutputStream.write(bArr, 0, i);
                        }
                        JSONObject jSONObject = new JSONObject(new String(byteArrayOutputStream.toByteArray(), "UTF-8"));
                        int iOptInt = jSONObject.optInt("peers", 0);
                        long jOptLong = jSONObject.optLong("rate", 0L);
                        double d = 0.0d;
                        double d2 = 100.0d;
                        double dOptDouble = jSONObject.optDouble("progress", 0.0d) * 100.0d;
                        if (dOptDouble >= 0.0d) {
                            d = dOptDouble;
                        }
                        if (d <= 100.0d) {
                            d2 = d;
                        }
                        if (jOptLong >= 1048576) {
                            str2 = String.format(Locale.ROOT, "%.1f MB/s", Double.valueOf(jOptLong / 1048576.0d));
                        } else if (jOptLong >= 1024) {
                            str2 = String.format(Locale.ROOT, "%.0f KB/s", Double.valueOf(jOptLong / 1024.0d));
                        } else {
                            str2 = jOptLong + " B/s";
                        }
                        String str3 = String.format(Locale.ROOT, "缓冲中… %d 个 peer · %s · 已下 %.0f%%", Integer.valueOf(iOptInt), str2, Double.valueOf(d2));
                        if (inputStream != null) {
                            try {
                                inputStream.close();
                            } catch (Throwable th) {
                            }
                        }
                        if (httpURLConnection != null) {
                            httpURLConnection.disconnect();
                        }
                        return str3;
                    } catch (Throwable th2) {
                    }
                } else {
                    if (httpURLConnection != null) {
                        httpURLConnection.disconnect();
                    }
                    return null;
                }
            } catch (Throwable th3) {
                inputStream = null;
            }
        } catch (Throwable th4) {
            httpURLConnection = null;
            inputStream = null;
        }
        if (inputStream != null) {
            try {
                inputStream.close();
            } catch (Throwable th5) {
            }
        }
        if (httpURLConnection != null) {
            httpURLConnection.disconnect();
        }
        return null;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public boolean handleTouchEvent(MotionEvent motionEvent) {
        switch (motionEvent.getActionMasked()) {
            case 0:
                this.downX = motionEvent.getX();
                this.downY = motionEvent.getY();
                this.dragMode = 0;
                this.moved = false;
                this.longPressDone = false;
                this.seekStartMs = this.lastKnownPos;
                this.volMax = 1;
                if (this.am != null) {
                    try {
                        this.volStart = this.am.getStreamVolume(3);
                        this.volMax = Math.max(1, this.am.getStreamMaxVolume(3));
                        break;
                    } catch (Throwable th) {
                    }
                }
                this.brightStart = currentBrightness();
                this.ui.removeCallbacks(this.longPressTask);
                if (this.prepared) {
                    this.ui.postDelayed(this.longPressTask, LONG_PRESS_MS);
                }
                if (controlsVisible()) {
                    showChrome(true);
                }
                break;
            case 1:
                this.ui.removeCallbacks(this.longPressTask);
                if (this.longPressDone) {
                    endBoost();
                } else if (this.dragMode == 1) {
                    doSeek(this.seekPreviewMs);
                    hint(fmt(this.seekPreviewMs), 900L);
                    this.dragMode = 0;
                } else if (this.dragMode == 2 || this.dragMode == 3) {
                    hideHint();
                    this.dragMode = 0;
                } else {
                    this.dragMode = 0;
                    if (!this.moved) {
                        handleTap();
                    }
                }
                break;
            case 2:
                if (!this.longPressDone) {
                    float x = motionEvent.getX() - this.downX;
                    float y = motionEvent.getY() - this.downY;
                    if (this.dragMode == 0) {
                        if (Math.abs(x) > this.touchSlop || Math.abs(y) > this.touchSlop) {
                            this.ui.removeCallbacks(this.longPressTask);
                            this.moved = true;
                            if (Math.abs(x) >= Math.abs(y)) {
                                if (this.prepared && this.durationMs > 0) {
                                    this.dragMode = 1;
                                }
                            } else if (this.downX < screenWidth() / 2.0f) {
                                this.dragMode = 2;
                            } else {
                                this.dragMode = 3;
                            }
                        }
                    }
                    if (this.dragMode == 1) {
                        this.seekPreviewMs = clampL(this.seekStartMs + ((long) (((double) (x / Math.max(1.0f, screenWidth()))) * (this.durationMs / 2.0d))), 0L, this.durationMs);
                        hintPersist(fmt(this.seekPreviewMs) + " / " + fmt(this.durationMs));
                    } else if (this.dragMode == 2) {
                        setBrightness(clampF(this.brightStart + (((-y) / Math.max(1.0f, screenHeight())) * 1.5f), 0.02f, 1.0f));
                        hintPersist("亮度 " + Math.round(currentBrightness() * 100.0f) + "%");
                    } else if (this.dragMode == 3) {
                        int iClampI = clampI(Math.round(this.volStart + (((-y) / Math.max(1.0f, screenHeight())) * 1.5f * this.volMax)), 0, this.volMax);
                        if (this.am != null) {
                            try {
                                this.am.setStreamVolume(3, iClampI, 0);
                                break;
                            } catch (Throwable th2) {
                            }
                        }
                        hintPersist("音量 " + Math.round((iClampI * 100.0f) / this.volMax) + "%");
                    }
                    break;
                }
                break;
            case 3:
                this.ui.removeCallbacks(this.longPressTask);
                if (this.longPressDone) {
                    endBoost();
                }
                if (this.dragMode == 1) {
                    doSeek(this.seekPreviewMs);
                }
                this.dragMode = 0;
                break;
        }
        return true;
    }

    private void handleTap() {
        long jCurrentTimeMillis = System.currentTimeMillis();
        if (jCurrentTimeMillis - this.lastTapTime < DOUBLE_TAP_MS) {
            this.ui.removeCallbacks(this.singleTapTask);
            this.lastTapTime = 0L;
            togglePlay();
        } else {
            this.lastTapTime = jCurrentTimeMillis;
            this.ui.postDelayed(this.singleTapTask, DOUBLE_TAP_MS);
        }
    }

    private int screenWidth() {
        return this.touchLayer == null ? getResources().getDisplayMetrics().widthPixels : this.touchLayer.getWidth();
    }

    private int screenHeight() {
        return this.touchLayer == null ? getResources().getDisplayMetrics().heightPixels : this.touchLayer.getHeight();
    }

    private float currentBrightness() {
        float f;
        try {
            WindowManager.LayoutParams attributes = getWindow().getAttributes();
            if (attributes.screenBrightness >= 0.01f && attributes.screenBrightness <= 1.0f) {
                this.lastBrightness = attributes.screenBrightness;
                return attributes.screenBrightness;
            }
        } catch (Throwable th) {
        }
        if (this.lastBrightness > KbExtractor.TEMPERATURE) {
            return this.lastBrightness;
        }
        try {
            f = Settings.System.getInt(getContentResolver(), "screen_brightness") / 255.0f;
        } catch (Throwable th2) {
            f = 0.5f;
        }
        this.lastBrightness = clampF(f, 0.02f, 1.0f);
        return this.lastBrightness;
    }

    private void setBrightness(float f) {
        float fClampF = clampF(f, 0.02f, 1.0f);
        this.lastBrightness = fClampF;
        try {
            WindowManager.LayoutParams attributes = getWindow().getAttributes();
            attributes.screenBrightness = fClampF;
            getWindow().setAttributes(attributes);
        } catch (Throwable th) {
        }
    }

    /* JADX INFO: Access modifiers changed from: private */
    public void enterImmersive() {
        try {
            getWindow().addFlags(1024);
            getWindow().getDecorView().setSystemUiVisibility(5894);
        } catch (Throwable th) {
        }
    }

    private static long clampL(long j, long j2, long j3) {
        if (j < j2) {
            return j2;
        }
        return j > j3 ? j3 : j;
    }

    private static int clampI(int i, int i2, int i3) {
        if (i < i2) {
            return i2;
        }
        return i > i3 ? i3 : i;
    }

    private static float clampF(float f, float f2, float f3) {
        if (f < f2) {
            return f2;
        }
        return f > f3 ? f3 : f;
    }

    /* JADX INFO: Access modifiers changed from: private */
    public static String fmt(long j) {
        if (j < 0) {
            j = 0;
        }
        long j2 = j / 1000;
        long j3 = j2 / 3600;
        long j4 = (j2 % 3600) / 60;
        long j5 = j2 % 60;
        return j3 > 0 ? String.format(Locale.ROOT, "%d:%02d:%02d", Long.valueOf(j3), Long.valueOf(j4), Long.valueOf(j5)) : String.format(Locale.ROOT, "%02d:%02d", Long.valueOf(j4), Long.valueOf(j5));
    }

    private static String baseName(String str) {
        int i;
        if (str == null) {
            return "";
        }
        int iMax = Math.max(str.lastIndexOf(47), str.lastIndexOf(92));
        return (iMax < 0 || (i = iMax + 1) >= str.length()) ? str : str.substring(i);
    }

    private static String sizeText(long j) {
        if (j <= 0) {
            return "大小未知";
        }
        if (j >= 1073741824) {
            return String.format(Locale.ROOT, "%.1f GB", Double.valueOf(j / 1.073741824E9d));
        }
        if (j >= 1048576) {
            return String.format(Locale.ROOT, "%.0f MB", Double.valueOf(j / 1048576.0d));
        }
        return String.format(Locale.ROOT, "%.0f KB", Double.valueOf(j / 1024.0d));
    }
}
