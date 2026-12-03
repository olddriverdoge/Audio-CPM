// Host-side state-machine tests for aaudio_sink.cpp against fake AAudio.
// Build/run: packaging/tests/native/run.sh
#include <cstdio>
#include <cstdint>
#include <vector>

#include "jni.h"
#include "aaudio/AAudio.h"

extern "C" {
jlong Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeOpen(
        JNIEnv*, jclass, jint, jint, jint, jint, jint);
void Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeSetPlayRequested(
        JNIEnv*, jclass, jlong, jboolean);
void Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(JNIEnv*, jclass, jlong);
void Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePause(JNIEnv*, jclass, jlong);
jint Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(JNIEnv*, jclass, jlong);
jint Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeWrite(
        JNIEnv*, jclass, jlong, jobject, jint);
jint Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetState(JNIEnv*, jclass, jlong);
jlong Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetFramesRead(
        JNIEnv*, jclass, jlong);
jlong Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetFramesWritten(
        JNIEnv*, jclass, jlong);
void Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(JNIEnv*, jclass, jlong);
}

static JNIEnv gEnv;
static int gFailures = 0;

#define CHECK(cond)                                                          \
    do {                                                                     \
        if (!(cond)) {                                                       \
            std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);      \
            ++gFailures;                                                     \
        }                                                                    \
    } while (0)

static jlong openDefault() {
    return Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeOpen(
            &gEnv, nullptr, 48000, 2, 1, 0, 0);
}

static void setPlay(jlong h, bool on) {
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeSetPlayRequested(
            &gEnv, nullptr, h, on ? JNI_TRUE : JNI_FALSE);
}

static void advanceToStarted(jlong h) {
    for (int i = 0; i < 50; i++) {
        if (Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetState(
                    &gEnv, nullptr, h) == AAUDIO_STREAM_STATE_STARTED) {
            return;
        }
    }
}

static int writeFrames(jlong h, int frames) {
    std::vector<uint8_t> data(static_cast<size_t>(frames) * 4, 0);
    FakeDirectBuffer db{data.data(), static_cast<jlong>(data.size())};
    return Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeWrite(
            &gEnv, nullptr, h, &db, static_cast<jint>(data.size()));
}

static int stateOf(jlong h) {
    return Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeGetState(
            &gEnv, nullptr, h);
}

// 正常起播：OPEN -> STARTING -> STARTED，写入成功。
static void test_basic_play() {
    jlong h = openDefault();
    CHECK(h != 0);
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    advanceToStarted(h);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTED);
    CHECK(writeFrames(h, 480) == 480 * 4);
    CHECK(fake_stream_frames_written(fake_last_stream()) == 480);
    CHECK(fake_stream_frames_read(fake_last_stream()) == 480);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

// STARTED 上 flush：pause -> PAUSED -> flush -> FLUSHED，下一帧写自动拉起。
static void test_flush_from_started() {
    jlong h = openDefault();
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    advanceToStarted(h);
    CHECK(writeFrames(h, 480) == 480 * 4);

    jint st = Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(
            &gEnv, nullptr, h);
    CHECK(st == AAUDIO_STREAM_STATE_FLUSHED);
    CHECK(writeFrames(h, 480) == 480 * 4);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTED);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

// 回归用例：在 STARTING 上 flush，不能把流 pause 成 PAUSING。
static void test_flush_while_starting_does_not_stick() {
    jlong h = openDefault();
    AAudioStream* s = fake_last_stream();
    fake_stream_set_start_delay(s, 1000);
    fake_stream_set_pause_from_starting_sticks(s, true);
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTING);

    jint st = Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(
            &gEnv, nullptr, h);
    CHECK(st == AAUDIO_STREAM_STATE_STARTING);  // 不 pause、不 flush，直接返回
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTING);  // 没有被卡成 PAUSING

    // 让流 start 落定，下一帧写必须成功。
    fake_stream_force_state(s, AAUDIO_STREAM_STATE_STARTED);
    CHECK(writeFrames(h, 480) == 480 * 4);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

// PAUSING 已经卡死时，nativeFlush 只等待并返回 5，交给 Java 重开。
static void test_stuck_pausing_returns_5() {
    jlong h = openDefault();
    AAudioStream* s = fake_last_stream();
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    advanceToStarted(h);
    fake_stream_force_state(s, AAUDIO_STREAM_STATE_PAUSING);
    fake_stream_set_pause_stuck(s, true);

    jint st = Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(
            &gEnv, nullptr, h);
    CHECK(st == AAUDIO_STREAM_STATE_PAUSING);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_PAUSING);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

// ROM 不支持 requestFlush：停在 PAUSED，下一帧写仍能从 PAUSED 拉起。
static void test_flush_unsupported_recovers() {
    jlong h = openDefault();
    AAudioStream* s = fake_last_stream();
    fake_stream_set_flush_unsupported(s, true);
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    advanceToStarted(h);
    CHECK(writeFrames(h, 480) == 480 * 4);

    jint st = Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeFlush(
            &gEnv, nullptr, h);
    CHECK(st == AAUDIO_STREAM_STATE_PAUSED);
    CHECK(writeFrames(h, 480) == 480 * 4);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTED);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

// playRequested=false 时写入返回 0，不吞数据；play 后可写。
static void test_play_requested_gate() {
    jlong h = openDefault();
    setPlay(h, false);
    CHECK(writeFrames(h, 480) == 0);
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    advanceToStarted(h);
    CHECK(writeFrames(h, 480) == 480 * 4);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

// 过渡态不写、不报负错误；FLUSHED 后自动 start。
static void test_write_during_flushing() {
    jlong h = openDefault();
    AAudioStream* s = fake_last_stream();
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    advanceToStarted(h);
    fake_stream_force_state(s, AAUDIO_STREAM_STATE_FLUSHING);
    // fake 的 FLUSHING 会在第一次 getState 时立即变 FLUSHED；
    // 无论是当次写成功，还是返回 0 后下次写成功，都不能报负错误。
    int first = writeFrames(h, 480);
    CHECK(first == 0 || first == 480 * 4);
    fake_stream_force_state(s, AAUDIO_STREAM_STATE_FLUSHED);
    CHECK(writeFrames(h, 480) == 480 * 4);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTED);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

// pause() 在 STARTING 上也不能把流卡成 PAUSING。
static void test_pause_while_starting_does_not_stick() {
    jlong h = openDefault();
    AAudioStream* s = fake_last_stream();
    fake_stream_set_start_delay(s, 1000);
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTING);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativePause(&gEnv, nullptr, h);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTING);
    fake_stream_force_state(s, AAUDIO_STREAM_STATE_STARTED);
    setPlay(h, true);
    CHECK(writeFrames(h, 480) == 480 * 4);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

// play() 后立刻来第一帧：流还在 STARTING，nativeWrite 必须等它 STARTED 再写，
// 不能返回 0 让 handleBuffer 误以为数据已经被接收。
static void test_first_write_waits_for_starting() {
    jlong h = openDefault();
    fake_stream_set_start_delay(fake_last_stream(), 3);
    setPlay(h, true);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeStart(&gEnv, nullptr, h);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTING);
    CHECK(writeFrames(h, 480) == 480 * 4);
    CHECK(stateOf(h) == AAUDIO_STREAM_STATE_STARTED);
    Java_com_github_olddriverdoge_audiocpm_AaudioAudioSink_nativeClose(&gEnv, nullptr, h);
}

int main() {
    test_basic_play();
    test_first_write_waits_for_starting();
    test_flush_from_started();
    test_flush_while_starting_does_not_stick();
    test_stuck_pausing_returns_5();
    test_flush_unsupported_recovers();
    test_play_requested_gate();
    test_write_during_flushing();
    test_pause_while_starting_does_not_stick();

    if (gFailures == 0) {
        std::printf("NATIVE TESTS PASS\n");
        return 0;
    }
    std::printf("NATIVE TESTS FAIL: %d\n", gFailures);
    return 1;
}
