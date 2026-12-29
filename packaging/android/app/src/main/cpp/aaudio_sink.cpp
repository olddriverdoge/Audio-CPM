#include <jni.h>
#include <aaudio/AAudio.h>
#include <android/log.h>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <unistd.h>
#include <cmath>
#include <algorithm>
#include <mutex>
#include <atomic>
#include <string>
#include <vector>

#define LOG_TAG "Audio-CPM/AAudioNative"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define LOGW(...) __android_log_print(ANDROID_LOG_WARN, LOG_TAG, __VA_ARGS__)

struct Sink {
    AAudioStream *stream = nullptr;
    int sampleRate = 0;
    int channels = 0;
    int format = 0;
    int bytesPerFrame = 2;
    std::atomic<int64_t> baseFrames{0};
    std::atomic<int64_t> anchorWritten{0};
    std::atomic<bool> playing{false};
    std::atomic<bool> paused{false};
    std::atomic<bool> closed{false};
    int sharingMode = 0;
    float volume = 1.0f;
    std::vector<uint8_t> scaledBuffer;
    // 输出端计量：直接对即将写入 DAC 的 PCM 做统计。
    // ExoPlayer 的 AudioProcessor 在 HiFi/直出/offload 路径上可能整段不运行，
    // 那时 bands 恒为 0，但这里的样本永远是真的（因为它就是送进驱动的数据）。
    std::atomic<float> mRms{0.0f};
    std::atomic<float> mPeak{0.0f};
    std::atomic<float> mBass{0.0f};
    std::atomic<float> mMid{0.0f};
    std::atomic<float> mHigh{0.0f};
    std::atomic<uint64_t> mFrames{0};
    float lpLo = 0.0f;
    float lpHi = 0.0f;
};

static std::mutex gLock;
static std::string gLastError;

static void setError(const std::string &s) {
    std::lock_guard<std::mutex> lk(gLock);
    gLastError = s;
}

static int bytesForFormat(int fmt) {
    if (fmt == AAUDIO_FORMAT_PCM_I16) return 2;
    if (fmt == AAUDIO_FORMAT_PCM_FLOAT) return 4;
    return 0;
}

static Sink *sinkOf(jlong handle) {
    return reinterpret_cast<Sink *>(static_cast<intptr_t>(handle));
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeOpen(
        JNIEnv *, jclass, jint sampleRate, jint channels, jint format, jint deviceId, jint bufferFrames) {
    if (sampleRate <= 0 || channels <= 0 || bytesForFormat(format) == 0) {
        setError("invalid format");
        return 0;
    }

    auto makeBuilder = [&](int sharing) -> AAudioStreamBuilder * {
        AAudioStreamBuilder *b = nullptr;
        auto r = AAudio_createStreamBuilder(&b);
        if (r != AAUDIO_OK || b == nullptr) return nullptr;
        AAudioStreamBuilder_setDirection(b, AAUDIO_DIRECTION_OUTPUT);
        AAudioStreamBuilder_setSharingMode(b, static_cast<decltype(AAUDIO_SHARING_MODE_EXCLUSIVE)>(sharing));
        AAudioStreamBuilder_setPerformanceMode(b, AAUDIO_PERFORMANCE_MODE_LOW_LATENCY);
        AAudioStreamBuilder_setFormat(b, static_cast<decltype(AAUDIO_FORMAT_PCM_I16)>(format));
        AAudioStreamBuilder_setChannelCount(b, channels);
        AAudioStreamBuilder_setSampleRate(b, sampleRate);
        if (deviceId > 0) AAudioStreamBuilder_setDeviceId(b, deviceId);
        // EXCLUSIVE 的默认缓冲很小，解码线程稍微晚一点就会 underrun（听起来一卡一卡）。
        // 保留约 40ms 的硬件缓冲，兼顾低延迟和连续输出。
        int target = bufferFrames > 0 ? bufferFrames : (sampleRate / 12); // ~80ms
        AAudioStreamBuilder_setBufferCapacityInFrames(b, target * 2);
        return b;
    };

    AAudioStream *stream = nullptr;
    int usedSharing = AAUDIO_SHARING_MODE_EXCLUSIVE;
    auto openWith = [&](int sharing) -> bool {
        AAudioStreamBuilder *b = makeBuilder(sharing);
        if (!b) return false;
        auto r = AAudioStreamBuilder_openStream(b, &stream);
        AAudioStreamBuilder_delete(b);
        if (r != AAUDIO_OK || stream == nullptr) return false;
        int actualRate = AAudioStream_getSampleRate(stream);
        int actualCh = AAudioStream_getChannelCount(stream);
        auto actualFmtValue = AAudioStream_getFormat(stream);
        int actualFmt = static_cast<int>(actualFmtValue);
        if (actualRate != sampleRate || actualCh != channels || actualFmt != format) {
            setError("AAudio actual mismatch: " + std::to_string(actualRate) + "/" +
                     std::to_string(actualCh) + "/" + std::to_string(actualFmt) +
                     " need " + std::to_string(sampleRate) + "/" +
                     std::to_string(channels) + "/" + std::to_string(format));
            AAudioStream_close(stream);
            stream = nullptr;
            return false;
        }
        // 部分 ROM 的 builder 只设置 capacity，不会自动把 size 提到目标值；
        // 显式设置一次，避免实际可写空间仍然只有几毫秒。
        int target = bufferFrames > 0 ? bufferFrames : (sampleRate / 12); // ~80ms
        AAudioStream_setBufferSizeInFrames(stream, target);
        usedSharing = sharing;
        return true;
    };

    // 很多设备/ROM 不支持 EXCLUSIVE。先试独占，失败自动退到 AAudio SHARED，
    // 不再直接掉到 DefaultAudioSink；这样至少能拿到 AAudio 低延迟输出。
    bool opened = openWith(AAUDIO_SHARING_MODE_EXCLUSIVE);
    if (!opened) {
        LOGW("AAudio exclusive unavailable, retry shared: %s", gLastError.c_str());
        opened = openWith(AAUDIO_SHARING_MODE_SHARED);
    }
    if (!opened || stream == nullptr) {
        if (gLastError.empty()) setError("AAudio open failed");
        return 0;
    }

    int actualRate = AAudioStream_getSampleRate(stream);
    int actualCh = AAudioStream_getChannelCount(stream);
    auto actualFmtValue = AAudioStream_getFormat(stream);
    int actualFmt = static_cast<int>(actualFmtValue);
    Sink *sink = new Sink();
    sink->stream = stream;
    sink->sampleRate = actualRate;
    sink->channels = actualCh;
    sink->format = actualFmt;
    sink->bytesPerFrame = bytesForFormat(actualFmt) * actualCh;
    sink->baseFrames.store(0);
    sink->anchorWritten.store(0);
    sink->playing.store(false);
    sink->paused.store(false);
    sink->closed.store(false);
    sink->volume = 1.0f;
    sink->sharingMode = usedSharing;
    setError("");
    LOGI("open %d Hz %d ch format %d sharing %d", actualRate, actualCh, actualFmt, usedSharing);
    return static_cast<jlong>(reinterpret_cast<intptr_t>(sink));
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->closed.load()) return;
    // 只有 AudioSink.play() 能启动硬件流。start/seek 恢复都走这里，
    // nativeWrite/nativeFlush 一律不自启，避免绕过 ExoPlayer 播放意图。
    s->paused.store(false);
    // 幂等：已经在播放/正在启动的流直接返回。旧实现重复 requestStart 会拿到 INVALID_STATE，
    // 把 playing 误置 false 并写错误，导致已起播的流被上层当成启动失败。
    auto curState = AAudioStream_getState(s->stream);
    if (curState == AAUDIO_STREAM_STATE_STARTED || curState == AAUDIO_STREAM_STATE_STARTING) {
        s->playing.store(true);
        return;
    }
    for (int i = 0; i < 40; i++) {
        auto st = AAudioStream_getState(s->stream);
        if (st != AAUDIO_STREAM_STATE_PAUSING && st != AAUDIO_STREAM_STATE_STARTING) break;
        usleep(2000);
    }
    auto r = AAudioStream_requestStart(s->stream);
    if (r != AAUDIO_OK) {
        s->playing.store(false);
        setError("AAudio start failed: " + std::to_string(r));
        LOGW("start failed %d", r);
        return;
    }
    s->playing.store(true);
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePause(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->closed.load()) return;
    // 先置原子 paused，再 requestPause；write 看到 paused 立即丢弃在途帧且不阻塞。
    s->paused.store(true);
    s->playing.store(false);
    auto st0 = AAudioStream_getState(s->stream);
    if (st0 == AAUDIO_STREAM_STATE_STARTED || st0 == AAUDIO_STREAM_STATE_STARTING ||
        st0 == AAUDIO_STREAM_STATE_PAUSING) {
        AAudioStream_requestPause(s->stream);
    }
    for (int i = 0; i < 30; i++) {
        auto st = AAudioStream_getState(s->stream);
        if (st == AAUDIO_STREAM_STATE_PAUSED || st == AAUDIO_STREAM_STATE_STOPPED) break;
        usleep(2000);
    }
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->closed.load()) return;
    // 严格保持与 DefaultAudioSink.flush() 一致：flush 只清空缓冲并保持暂停，
    // 绝不擅自 requestStart —— seek 后要不要播由 ExoPlayer 紧接着调 play() 决定。
    // 旧实现里 wasPlaying 时自动 requestStart，在“暂停态 seek / seek 后立刻暂停”
    // 场景会绕过上层把声音放出来，也是“暂停后自己继续播”的来源之一。
    s->playing.store(false);
    s->paused.store(true);
    auto st0 = AAudioStream_getState(s->stream);
    if (st0 == AAUDIO_STREAM_STATE_STARTED || st0 == AAUDIO_STREAM_STATE_STARTING ||
        st0 == AAUDIO_STREAM_STATE_PAUSING) {
        AAudioStream_requestPause(s->stream);
        for (int i = 0; i < 30; i++) {
            auto st = AAudioStream_getState(s->stream);
            if (st == AAUDIO_STREAM_STATE_PAUSED || st == AAUDIO_STREAM_STATE_STOPPED) break;
            usleep(2000);
        }
    }
    auto st1 = AAudioStream_getState(s->stream);
    // NDK 契约：requestFlush 仅在 OPEN / PAUSED / STOPPED / FLUSHED 状态生效（异步）。
    // 先确保已停进 PAUSED/STOPPED，再发 flush，最后等 FLUSHING 落定再锚基准，
    // 避免 flush 途中 framesRead 尚未推进完导致位置回跳。
    bool flushed = false;
    if (st1 == AAUDIO_STREAM_STATE_PAUSED || st1 == AAUDIO_STREAM_STATE_STOPPED ||
        st1 == AAUDIO_STREAM_STATE_OPEN || st1 == AAUDIO_STREAM_STATE_FLUSHED ||
        st1 == AAUDIO_STREAM_STATE_FLUSHING) {
        auto r = AAudioStream_requestFlush(s->stream);
        if (r != AAUDIO_OK && st1 != AAUDIO_STREAM_STATE_FLUSHING) {
            LOGW("flush request failed r=%d state=%d", r, (int)st1);
        }
        flushed = true;
    } else {
        LOGW("skip flush in state=%d (not flushable)", (int)st1);
    }
    if (flushed) {
        for (int i = 0; i < 15; i++) {
            auto st = AAudioStream_getState(s->stream);
            if (st != AAUDIO_STREAM_STATE_FLUSHING) break;
            usleep(2000);
        }
    }
    // flush 完成即把基准锚定到当前 framesRead，新起播后位置从 0 相对增长。
    s->baseFrames.store(AAudioStream_getFramesRead(s->stream));
    s->anchorWritten.store(AAudioStream_getFramesWritten(s->stream));
    s->playing.store(false);
    s->paused.store(true);
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeReanchor(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->closed.load()) return;
    // 换段锚点（首帧 buffer 到达或 handleDiscontinuity 后重新起段）必须同时重置读/写两个基准，
    // 否则下一首歌的位置会把上一首歌累计的帧数一起算进去，直接越过曲目末尾。
    s->baseFrames.store(AAudioStream_getFramesRead(s->stream));
    s->anchorWritten.store(AAudioStream_getFramesWritten(s->stream));
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeWrittenSinceAnchor(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->closed.load()) return -1;
    int64_t written = AAudioStream_getFramesWritten(s->stream);
    int64_t base = s->anchorWritten.load();
    int64_t rel = written - base;
    return rel < 0 ? 0 : rel;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePendingFrames(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->closed.load()) return 0;
    int64_t written = AAudioStream_getFramesWritten(s->stream);
    int64_t read = AAudioStream_getFramesRead(s->stream);
    int64_t pending = written - read;
    return static_cast<jint>(pending < 0 ? 0 : (pending > INT32_MAX ? INT32_MAX : pending));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeXRunCount(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return -1;
    return static_cast<jint>(AAudioStream_getXRunCount(s->stream));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetSharingMode(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return (s && s->sharingMode == AAUDIO_SHARING_MODE_EXCLUSIVE) ? 1 : 0;
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    s->closed.store(true);
    s->paused.store(true);
    s->playing.store(false);
    AAudioStream_requestStop(s->stream);
    AAudioStream_close(s->stream);
    delete s;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeWrite(
        JNIEnv *env, jclass, jlong handle, jobject buffer, jint bytes) {
    Sink *s = sinkOf(handle);
    if (!s || s->closed.load() || !buffer || bytes <= 0) return -100;
    uint8_t *src = static_cast<uint8_t *>(env->GetDirectBufferAddress(buffer));
    jlong capacity = env->GetDirectBufferCapacity(buffer);
    if (!src || capacity < bytes) return -101; // 只接受 direct buffer

    int frames = bytes / s->bytesPerFrame;
    if (frames <= 0) return 0;
    // 暂停态（play() 之前的 preroll）照常把 PCM 写入 AAudio 缓冲但绝不在这里 requestStart；
    // 下面循环只用 10ms 超时非阻塞写、写满即返回部分字节数，不会长时间占锁。
    // 旧实现在这里直接 return bytes 谎报消费却丢弃 PCM，导致起播/恢复时吞掉开头一段音频并造成位置漂移。
    int64_t total = 0;

    if (std::fabs(s->volume - 1.0f) > 0.001f) {
        size_t bytes = static_cast<size_t>(frames) * s->bytesPerFrame;
        s->scaledBuffer.resize(bytes);
        std::memcpy(s->scaledBuffer.data(), src, bytes);
        if (s->format == AAUDIO_FORMAT_PCM_I16) {
            int16_t *p = reinterpret_cast<int16_t *>(s->scaledBuffer.data());
            int samples = frames * s->channels;
            for (int i = 0; i < samples; i++) p[i] = static_cast<int16_t>(p[i] * s->volume);
        } else if (s->format == AAUDIO_FORMAT_PCM_FLOAT) {
            float *p = reinterpret_cast<float *>(s->scaledBuffer.data());
            int samples = frames * s->channels;
            for (int i = 0; i < samples; i++) p[i] *= s->volume;
        }
        src = s->scaledBuffer.data();
    }

    // ---- 计量：按 mono 混音算 RMS / 峰值 / 三频段能量 ----
    {
        const int ch = s->channels;
        const int totalSamples = frames * ch;
        const float aLo = 1.0f - std::exp(-2.0f * 3.14159265f * 180.0f / (float)s->sampleRate);
        const float aHi = 1.0f - std::exp(-2.0f * 3.14159265f * 2000.0f / (float)s->sampleRate);
        double sum2 = 0.0, sb = 0.0, sm = 0.0, sh = 0.0;
        float pk = 0.0f;
        int n = 0;
        for (int i = 0; i + ch <= totalSamples; i += ch) {
            float x = 0.0f;
            if (s->format == AAUDIO_FORMAT_PCM_I16) {
                const int16_t *p = reinterpret_cast<const int16_t *>(src);
                for (int c = 0; c < ch; c++) x += p[i + c] / 32768.0f;
            } else {
                const float *p = reinterpret_cast<const float *>(src);
                for (int c = 0; c < ch; c++) x += p[i + c];
            }
            x /= (float)ch;
            s->lpLo += aLo * (x - s->lpLo);
            s->lpHi += aHi * (x - s->lpHi);
            const float lo = s->lpLo;
            const float mi = s->lpHi - s->lpLo;
            const float hi = x - s->lpHi;
            sb += std::fabs(lo); sm += std::fabs(mi); sh += std::fabs(hi);
            sum2 += (double)x * x;
            if (std::fabs(x) > pk) pk = std::fabs(x);
            n++;
        }
        if (n > 0) {
            const float rms = (float)std::sqrt(sum2 / n);
            // 峰值跟随按**秒**衰减（τ=0.10s），不按"每次 write 调用"。
            // 原来固定 ×0.80/次：缓冲区一换（播放器 chunk 大小、是否开频谱、
            // 是否 offload）衰减速度就跟着变，同一个鼓点在封面上的观感完全不同。
            const float secs = (float)frames / (float)std::max(1, s->sampleRate);
            const float kDecay = std::exp(-secs / 0.10f);
            auto decay = [kDecay](std::atomic<float> &slot, float v) {
                float prev = slot.load(std::memory_order_relaxed) * kDecay;
                slot.store(v > prev ? v : prev, std::memory_order_relaxed);
            };
            decay(s->mRms, std::min(1.0f, rms));
            decay(s->mPeak, std::min(1.0f, pk));
            decay(s->mBass, std::min(1.0f, (float)(sb / n) * 2.2f));
            decay(s->mMid, std::min(1.0f, (float)(sm / n) * 3.0f));
            decay(s->mHigh, std::min(1.0f, (float)(sh / n) * 4.0f));
            s->mFrames.fetch_add((uint64_t)frames, std::memory_order_relaxed);
        }
    }

    // 非阻塞化写循环（与 DefaultAudioSink 对 AudioTrack 的背压策略一致）：
    // 每次系统调用最多写 20ms 帧量、超时 10ms；一旦硬件缓冲满了（部分写或 0 写）
    // 立即返回已写入字节数，剩余数据由 Java 端保留在 pipeline/ByteBuffer 下轮再写。
    // 绝不再占着 AudioSink 锁阻塞数秒，从而保证 pause/flush 随时能抢进锁。
    const int maxChunkFrames = std::max(64, s->sampleRate / 50); // 20ms
    // 流还没被 play() 拉起（OPEN / STOPPED / FLUSHING）：此时写 AAudio 可能直接报错或永不消费。
    // 返回 0 让 Java 端保持“硬件满”背压，等 play() 把流启动后下一轮再写，绝不丢帧、绝不误报写失败。
    auto wrState = AAudioStream_getState(s->stream);
    if (wrState != AAUDIO_STREAM_STATE_STARTED && wrState != AAUDIO_STREAM_STATE_STARTING
            && wrState != AAUDIO_STREAM_STATE_PAUSED && wrState != AAUDIO_STREAM_STATE_PAUSING) {
        return 0;
    }
    while (total < frames) {
        if (s->closed.load()) break;
        int want = (int)std::min<int64_t>(maxChunkFrames, frames - total);
        int64_t n = AAudioStream_write(s->stream, src + total * s->bytesPerFrame, want, 10000000LL);
        if (n < 0) {
            if (total > 0) break; // 已写入部分先交差，错误留给下次写触发
            setError("AAudio write failed: " + std::to_string(n));
            return static_cast<jint>(n);
        }
        if (n == 0) break; // 10ms 内缓冲仍满：让出渲染线程，下一轮再喂
        total += n;
        if (n < want) break; // 部分写说明硬件队列已接近满，交给上层下轮重试
    }
    return static_cast<jint>(total * s->bytesPerFrame);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePositionUs(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    if (!s || s->closed.load()) return -1;
    // 不使用 AAudioTimestamp：部分 NDK 版本的 timestamp 类型/API 级别不稳定。
    // framesWritten 是“已提交给硬件”的量，比耳朵听到的多一个缓冲；
    // framesRead 才是硬件已经消费的量，进度条应与实际声音同步。
    int64_t frames = AAudioStream_getFramesRead(s->stream);
    int64_t base = s->baseFrames.load();
    int64_t rel = frames - base;
    if (rel < 0) {
        s->baseFrames.store(frames);
        rel = 0;
    }
    return static_cast<jlong>(rel * 1000000LL / s->sampleRate);
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeSetVolume(
        JNIEnv *, jclass, jlong handle, jfloat volume) {
    Sink *s = sinkOf(handle);
    if (!s) return;
    s->volume = std::max(0.0f, std::min(1.0f, static_cast<float>(volume)));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetSampleRate(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle); return s ? s->sampleRate : 0;
}

extern "C" JNIEXPORT void JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeMeter(
        JNIEnv *env, jclass, jlong handle, jfloatArray out) {
    Sink *s = sinkOf(handle);
    if (!s || !out) return;
    float v[5];
    v[0] = s->mRms.load(std::memory_order_relaxed);
    v[1] = s->mPeak.load(std::memory_order_relaxed);
    v[2] = s->mBass.load(std::memory_order_relaxed);
    v[3] = s->mMid.load(std::memory_order_relaxed);
    v[4] = s->mHigh.load(std::memory_order_relaxed);
    env->SetFloatArrayRegion(out, 0, 5, v);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeMeterFrames(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle);
    return s ? (jlong)s->mFrames.load(std::memory_order_relaxed) : 0;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetChannels(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle); return s ? s->channels : 0;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetFormat(JNIEnv *, jclass, jlong handle) {
    Sink *s = sinkOf(handle); return s ? s->format : 0;
}

extern "C" JNIEXPORT jstring JNICALL
Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeLastError(JNIEnv *env, jclass) {
    std::lock_guard<std::mutex> lk(gLock);
    return env->NewStringUTF(gLastError.c_str());
}
