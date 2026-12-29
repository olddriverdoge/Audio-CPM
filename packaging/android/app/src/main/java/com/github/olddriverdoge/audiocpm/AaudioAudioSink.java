package com.github.olddriverdoge.audiocpm;

import android.content.Context;
import android.media.AudioDeviceInfo;
import android.os.Build;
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
    private boolean eosQueued;
    private long lastReturnedPositionUs = C.TIME_UNSET;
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
    private boolean positionAdvancingSent;
    /**
     * Media3 AudioSink 契约里的「播放意图」（与 DefaultAudioSink.playing 同义）：
     * play() 置 true，pause()/reset() 置 false，flush()/configure() 不改。
     * 歌单自动下一首时渲染器保持 STATE_STARTED，不会再调 play()；
     * 若此时解码器格式变化触发 configure() 重开 AAudio 流，必须凭这个意图自己把新流启动，
     * 否则硬件流停在 OPEN 态：写入被背压卡死、位置永远停在曲目开头（真机表现为下一首卡在 0–2s 反复重试）。
     */
    private boolean playing;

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
    /** 当前活动的 sink（一个进程只有一个播放输出），供频谱桥读输出端计量。 */
    private static volatile AaudioAudioSink sCurrent;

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

    /** 输出端计量：[rms, peak, bass, mid, high]；未走 AAudio 时返回 null。 */
    public static float[] meter() {
        AaudioAudioSink s = sCurrent;
        if (s == null) return null;
        long h = s.nativeHandle;
        if (h == 0 || !s.nativeActive) return null;
        float[] out = new float[5];
        try {
            nativeMeter(h, out);
        } catch (Throwable t) {
            return null;
        }
        return out;
    }

    /** 已写入 AAudio 的帧数；单调递增说明输出端真在跑（可用来判断数据是否推进）。 */
    public static long meterFrames() {
        AaudioAudioSink s = sCurrent;
        if (s == null || s.nativeHandle == 0 || !s.nativeActive) return -1;
        try { return nativeMeterFrames(s.nativeHandle); } catch (Throwable t) { return -1; }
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
                .append(",\"exclusive\":").append(sExclusive)
                .append(",\"error\":\"").append(esc(sError)).append("\"}");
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
        if (nativeHandle == 0 || startMediaTimeUs == C.TIME_UNSET) return CURRENT_POSITION_NOT_SET;
        // 与 DefaultAudioSink 同一契约：
        // 1) 位置 = 本段起始媒体时间 + 本段内硬件已消费帧对应的时长（baseFrames 每次换段都会重新锚定）；
        // 2) 位置绝不能超过已写入 AAudio 的数据对应的媒体时长（避免硬件预读把进度推到未播放区域）；
        // 3) sourceEnded=true 时对齐到本段已写入音频末尾，让 ExoPlayer 完成 finishedRendering 判停并切下一首。
        long posRel = nativePositionUs(nativeHandle);
        if (posRel < 0) posRel = 0;
        long writtenFrames = nativeWrittenSinceAnchor(nativeHandle);
        long rate = Math.max(1, sRate);
        long writtenUs = writtenFrames < 0 ? 0 : (writtenFrames * 1000000L / rate);
        long segEndUs = startMediaTimeUs + writtenUs;
        long posUs = startMediaTimeUs + posRel;
        if (posUs > segEndUs) posUs = segEndUs;
        if (sourceEnded && eosQueued && ended) {
            posUs = segEndUs;
        }
        if (lastReturnedPositionUs != C.TIME_UNSET && posUs < lastReturnedPositionUs) {
            posUs = lastReturnedPositionUs;
        }
        lastReturnedPositionUs = posUs;
        return posUs;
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
        eosQueued = false;
        lastReturnedPositionUs = C.TIME_UNSET;
        released = false;
        if (nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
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
            nativeActive = true;
            sCurrent = this;
            sActive = true;
            sFallback = false;
            sRate = actualRate;
            sChannels = actualCh;
            sEncoding = out.encoding;
            sExclusive = (sharing == 1);
            sDevice = sExclusive ? "AAudio exclusive" : "AAudio shared";
            sError = "";
            nativeSetVolume(h, 1.0f); // 由 Media3 setVolume 覆盖
            // 新流是 OPEN 态：若当前处于播放意图（歌单自动下一首/解码器重建导致的重配），
            // 必须立刻拉起，否则本曲永远停在开头（ExoPlayer 不会再补一次 play()）。
            positionAdvancingSent = false;
            if (playing) startHardwareLocked();
            Log.i(TAG, "AAudio opened " + actualRate + "Hz/" + actualCh + "ch/fmt=" + actualFmt
                    + " sharing=" + sharing + " playing=" + playing);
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
        // 回退路径也要继承“正在播放”的意图，否则冷启动时 play() 已先行到达、configure 后退回
        // DefaultAudioSink 会因它自己的 playing=false 而不出声。
        if (playing) fallback.play();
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
        playing = true;
        if (nativeActive) {
            startHardwareLocked();
        } else {
            fallback.play();
        }
    }

    /** 按“播放意图”启动当前 AAudio 流；nativeStart 幂等，重复调用无副作用。调用方须持有 this 锁。 */
    private void startHardwareLocked() {
        if (!nativeActive || nativeHandle == 0) return;
        nativeStart(nativeHandle);
        // Media3 语义：仅在“上次暂停或 flush 之后首次推进播放”时回调一次，
        // 每次重复 play() 都回调会让时钟层反复重置起播锚点。
        if (!positionAdvancingSent) {
            positionAdvancingSent = true;
            AudioSink.Listener l = listener;
            if (l != null) l.onPositionAdvancing(System.currentTimeMillis());
        }
    }

    @Override
    public synchronized void handleDiscontinuity() {
        if (nativeActive) {
            // ExoPlayer 歌单相邻曲目无缝接续时调的是 handleDiscontinuity 而非 flush！
            // 必须同时清掉上一段的结束状态（eosQueued / ended）并重置媒体时间锚点，
            // 否则下一首一开播 isEnded() 就是 true、且位置叠加旧曲目已读帧而瞬间跳穿整个列表。
            if (eosQueued) {
                // 上一段已 queueEndOfStream（pipeline.inputEnded=true），不清的话后续输入会被 pipeline 静默吞掉。
                try { pipeline.flush(); } catch (Throwable ignored) {}
            }
            startMediaTimeUs = C.TIME_UNSET;
            lastReturnedPositionUs = C.TIME_UNSET;
            ended = false;
            eosQueued = false;
            // 不 flush 硬件流以保留 gapless 听感；位置基准改在下一次 handleBuffer 锚定时对齐当前硬件帧。
            // 若硬件流此刻并不在推进（被 pause/异常停过），按播放意图重新拉起。
            if (playing) startHardwareLocked();
        } else {
            fallback.handleDiscontinuity();
        }
    }

    @Override
    public synchronized boolean handleBuffer(ByteBuffer buffer, long presentationTimeUs, int encodedAccessUnitCount)
            throws InitializationException, WriteException {
        if (!nativeActive) return fallback.handleBuffer(buffer, presentationTimeUs, encodedAccessUnitCount);
        if (startMediaTimeUs == C.TIME_UNSET && presentationTimeUs != C.TIME_UNSET) {
            startMediaTimeUs = Math.max(0, presentationTimeUs);
            lastReturnedPositionUs = C.TIME_UNSET;
            try { nativeReanchor(nativeHandle); } catch (Throwable ignored) {}
            // 与 DefaultAudioSink.handleBuffer 的 `if (playing) play();` 等价：新段第一帧到达时
            // 若处于播放意图而硬件流尚未启动（configure/flush/切设备后没有补 play()），在这里补拉起。
            if (playing) startHardwareLocked();
        }
        try {
            int guard = 0;
            while (guard++ < 4) {
                if (buffer.hasRemaining()) pipeline.queueInput(buffer);
                boolean fullyDrained = drainPipeline();
                ByteBuffer out = pipeline.getOutput();
                boolean outLeft = (out != null && out.hasRemaining());
                if (outLeft) {
                    // 硬件缓冲已满（nativeWrite 部分写/超时）：立刻让出渲染线程与对象锁，
                    // 未写完的数据留在 pipeline 输出缓冲里，下一拍 ExoPlayer 再来推进。
                    break;
                }
                if (!buffer.hasRemaining()) break;
                if (!fullyDrained) break;
            }
            return !buffer.hasRemaining();
        } catch (WriteException e) {
            throw e;
        } catch (Throwable t) {
            throw new WriteException(-999, null, true);
        }
    }

    /** @return true 表示本轮把 pipeline 可取输出写尽；false 表示硬件缓冲满、还有剩余。 */
    private boolean drainPipeline() throws WriteException {
        int guard = 0;
        while (guard++ < 8) {
            ByteBuffer out = pipeline.getOutput();
            if (out == null || !out.hasRemaining()) return true;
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
                throw new WriteException(written, null, true);
            }
            if (written == 0) {
                // 硬件队列满：返回 false 让上层立即返回，禁止原地空转。
                return false;
            }
            out.position(start + written);
            if (written < remaining) return false; // 部分写 = 队列接近满
        }
        ByteBuffer out = pipeline.getOutput();
        return out == null || !out.hasRemaining();
    }

    @Override
    public synchronized void playToEndOfStream() throws WriteException {
        if (!nativeActive) { fallback.playToEndOfStream(); return; }
        if (!eosQueued) {
            pipeline.queueEndOfStream();
            eosQueued = true;
        }
        // 尽力把管线输出排进 AAudio；若硬件缓冲满导致本轮没排完，剩余部分由 isEnded() 每次轮询继续排空，
        // 绝不能像旧版那样无条件 ended=true 把还在管线里的尾音截断。
        drainPipeline();
    }

    @Override
    public synchronized boolean isEnded() {
        if (!nativeActive) return fallback.isEnded();
        if (!eosQueued) return false;
        try { drainPipeline(); } catch (Throwable ignored) {}
        if (!pipeline.isEnded()) return false;
        // pipeline 全部排空后，还要等 AAudio 硬件队列里的剩余帧也真正播完（与 DefaultAudioSink isEnded 一致）。
        int pending = nativeHandle != 0 ? nativePendingFrames(nativeHandle) : 0;
        ended = pending <= 0;
        return ended;
    }

    @Override
    public boolean hasPendingData() {
        if (!nativeActive) return fallback.hasPendingData();
        // 返回 AAudio 硬件队列里还没播完的帧数：ExoPlayer 据此判断是否继续喂数据。
        // 之前恒为 false，会干扰渲染器的 underrun/续播判断。
        return nativePendingFrames(nativeHandle) > 0;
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
            startMediaTimeUs = C.TIME_UNSET;
            lastReturnedPositionUs = C.TIME_UNSET;
            // 新流同样停在 OPEN 态：播放中切输出设备必须马上拉起，否则进度冻结在原位。
            positionAdvancingSent = false;
            if (playing) startHardwareLocked();
            Log.i(TAG, "AAudio device switched to " + id + " " + ar + "Hz/" + ac + "ch playing=" + playing);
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
        playing = false;
        positionAdvancingSent = false;
        if (nativeActive) nativePause(nativeHandle);
        else fallback.pause();
    }

    @Override
    public synchronized void flush() {
        positionAdvancingSent = false;
        // 注意：Media3 契约里 flush() 不清“播放意图”（DefaultAudioSink.flush 同样保留 playing），
        // seek 后由 ExoPlayer 调 play()，或在 handleBuffer 首帧处按 playing 兜底拉起。
        if (nativeActive) {
            nativeFlush(nativeHandle);
            try { pipeline.flush(); } catch (Throwable ignored) {}
            // seek/flush 后第一帧会带新的 presentationTimeUs，进度基准重新锚定。
            startMediaTimeUs = C.TIME_UNSET;
            lastReturnedPositionUs = C.TIME_UNSET;
            ended = false;
            eosQueued = false;
        } else {
            fallback.flush();
        }
    }

    @Override
    public synchronized void reset() {
        playing = false;
        positionAdvancingSent = false;
        if (nativeActive && nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
            nativeActive = false;
        }
        sActive = false;
        startMediaTimeUs = C.TIME_UNSET;
        try { pipeline.reset(); } catch (Throwable ignored) {}
        pipeline = newPipeline();
        ended = false;
        eosQueued = false;
        lastReturnedPositionUs = C.TIME_UNSET;
        fallback.reset();
    }

    @Override
    public synchronized void release() {
        if (released) return;
        released = true;
        playing = false;
        if (nativeHandle != 0) {
            nativeClose(nativeHandle);
            nativeHandle = 0;
            nativeActive = false;
        }
        sActive = false;
        if (sCurrent == this) sCurrent = null;
        fallback.release();
    }

    private static native long nativeOpen(int sampleRate, int channels, int format, int deviceId, int bufferFrames);
    private static native void nativeStart(long handle);
    private static native void nativePause(long handle);
    private static native void nativeFlush(long handle);
    private static native void nativeClose(long handle);
    private static native int nativeWrite(long handle, ByteBuffer buffer, int bytes);
    private static native long nativePositionUs(long handle);
    private static native void nativeReanchor(long handle);
    private static native long nativeWrittenSinceAnchor(long handle);
    private static native void nativeSetVolume(long handle, float volume);
    private static native int nativeGetSampleRate(long handle);
    private static native int nativeGetChannels(long handle);
    private static native int nativeGetFormat(long handle);
    private static native int nativeGetSharingMode(long handle);
    private static native int nativePendingFrames(long handle);
    private static native int nativeXRunCount(long handle);
    private static native String nativeLastError();
    private static native void nativeMeter(long handle, float[] out);
    private static native long nativeMeterFrames(long handle);
}
