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
    /** Media3 的播放意图：play() 置 true、pause() 置 false，flush() 不改。
     *  flush 不改意图是修 AIF seek 卡死的核心：以前 wasPlaying==false 时
     *  原生层把 paused 置 true，之后所有 buffer 被当 preroll 丢掉，永久 BUFFERING。 */
    private volatile boolean playRequested;
    private boolean ended;
    /** 软件管线里还有没写进 AAudio 的 PCM；hasPendingData 必须算上它。 */
    private volatile boolean pipelinePending;
    private boolean released;
    private int preferredDeviceId;
    private float currentVolume = 1.0f;
    private long streamOffsetUs;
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
    /** 只给 describe() 诊断用的当前 handle。 */
    private static volatile long sHandle = 0;

    // ---- 诊断事件环：seek/暂停卡死时能看出「谁在什么时候调了 sink 的哪个方法」----
    private static final java.util.ArrayList<String> sEvents = new java.util.ArrayList<>();
    private static int sEvPlay, sEvPause, sEvFlush, sEvBuf, sEvZero, sEvErr;

    private static void ev(String s) {
        try {
            synchronized (sEvents) {
                if (sEvents.size() >= 60) sEvents.remove(0);
                sEvents.add((SystemClock.elapsedRealtime() % 100000000L) + " "
                        + Thread.currentThread().getName() + " " + s);
            }
        } catch (Throwable ignored) {
        }
    }

    private static String stackBrief() {
        try {
            StackTraceElement[] st = new Throwable().getStackTrace();
            StringBuilder sb = new StringBuilder();
            for (int i = 2; i < st.length && i < 5; i++) {
                sb.append('|').append(st[i].getClassName().substring(
                        st[i].getClassName().lastIndexOf('.') + 1))
                        .append('.').append(st[i].getMethodName());
            }
            return sb.toString();
        } catch (Throwable t) {
            return "";
        }
    }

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
    }

    public static boolean isNativeActive() { return sActive; }
    public static String lastError() { return sError; }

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
                .append(",\"exclusive\":").append(sExclusive);
        // 诊断字段：seek 卡住时能直接看出 AAudio 停在哪个状态。
        try {
            long h = sHandle;
            if (h != 0) {
                sb.append(",\"nativeState\":").append(nativeState(h))
                        .append(",\"nativePaused\":").append(nativeIsPaused(h))
                        .append(",\"framesRead\":").append(nativeFramesRead(h))
                        .append(",\"framesWritten\":").append(nativeFramesWritten(h))
                        .append(",\"pendingFrames\":").append(nativePendingFrames(h))
                        .append(",\"ringFrames\":").append(nativeRingFrames(h))
                        .append(",\"callbackMode\":").append(nativeUsesCallback(h))
                        .append(",\"recoveries\":").append(nativeRecoveries(h));
            }
        } catch (Throwable ignored) {
        }
        try {
            sb.append(",\"evPlay\":").append(sEvPlay)
                    .append(",\"evPause\":").append(sEvPause)
                    .append(",\"evFlush\":").append(sEvFlush)
                    .append(",\"evBuf\":").append(sEvBuf)
                    .append(",\"evZero\":").append(sEvZero)
                    .append(",\"evErr\":").append(sEvErr);
            synchronized (sEvents) {
                sb.append(",\"events\":[");
                for (int i = 0; i < sEvents.size(); i++) {
                    if (i > 0) sb.append(',');
                    sb.append('\"').append(esc(sEvents.get(i))).append('\"');
                }
                sb.append(']');
            }
        } catch (Throwable ignored) {
        }
        sb.append(",\"error\":\"").append(esc(sError)).append("\"}");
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
        return fallback.getFormatSupport(format);
    }

    @Override
    public AudioOffloadSupport getFormatOffloadSupport(Format format) {
        return fallback.getFormatOffloadSupport(format);
    }

    @Override
    public synchronized long getCurrentPositionUs(boolean sourceEnded) {
        if (!nativeActive) return fallback.getCurrentPositionUs(sourceEnded);
        long pos = nativePositionUs(nativeHandle);
        if (pos < 0 || startMediaTimeUs == C.TIME_UNSET) return CURRENT_POSITION_NOT_SET;
        // AAudio 的 framesRead 是“本次 open/seek 后已经播掉的相对帧”，
        // 必须叠加这一段的起始媒体时间；否则 seek 到 1:30 后进度会从 0 重新走。
        return startMediaTimeUs + pos;
    }

    @Override
    public synchronized void configure(Format inputFormat, int specifiedBufferSize, @Nullable int[] outputChannels)
            throws ConfigurationException {
        sFallback = true;
        sActive = false;
        sRate = 0;
        sChannels = 0;
        sEncoding = 0;
        sDevice = "";
        sError = "";
        startMediaTimeUs = C.TIME_UNSET;
        sInputRate = inputFormat == null ? 0 : inputFormat.sampleRate;
        sInputChannels = inputFormat == null ? 0 : inputFormat.channelCount;
        sInputEncoding = inputFormat == null ? 0 : inputFormat.pcmEncoding;
        ended = false;
        released = false;
        pipelinePending = false;
        ev("configure " + (inputFormat == null ? "null" : (inputFormat.sampleRate + "/"
                + inputFormat.channelCount + "/" + inputFormat.pcmEncoding)));
        if (nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
            sHandle = 0;
        }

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
            sHandle = h;
            nativeActive = true;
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
        nativeActive = false;
        sActive = false;
        sFallback = true;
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
        // 只接管 AAudio 能直接稳定写的格式。24/32bit 交给 DefaultAudioSink
        // 共享混音（0.5.24 行为）；强行转 float 会在部分 ROM 上产生噪声/卡死。
        return Util.isEncodingLinearPcm(f.pcmEncoding)
                && (f.pcmEncoding == C.ENCODING_PCM_16BIT || f.pcmEncoding == C.ENCODING_PCM_FLOAT);
    }

    private static int toAaFormat(int encoding) {
        if (encoding == C.ENCODING_PCM_16BIT) return 1; // AAUDIO_FORMAT_PCM_I16
        if (encoding == C.ENCODING_PCM_FLOAT) return 2; // AAUDIO_FORMAT_PCM_FLOAT
        return -1;
    }

    @Override
    public synchronized void play() {
        playRequested = true;
        sEvPlay++;
        ev("play active=" + nativeActive + stackBrief());
        if (nativeActive) {
            nativeStart(nativeHandle);
            AudioSink.Listener l = listener;
            if (l != null) l.onPositionAdvancing(System.currentTimeMillis());
        } else {
            fallback.play();
        }
    }

    @Override
    public void handleDiscontinuity() {
        if (!nativeActive) fallback.handleDiscontinuity();
    }

    @Override
    public synchronized boolean handleBuffer(ByteBuffer buffer, long presentationTimeUs, int encodedAccessUnitCount)
            throws InitializationException, WriteException {
        if (!nativeActive) return fallback.handleBuffer(buffer, presentationTimeUs, encodedAccessUnitCount);
        sEvBuf++;
        if (startMediaTimeUs == C.TIME_UNSET && presentationTimeUs != C.TIME_UNSET) {
            startMediaTimeUs = Math.max(0, presentationTimeUs);
        }
        try {
            int guard = 0;
            while (buffer.hasRemaining() && guard++ < 16) {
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
            if (out == null || !out.hasRemaining()) {
                pipelinePending = false;
                return;
            }
            int start = out.position();
            int remaining = out.remaining();
            int written;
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
                sEvErr++;
                ev("writeErr " + written + " " + nativeLastError());
                throw new WriteException(written, null, true);
            }
            if (written == 0) {
                // 写不进去（流没 start 好/缓冲满）：保留管线里的数据，交给上层重试。
                sEvZero++;
                if (sEvZero <= 3 || sEvZero % 200 == 0) {
                    ev("write0 #" + sEvZero + " state=" + nativeState(nativeHandle)
                            + " paused=" + nativeIsPaused(nativeHandle));
                }
                pipelinePending = true;
                return;
            }
            out.position(start + written);
        }
        pipelinePending = true; // guard 用完仍有剩余，说明确实还没写完
    }

    @Override
    public void playToEndOfStream() throws WriteException {
        if (!nativeActive) { fallback.playToEndOfStream(); return; }
        pipeline.queueEndOfStream();
        drainPipeline(null, 0);
        ended = true;
    }

    @Override
    public boolean isEnded() {
        if (!nativeActive) return fallback.isEnded();
        return ended && !pipeline.getOutput().hasRemaining();
    }

    @Override
    public boolean hasPendingData() {
        if (!nativeActive) return fallback.hasPendingData();
        // 硬件队列里没播完的帧 + 软件管线里还没写出去的 PCM，两者任一都算有数据。
        // 只算硬件帧时，seek 后一旦写不进去 pending 立刻变 0，ExoPlayer 会判定
        // 没有数据可播而停在 BUFFERING。
        return nativePendingFrames(nativeHandle) > 0 || pipelinePending;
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
        int rate = sRate, ch = sChannels, fmt = (sEncoding == C.ENCODING_PCM_FLOAT) ? 2 : 1;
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
        sEvPause++;
        ev("pause active=" + nativeActive + stackBrief());
        if (nativeActive) nativePause(nativeHandle);
        else fallback.pause();
    }

    @Override
    public synchronized void flush() {
        if (nativeActive) {
            sEvFlush++;
            ev("flush intent=" + playRequested + stackBrief());
            nativeFlush(nativeHandle);
            // 缩略/seek 期间 Media3 只 flush 不重新 play()：若播放意图仍是“播”，
            // 这里补一次 start，避免流停在 FLUSHED 后所有写入都被丢掉。
            if (playRequested) nativeStart(nativeHandle);
            try { pipeline.flush(); } catch (Throwable ignored) {}
            pipelinePending = false;
            // seek/flush 后第一帧会带新的 presentationTimeUs，进度基准重新锚定。
            startMediaTimeUs = C.TIME_UNSET;
            ended = false;
        } else {
            fallback.flush();
        }
    }

    @Override
    public synchronized void reset() {
        if (nativeActive && nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
            sHandle = 0;
            nativeActive = false;
        }
        sActive = false;
        startMediaTimeUs = C.TIME_UNSET;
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
            sHandle = 0;
            nativeActive = false;
        }
        sActive = false;
        fallback.release();
    }

    private static native long nativeOpen(int sampleRate, int channels, int format, int deviceId, int bufferFrames);
    private static native void nativeStart(long handle);
    private static native void nativePause(long handle);
    private static native void nativeFlush(long handle);
    private static native void nativeClose(long handle);
    private static native int nativeWrite(long handle, ByteBuffer buffer, int bytes);
    private static native long nativePositionUs(long handle);
    private static native void nativeSetVolume(long handle, float volume);
    private static native int nativeGetSampleRate(long handle);
    private static native int nativeGetChannels(long handle);
    private static native int nativeGetFormat(long handle);
    private static native int nativeGetSharingMode(long handle);
    private static native int nativePendingFrames(long handle);
    private static native int nativeXRunCount(long handle);
    private static native int nativeState(long handle);
    private static native boolean nativeIsPaused(long handle);
    private static native int nativeFramesRead(long handle);
    private static native int nativeFramesWritten(long handle);
    private static native int nativeRingFrames(long handle);
    private static native boolean nativeUsesCallback(long handle);
    private static native int nativeRecoveries(long handle);
    private static native String nativeLastError();
}
