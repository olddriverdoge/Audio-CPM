package com.github.olddriverdoge.audiocpm;

import android.content.Context;
import android.media.AudioDeviceInfo;
import android.os.Build;
import android.os.SystemClock;
import android.util.Log;

import androidx.annotation.Nullable;
import androidx.media3.common.AudioAttributes;
import androidx.media3.common.AuxEffectInfo;
import androidx.media3.common.C;
import androidx.media3.common.Format;
import androidx.media3.common.PlaybackParameters;
import androidx.media3.common.audio.AudioProcessor;
import androidx.media3.common.audio.AudioProcessor.AudioFormat;
import androidx.media3.common.audio.AudioProcessingPipeline;
import androidx.media3.common.util.UnstableApi;
import androidx.media3.common.util.Util;
import androidx.media3.exoplayer.audio.AudioSink;
import androidx.media3.exoplayer.audio.AudioOffloadSupport;
import androidx.media3.exoplayer.audio.DefaultAudioSink;

import com.google.common.collect.ImmutableList;

import java.nio.ByteBuffer;
import java.util.Arrays;

/**
 * AAudio 独占输出优先，失败自动回退到 DefaultAudioSink（共享混音）。
 *
 * 说明：AAudio 只接管“最终 PCM 写入”，ExoPlayer 仍负责解封装/解码；频谱与 EQ
 * 在进入 AAudio 前通过 Media3 AudioProcessingPipeline 处理，链路和旧版一致。
 */
@UnstableApi
public final class AaudioAudioSink implements AudioSink {
    private static final String TAG = "Audio-CPM/AAudio";

    private final DefaultAudioSink fallback;
    private final AudioProcessor[] processors;
    private AudioProcessingPipeline pipeline;
    private volatile AudioSink.Listener listener;

    private long nativeHandle;
    private boolean nativeActive;
    private boolean ended;
    private boolean released;
    /** 播放意图：play() 置真，pause()/reset() 置假；flush 不改。native 侧用它决定是否拉起流。 */
    private volatile boolean playRequested;
    private int preferredDeviceId;
    private float currentVolume = 1.0f;
    private long streamOffsetUs;
    /** 最近一次 configure 的输入格式；AAudio 流卡死重开失败时用它切回共享混音。 */
    private Format lastInputFormat;
    /** 当前 seek/起播之后第一帧的媒体时间；进度必须从这里加，不能固定从 0 加。 */
    private long startMediaTimeUs = C.TIME_UNSET;
    /** 非 direct 的管线输出复制到这一块，反复使用，避免每个音频 buffer 都 allocateDirect。 */
    private ByteBuffer directScratch = ByteBuffer.allocateDirect(0);
    private PlaybackParameters playbackParameters = PlaybackParameters.DEFAULT;
    private boolean skipSilence;
    private AudioAttributes audioAttributes;

    // 给「音频输出」面板读的只读状态
    private static volatile boolean sActive;
    private static volatile boolean sFallback;
    private static volatile String sError = "";
    private static volatile int sRate;
    private static volatile int sChannels;
    private static volatile int sEncoding;
    private static volatile String sDevice = "";
    private static volatile boolean sExclusive = false;
    private static volatile int sInputRate;
    private static volatile int sInputChannels;
    private static volatile int sInputEncoding;
    /** 24bit AAudio 探测结果缓存：key = sampleRate x channels。 */
    private static final java.util.concurrent.ConcurrentHashMap<String, Boolean> s24Probe =
            new java.util.concurrent.ConcurrentHashMap<>();
    /** seek 目标（微秒）：flush 后到第一帧 PCM 之前，位置基准先用它，避免进度条回弹。 */
    private static volatile long sPendingSeekUs = C.TIME_UNSET;
    // 诊断快照：只在 sink 锁内更新，describe() 直接读，避免主线程去碰 native handle。
    private static volatile int sDbgState = -1;
    private static volatile int sDbgPendingFrames;
    private static volatile long sDbgFramesRead = -1;
    private static volatile long sDbgFramesWritten = -1;
    private static volatile boolean sDbgPlayRequested;
    private static volatile int sDbgLastFlushState = -1;
    private static volatile int sDbgReopenCount;
    private static volatile long sDbgZeroWrites;
    private static volatile long sDbgWriteCalls;
    /** 连续写 0 且流停在 PAUSING/FLUSHING 的起点；超过 300ms 就重开。 */
    private long stuckSinceMs;

    static {
        if (Build.VERSION.SDK_INT >= 26) {
            try {
                System.loadLibrary("ac2aaudio");
                sFallback = false;
            } catch (Throwable t) {
                sError = "load libac2aaudio: " + t;
                Log.w(TAG, "AAudio native library load failed", t);
            }
        } else {
            sError = "Android < 8.0（无 AAudio）";
        }
    }

    public AaudioAudioSink(Context context, DefaultAudioSink fallback, AudioProcessor[] processors) {
        this.fallback = fallback;
        this.processors = processors == null ? new AudioProcessor[0] : processors.clone();
        this.pipeline = newPipeline();
    }

    private AudioProcessingPipeline newPipeline() {
        ImmutableList.Builder<AudioProcessor> b = ImmutableList.builder();
        for (AudioProcessor p : processors) b.add(p);
        // 不把 Sonic 放进 AAudio 管线：Sonic 在部分输入上会先缓存一段数据，
        // 叠加 native blocking write 后容易出现“显示播放但没声音”。
        // 变速/变调请求直接回退 DefaultAudioSink，由它处理。
        return new AudioProcessingPipeline(b.build());
    }

    /** 播放错误后复位只读状态，避免「音频输出」面板继续显示上一首的采样率/独占标记。 */
    public static void resetStatus() {
        sActive = false;
        sFallback = true;
        sRate = 0;
        sChannels = 0;
        sEncoding = 0;
        sDevice = "";
        sExclusive = false;
        sError = "";
        sInputRate = 0;
        sInputChannels = 0;
        sInputEncoding = 0;
        s24Probe.clear();
    }

    public static boolean isNativeActive() { return sActive; }
    public static String lastError() { return sError; }

    /** 拖动进度条时由桥层设置；flush 后到第一帧 PCM 之前用它作为显示位置。 */
    public static void setPendingSeekMs(int ms) {
        sPendingSeekUs = Math.max(0, ms) * 1000L;
    }

    /** 切歌/新起播时清掉上一首的 seek 目标；seek 触发的 reconfigure 不能清。 */
    public static void clearPendingSeek() {
        sPendingSeekUs = C.TIME_UNSET;
    }

    public static boolean isActive() { return sActive; }
    public static boolean isExclusive() { return sExclusive; }
    public static int getSampleRate() { return sRate; }
    public static int getChannels() { return sChannels; }
    public static int getEncoding() { return sEncoding; }

    public static String describe() {
        StringBuilder sb = new StringBuilder("{\"active\":").append(sActive)
                .append(",\"fallback\":").append(sFallback)
                .append(",\"sampleRate\":").append(Math.max(0, sRate))
                .append(",\"channels\":").append(Math.max(0, sChannels))
                .append(",\"encoding\":").append(sEncoding)
                .append(",\"device\":\"").append(esc(sDevice))
                .append("\",\"inputSampleRate\":").append(sInputRate)
                .append(",\"inputChannels\":").append(sInputChannels)
                .append(",\"inputEncoding\":").append(sInputEncoding)
                .append(",\"exclusive\":").append(sExclusive)
                .append(",\"error\":\"").append(esc(sError)).append("\"")
                .append(",\"nativeState\":").append(sDbgState)
                .append(",\"pendingFrames\":").append(sDbgPendingFrames)
                .append(",\"framesRead\":").append(sDbgFramesRead)
                .append(",\"framesWritten\":").append(sDbgFramesWritten)
                .append(",\"playRequested\":").append(sDbgPlayRequested)
                .append(",\"lastFlushState\":").append(sDbgLastFlushState)
                .append(",\"reopenCount\":").append(sDbgReopenCount)
                .append(",\"writeCalls\":").append(sDbgWriteCalls)
                .append(",\"zeroWrites\":").append(sDbgZeroWrites)
                .append("}");
        return sb.toString();
    }

    private static String esc(String s) {
        return s == null ? "" : s.replace("\\", "\\\\").replace("\"", "\\\"")
                .replace("\n", " ").replace("\r", " ");
    }

    @Override
    public void setListener(AudioSink.Listener listener) {
        this.listener = listener;
        fallback.setListener(listener);
    }

    @Override
    public void setPlayerId(@Nullable androidx.media3.exoplayer.analytics.PlayerId playerId) {
        fallback.setPlayerId(playerId);
    }

    @Override
    public void setClock(androidx.media3.common.util.Clock clock) {
        fallback.setClock(clock);
    }

    @Override
    public boolean supportsFormat(Format format) {
        // 不能无脑返回 true：ExoPlayer 会据此判定“可以直通”，把 FLAC/MP3 等
        // 编码帧直接交给 AudioSink，触发 Unable to configure passthrough。
        // 这里必须沿用 DefaultAudioSink 的判断，让 MediaCodec 正常解码成 PCM。
        return fallback.supportsFormat(format);
    }

    @Override
    public int getFormatSupport(Format format) {
        // 24bit 源默认会被 MediaCodecAudioRenderer 降成 16bit 再交给 sink。
        // 只有这里明确返回 FORMAT_HANDLED，解码器才会保持 24bit 输出。
        // 先探测设备能否真的开 AAudio I24 流，探测失败就交回 fallback 判断，
        // 避免“声明支持、configure 时才失败”导致整首播不出来。
        if (format != null && format.pcmEncoding == C.ENCODING_PCM_24BIT
                && Build.VERSION.SDK_INT >= 31
                && format.sampleRate > 0 && format.channelCount > 0 && format.channelCount <= 2
                && probe24(format.sampleRate, format.channelCount)) {
            // Media3 1.5.1 的常量名是 SINK_FORMAT_SUPPORTED_DIRECTLY（旧版叫 FORMAT_HANDLED）。
            // 只有 DIRECTLY 才会让 MediaCodecAudioRenderer 保持 24bit 解码输出。
            return AudioSink.SINK_FORMAT_SUPPORTED_DIRECTLY;
        }
        return fallback.getFormatSupport(format);
    }

    @Override
    public AudioOffloadSupport getFormatOffloadSupport(Format format) {
        return fallback.getFormatOffloadSupport(format);
    }

    @Override
    public synchronized long getCurrentPositionUs(boolean sourceEnded) {
        if (!nativeActive) return fallback.getCurrentPositionUs(sourceEnded);
        sDbgFramesRead = nativeGetFramesRead(nativeHandle);
        sDbgFramesWritten = nativeGetFramesWritten(nativeHandle);
        sDbgPlayRequested = nativeIsPlayRequested(nativeHandle);
        sDbgState = nativeGetState(nativeHandle);
        if (sPendingSeekUs != C.TIME_UNSET && startMediaTimeUs == C.TIME_UNSET) {
            // 这一段的 framesRead 还停在旧位置（configure 复用流时尤其明显），
            // 不能叠加，只报拖动目标；第一帧 PCM 到达后会 nativeResetPosition。
            return sPendingSeekUs;
        }
        long pos = nativePositionUs(nativeHandle);
        if (pos < 0 || startMediaTimeUs == C.TIME_UNSET) return CURRENT_POSITION_NOT_SET;
        // AAudio 的 framesRead 是“本次 seek 后已经播掉的相对帧”，
        // 必须叠加这一段的起始媒体时间；否则 seek 到 1:30 后进度会从 0 重新走。
        return startMediaTimeUs + pos;
    }

    @Override
    public synchronized void configure(Format inputFormat, int specifiedBufferSize, @Nullable int[] outputChannels)
            throws ConfigurationException {
        sFallback = true;
        sActive = false;
        sError = "";
        startMediaTimeUs = C.TIME_UNSET;
        // 保留 sPendingSeekUs：PCM 的 seek 可能触发 MediaCodec 重新 configure，
        // 这里不能把拖动目标清掉；切歌由 playResolved/setQueueResolved 显式 clear。
        sInputRate = inputFormat == null ? 0 : inputFormat.sampleRate;
        sInputChannels = inputFormat == null ? 0 : inputFormat.channelCount;
        sInputEncoding = inputFormat == null ? 0 : inputFormat.pcmEncoding;
        lastInputFormat = inputFormat;
        ended = false;
        released = false;

        // 变速/变调交给 DefaultAudioSink 的 Sonic，不在 AAudio 管线里做。
        if (playbackParameters.speed != 1.0f || playbackParameters.pitch != 1.0f) {
            configureFallback(inputFormat, specifiedBufferSize, outputChannels);
            return;
        }
        // 自定义 channel map 走默认 sink，避免 AAudio 写入声道错位。
        if (outputChannels != null && !isIdentityMap(outputChannels, inputFormat.channelCount)) {
            configureFallback(inputFormat, specifiedBufferSize, outputChannels);
            sError = "channel map 非直通";
            return;
        }

        if (!nativeUsable(inputFormat)) {
            configureFallback(inputFormat, specifiedBufferSize, outputChannels);
            return;
        }

        try {
            AudioFormat in = new AudioFormat(inputFormat);
            AudioFormat out = pipeline.configure(in);
            pipeline.flush();
            if (!pipeline.isOperational()) {
                throw new IllegalStateException("AudioProcessingPipeline 未激活");
            }
            if (out.sampleRate <= 0 || out.channelCount <= 0) {
                throw new IllegalStateException("无效输出格式: " + out);
            }
            int aaFormat = toAaFormat(out.encoding);
            if (aaFormat < 0) {
                throw new IllegalStateException("AAudio 不支持编码: " + out.encoding);
            }
            // PCM(WAV) 的 MediaCodec 在 seek 后更容易重新 configure；如果输出格式
            // 没变，就复用当前 AAudio 流。每次 nativeClose/nativeOpen 会多 100~500ms，
            // 而且独占流重开期间频谱/声谱管线也会停住，表现就是 PCM seek 比 FLAC 慢很多。
            if (nativeActive && nativeHandle != 0
                    && sRate == out.sampleRate
                    && sChannels == out.channelCount
                    && sEncoding == out.encoding) {
                // 复用流也必须把硬件里上一段的音频丢掉，否则 seek 后会先响旧位置。
                int fst = nativeFlush(nativeHandle);
                sDbgLastFlushState = fst;
                pipeline.flush();
                if (fst == 5 || fst == 7) {
                    Log.w(TAG, "configure reuse: stuck state=" + fst + ", reopen");
                    reopenNativeStream();
                } else if (nativeActive && nativeHandle != 0) {
                    nativeResetPosition(nativeHandle);
                }
                startMediaTimeUs = C.TIME_UNSET;
                sActive = true;
                sFallback = false;
                Log.i(TAG, "AAudio reuse " + sRate + "Hz/" + sChannels + "ch/fmt=" + sEncoding);
                return;
            }
            if (nativeHandle != 0) {
                nativeClose(nativeHandle);
                nativeHandle = 0;
            }
            long h = nativeOpen(out.sampleRate, out.channelCount, aaFormat, preferredDeviceId, 0);
            if (h == 0) {
                throw new IllegalStateException("AAudio open 失败: " + nativeLastError());
            }
            int actualRate = nativeGetSampleRate(h);
            int actualCh = nativeGetChannels(h);
            int actualFmt = nativeGetFormat(h);
            int sharing = nativeGetSharingMode(h);
            if (actualRate != out.sampleRate || actualCh != out.channelCount
                    || actualFmt != aaFormat) {
                nativeClose(h);
                throw new IllegalStateException("AAudio 实际参数不匹配: "
                        + actualRate + "/" + actualCh + "/" + actualFmt
                        + " 需要 " + out.sampleRate + "/" + out.channelCount + "/" + aaFormat);
            }
            nativeHandle = h;
            nativeActive = true;
            nativeSetPlayRequested(h, playRequested);
            sActive = true;
            sFallback = false;
            sRate = actualRate;
            sChannels = actualCh;
            sEncoding = out.encoding;
            sExclusive = (sharing == 1);
            sDevice = sExclusive ? "AAudio exclusive" : "AAudio shared";
            sError = "";
            nativeSetVolume(h, 1.0f); // 由 Media3 setVolume 覆盖
            Log.i(TAG, "AAudio opened " + actualRate + "Hz/" + actualCh + "ch/fmt=" + actualFmt
                    + " sharing=" + sharing);
            return;
        } catch (Throwable t) {
            try { pipeline.reset(); } catch (Throwable ignored) {}
            pipeline = newPipeline();
            sError = String.valueOf(t.getMessage() == null ? t : t.getMessage());
            Log.w(TAG, "AAudio exclusive unavailable, fallback to shared mix: " + sError, t);
            configureFallback(inputFormat, specifiedBufferSize, outputChannels);
        }
    }

    private void configureFallback(Format inputFormat, int specifiedBufferSize, @Nullable int[] outputChannels)
            throws ConfigurationException {
        if (nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
        }
        nativeActive = false;
        sActive = false;
        sFallback = true;
        sRate = 0;
        sChannels = 0;
        sEncoding = 0;
        sDevice = "";
        fallback.configure(inputFormat, specifiedBufferSize, outputChannels);
    }

    private static boolean isIdentityMap(int[] map, int channels) {
        if (map == null) return true;
        if (map.length != channels) return false;
        for (int i = 0; i < map.length; i++) if (map[i] != i) return false;
        return true;
    }

    private static boolean nativeUsable(Format f) {
        if (Build.VERSION.SDK_INT < 26) return false;
        if (f == null) return false;
        if (f.sampleRate <= 0 || f.channelCount <= 0) return false;
        if (f.channelCount > 2) return false;
        if (!Util.isEncodingLinearPcm(f.pcmEncoding)) return false;
        if (f.pcmEncoding == C.ENCODING_PCM_24BIT) {
            // AAudio 的 I24_PACKED 从 API 31 才有；低版本仍交回 DefaultAudioSink。
            // 不再走 0.5.25 的 24bit→float 转换，那个实现在部分 ROM 上会破音/卡死。
            return Build.VERSION.SDK_INT >= 31;
        }
        // 16bit / float 继续由 AAudio 直接写；32bit 暂不接管。
        return f.pcmEncoding == C.ENCODING_PCM_16BIT || f.pcmEncoding == C.ENCODING_PCM_FLOAT;
    }

    /**
     * 探测设备能否真正打开 24bit AAudio 流。AAudio 的 I24_PACKED 需要 API 31+，
     * 且部分 ROM 会静默改成 FLOAT/I16；nativeOpen 里的实际格式校验会拦住这种设备。
     */
    private boolean probe24(int sampleRate, int channelCount) {
        String key = sampleRate + "x" + channelCount;
        Boolean cached = s24Probe.get(key);
        if (cached != null) return cached;
        synchronized (s24Probe) {
            cached = s24Probe.get(key);
            if (cached != null) return cached;
            boolean ok = false;
            try {
                long h = nativeOpen(sampleRate, channelCount, 3, 0, 0);
                if (h != 0) {
                    ok = nativeGetFormat(h) == 3;
                    nativeClose(h);
                }
            } catch (Throwable t) {
                Log.w(TAG, "probe 24bit failed", t);
            }
            // 正在播其他曲目时独占流被占用，探测失败不代表设备不支持；
            // 这种情况不缓存，等当前流关闭后再探测。
            if (ok || !nativeActive) s24Probe.put(key, ok);
            Log.i(TAG, "probe 24bit " + key + " -> " + ok + " (active=" + nativeActive + ")");
            return ok;
        }
    }

    private static int toAaFormat(int encoding) {
        if (encoding == C.ENCODING_PCM_16BIT) return 1; // AAUDIO_FORMAT_PCM_I16
        if (encoding == C.ENCODING_PCM_FLOAT) return 2; // AAUDIO_FORMAT_PCM_FLOAT
        if (encoding == C.ENCODING_PCM_24BIT) return 3; // AAUDIO_FORMAT_PCM_I24_PACKED (API 31+)
        return -1;
    }

    @Override
    public synchronized void play() {
        playRequested = true;
        if (nativeActive) {
            // 上一次 pause 若卡在 PAUSING，nativeStart 拉不起来；先重开再 start。
            int st = nativeGetState(nativeHandle);
            if (st == 5 || st == 7) {
                Log.w(TAG, "play: stream stuck state=" + st + ", reopen");
                reopenNativeStream();
            }
            nativeStart(nativeHandle);
            AudioSink.Listener l = listener;
            if (l != null) l.onPositionAdvancing(System.currentTimeMillis());
        } else {
            fallback.play();
        }
    }

    @Override
    public void handleDiscontinuity() {
        if (!nativeActive) { fallback.handleDiscontinuity(); return; }
        // seek 或时间戳跳变后，下一帧 PCM 会带新的 presentationTimeUs；
        // 先清掉上一段的基准，避免继续用旧 startMediaTimeUs 算位置。
        startMediaTimeUs = C.TIME_UNSET;
    }

    @Override
    public synchronized boolean handleBuffer(ByteBuffer buffer, long presentationTimeUs, int encodedAccessUnitCount)
            throws InitializationException, WriteException {
        if (!nativeActive) return fallback.handleBuffer(buffer, presentationTimeUs, encodedAccessUnitCount);
        if (startMediaTimeUs == C.TIME_UNSET && presentationTimeUs != C.TIME_UNSET) {
            nativeResetPosition(nativeHandle);
            startMediaTimeUs = Math.max(0, presentationTimeUs);
            sPendingSeekUs = C.TIME_UNSET;
        }
        try {
            int guard = 0;
            while (buffer.hasRemaining() && guard++ < 16) {
                // 先把管线里已有的输出写掉。非阻塞写返回 0 是背压，不是“写成功”；
                // 这时不能再吞新数据，返回 false 让 Media3 用同一块 buffer 重试。
                ByteBuffer pending = pipeline.getOutput();
                if (pending != null && pending.hasRemaining()) {
                    int beforeOut = pending.remaining();
                    drainPipeline(buffer, presentationTimeUs);
                    pending = pipeline.getOutput();
                    if (pending != null && pending.hasRemaining()
                            && pending.remaining() == beforeOut) {
                        return false;
                    }
                }
                int before = buffer.position();
                pipeline.queueInput(buffer);
                drainPipeline(buffer, presentationTimeUs);
                if (buffer.position() == before) {
                    ByteBuffer out = pipeline.getOutput();
                    if (!out.hasRemaining()) break;
                }
            }
            return !buffer.hasRemaining();
        } catch (WriteException e) {
            throw e;
        } catch (Throwable t) {
            throw new WriteException(-999, null, true);
        }
    }

    private void drainPipeline(ByteBuffer input, long presentationTimeUs) throws WriteException {
        int guard = 0;
        while (guard++ < 64) {
            ByteBuffer out = pipeline.getOutput();
            if (out == null || !out.hasRemaining()) return;
            int start = out.position();
            int remaining = out.remaining();
            int written;
            sDbgWriteCalls++;
            if (out.isDirect()) {
                written = nativeWrite(nativeHandle, out, remaining);
            } else {
                if (directScratch.capacity() < remaining) {
                    directScratch = ByteBuffer.allocateDirect(remaining);
                }
                directScratch.clear();
                directScratch.put(out.duplicate());
                directScratch.flip();
                written = nativeWrite(nativeHandle, directScratch, remaining);
            }
            if (written < 0) {
                throw new WriteException(written, null, true);
            }
            if (written == 0) {
                sDbgZeroWrites++;
                // 写 0 且流停在 PAUSING/FLUSHING 超过 300ms：这是 ROM 的 pause/flush 没落定。
                // 关流重开一次，避免整首永久 BUFFERING；正常过渡态不会超过 300ms。
                if (playRequested && nativeActive) {
                    int st = nativeGetState(nativeHandle);
                    if (st == 5 || st == 7) {
                        long now = SystemClock.elapsedRealtime();
                        if (stuckSinceMs == 0) {
                            stuckSinceMs = now;
                        } else if (now - stuckSinceMs > 300) {
                            Log.w(TAG, "write stuck state=" + st + " "
                                    + (now - stuckSinceMs) + "ms, reopen");
                            reopenNativeStream();
                            stuckSinceMs = 0;
                        }
                    } else if (st == 3) {
                        // STARTING 正常几十毫秒；超过 800ms 说明这条 ROM 的 start 也没落定。
                        long now = SystemClock.elapsedRealtime();
                        if (stuckSinceMs == 0) {
                            stuckSinceMs = now;
                        } else if (now - stuckSinceMs > 800) {
                            Log.w(TAG, "start stuck " + (now - stuckSinceMs) + "ms, reopen");
                            reopenNativeStream();
                            stuckSinceMs = 0;
                        }
                    } else {
                        stuckSinceMs = 0;
                    }
                }
                // 非阻塞写返回 0 是正常背压；保留 buffer，交给上层下次重试。
                return;
            }
            stuckSinceMs = 0;
            out.position(start + written);
        }
    }

    @Override
    public synchronized void playToEndOfStream() throws WriteException {
        if (!nativeActive) { fallback.playToEndOfStream(); return; }
        pipeline.queueEndOfStream();
        // 非阻塞写不可能一次把最后几十毫秒全部塞进硬件；在收尾处做有界重试。
        // 这里只在“流结束”发生一次，阻塞上限 500ms，不会影响 seek。
        long deadline = SystemClock.elapsedRealtime() + 500;
        while (true) {
            drainPipeline(null, 0);
            if (!pipeline.getOutput().hasRemaining()) break;
            if (SystemClock.elapsedRealtime() >= deadline) break;
            SystemClock.sleep(5);
        }
        ended = true;
    }

    @Override
    public synchronized boolean isEnded() {
        if (!nativeActive) return fallback.isEnded();
        if (!ended || pipeline.getOutput().hasRemaining()) return false;
        // 最后一块 PCM 还在硬件缓冲里时，不能提前宣告结束。
        return nativePendingFrames(nativeHandle) <= 0;
    }

    @Override
    public synchronized boolean hasPendingData() {
        if (!nativeActive || nativeHandle == 0) return false;
        int pending = nativePendingFrames(nativeHandle);
        sDbgPendingFrames = pending;
        sDbgState = nativeGetState(nativeHandle);
        // 硬件里还没播完的帧，或软件管线里还没写出去的 PCM，都算 pending。
        // 只看 hardware pending 会在“流没起来、管线已积压”时误报空，Media3 会停止送数。
        ByteBuffer out = pipeline.getOutput();
        return pending > 0 || (out != null && out.hasRemaining());
    }

    @Override
    public void setPlaybackParameters(PlaybackParameters playbackParameters) {
        this.playbackParameters = playbackParameters;
        fallback.setPlaybackParameters(playbackParameters);
    }

    @Override
    public PlaybackParameters getPlaybackParameters() {
        return playbackParameters;
    }

    @Override
    public void setSkipSilenceEnabled(boolean skipSilenceEnabled) {
        this.skipSilence = skipSilenceEnabled;
        fallback.setSkipSilenceEnabled(skipSilenceEnabled);
    }

    @Override
    public boolean getSkipSilenceEnabled() { return skipSilence; }

    @Override
    public void setAudioAttributes(AudioAttributes audioAttributes) {
        this.audioAttributes = audioAttributes;
        fallback.setAudioAttributes(audioAttributes);
    }

    @Override
    public @Nullable AudioAttributes getAudioAttributes() { return audioAttributes; }

    @Override
    public void setAudioSessionId(int audioSessionId) {
        fallback.setAudioSessionId(audioSessionId);
    }

    @Override
    public void setAuxEffectInfo(AuxEffectInfo auxEffectInfo) {
        fallback.setAuxEffectInfo(auxEffectInfo);
    }

    @Override
    public synchronized void setPreferredDevice(@Nullable AudioDeviceInfo audioDeviceInfo) {
        int id = audioDeviceInfo == null ? 0 : audioDeviceInfo.getId();
        fallback.setPreferredDevice(audioDeviceInfo);
        int old = preferredDeviceId;
        preferredDeviceId = id;
        if (!nativeActive || nativeHandle == 0 || id == old) return;
        // AAudio 的设备只能在 open 时指定，已经开着的流不会跟着 ExoPlayer 的
        // preferredDevice 走，所以这里用同格式开一条新流再交换。先开新的、
        // 成功了才关旧的，失败时旧流继续播，不会把正在播的歌打断。
        long oldHandle = nativeHandle;
        int rate = sRate, ch = sChannels;
        int fmt = toAaFormat(sEncoding);
        if (fmt < 0) fmt = 1;
        try {
            long nh = nativeOpen(rate, ch, fmt, id, 0);
            if (nh == 0) {
                sError = "AAudio device open failed: " + nativeLastError();
                return;
            }
            int ar = nativeGetSampleRate(nh);
            int ac = nativeGetChannels(nh);
            int af = nativeGetFormat(nh);
            if (ar != rate || ac != ch || af != fmt) {
                nativeClose(nh);
                sError = "AAudio device mismatch: " + ar + "/" + ac + "/" + af;
                return;
            }
            nativeHandle = nh;
            nativeActive = true;
            nativeSetPlayRequested(nh, playRequested);
            if (playRequested) nativeStart(nh);
            nativeSetVolume(nh, currentVolume);
            sRate = ar;
            sChannels = ac;
            sExclusive = nativeGetSharingMode(nh) == 1;
            sDevice = sExclusive ? "AAudio exclusive" : "AAudio shared";
            sError = "";
            nativeClose(oldHandle);
            Log.i(TAG, "AAudio device switched to " + id + " " + ar + "Hz/" + ac + "ch");
        } catch (Throwable t) {
            sError = String.valueOf(t);
            Log.w(TAG, "AAudio device switch failed", t);
        }
    }

    @Override
    public void setOutputStreamOffsetUs(long outputStreamOffsetUs) {
        this.streamOffsetUs = outputStreamOffsetUs;
        fallback.setOutputStreamOffsetUs(outputStreamOffsetUs);
    }

    @Override
    public void enableTunnelingV21() { fallback.enableTunnelingV21(); }

    @Override
    public void disableTunneling() { fallback.disableTunneling(); }

    @Override
    public void setOffloadMode(int offloadMode) { fallback.setOffloadMode(offloadMode); }

    @Override
    public void setOffloadDelayPadding(int delayInFrames, int paddingInFrames) {
        fallback.setOffloadDelayPadding(delayInFrames, paddingInFrames);
    }

    @Override
    public void setVolume(float volume) {
        currentVolume = Math.max(0f, Math.min(1f, volume));
        if (nativeActive) nativeSetVolume(nativeHandle, currentVolume);
        fallback.setVolume(volume);
    }

    @Override
    public synchronized void pause() {
        playRequested = false;
        if (nativeActive) nativePause(nativeHandle);
        else fallback.pause();
    }

    @Override
    public synchronized void flush() {
        if (nativeActive) {
            int st = nativeFlush(nativeHandle);
            sDbgLastFlushState = st;
            // 5=PAUSING、7=FLUSHING：这个 ROM 的 pause/flush 没落定。
            // 不重开的话 nativeWrite 会一直返回 0，整首都不会出声。
            if (st == 5 || st == 7) {
                Log.w(TAG, "flush stuck state=" + st + ", reopen native stream");
                reopenNativeStream();
            }
            try { pipeline.flush(); } catch (Throwable ignored) {}
            // seek/flush 后第一帧会带新的 presentationTimeUs，进度基准重新锚定。
            startMediaTimeUs = C.TIME_UNSET;
            ended = false;
        } else {
            fallback.flush();
        }
    }

    /**
     * nativeFlush 卡在 PAUSING/FLUSHING 时唯一的可靠出路：关掉独占流重开。
     * 沿用原流的输出参数，不改 AIF 继续走 AAudio 独占的选择。
     */
    private void reopenNativeStream() {
        sDbgReopenCount++;
        stuckSinceMs = 0;
        if (nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
        }
        nativeActive = false;
        int aaFormat = toAaFormat(sEncoding);
        if (sRate <= 0 || sChannels <= 0 || aaFormat < 0) return;
        try {
            long h = nativeOpen(sRate, sChannels, aaFormat, preferredDeviceId, 0);
            if (h != 0) {
                nativeHandle = h;
                nativeActive = true;
                nativeSetPlayRequested(h, playRequested);
                nativeSetVolume(h, currentVolume);
                sExclusive = nativeGetSharingMode(h) == 1;
                sDevice = sExclusive ? "AAudio exclusive" : "AAudio shared";
                sError = "";
                Log.i(TAG, "AAudio reopened " + sRate + "Hz/" + sChannels + "ch/fmt=" + aaFormat);
                return;
            }
            sError = "重开 AAudio 失败: " + nativeLastError();
        } catch (Throwable t) {
            sError = String.valueOf(t);
        }
        // 只有独占流重开失败才回退共享混音；能开独占时不会走到这里。
        if (lastInputFormat != null) {
            try {
                configureFallback(lastInputFormat, 0, null);
            } catch (Throwable t) {
                Log.w(TAG, "reopen fallback failed", t);
            }
        }
    }

    @Override
    public synchronized void reset() {
        if (nativeActive && nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
            nativeActive = false;
        }
        sActive = false;
        playRequested = false;
        startMediaTimeUs = C.TIME_UNSET;
        sPendingSeekUs = C.TIME_UNSET;
        try { pipeline.reset(); } catch (Throwable ignored) {}
        pipeline = newPipeline();
        ended = false;
        fallback.reset();
    }

    @Override
    public synchronized void release() {
        if (released) return;
        released = true;
        if (nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
            nativeActive = false;
        }
        sActive = false;
        playRequested = false;
        fallback.release();
    }

    private static native long nativeOpen(int sampleRate, int channels, int format, int deviceId, int bufferFrames);
    private static native void nativeSetPlayRequested(long handle, boolean requested);
    private static native void nativeStart(long handle);
    private static native void nativePause(long handle);
    private static native int nativeFlush(long handle);
    private static native void nativeClose(long handle);
    private static native int nativeWrite(long handle, ByteBuffer buffer, int bytes);
    private static native long nativePositionUs(long handle);
    private static native void nativeResetPosition(long handle);
    private static native void nativeSetVolume(long handle, float volume);
    private static native int nativeGetSampleRate(long handle);
    private static native int nativeGetChannels(long handle);
    private static native int nativeGetFormat(long handle);
    private static native int nativeGetSharingMode(long handle);
    private static native int nativePendingFrames(long handle);
    private static native int nativeXRunCount(long handle);
    private static native int nativeGetState(long handle);
    private static native long nativeGetFramesRead(long handle);
    private static native long nativeGetFramesWritten(long handle);
    private static native boolean nativeIsPlayRequested(long handle);
    private static native String nativeLastError();
}
